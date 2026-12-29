"""Live view of background subagents: one pinned Telegram widget per chat, edited in place.

Reads the native async-delegation registry, keeps the last finished subagents (persisted, so the widget
survives restarts), checks in state.db whether each answer reached the chat, and takes ETA and the
"needs attention" flag from hermes-subagent-supervisor when that plugin is installed.
"""
from __future__ import annotations

import contextvars
import json
import logging
import sqlite3
import sys
import threading
import time
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from . import telegram
from .i18n import strings
from .routing import destination

log = logging.getLogger("hermes_subagent_widget")

SAMPLE_S = 5
FINAL = {"completed": "done", "error": "error", "failed": "error", "stalled": "error",
         "interrupted": "stopped", "cancelled": "stopped", "timeout": "error"}
LIVE = ("running", "stalling", "finalizing")


@dataclass
class Child:
    label: str
    tool: Optional[str] = None
    tool_since: float = 0.0


@dataclass
class Unit:
    did: str
    parent: str
    board: str
    key: str
    goals: list
    start: float
    children: list = field(default_factory=list)


class Widget:
    def __init__(self, get: Callable[[str, Any], Any], home: Path):
        self.home = home.resolve()
        self.get = get
        self.lock = threading.Lock()
        self.units: dict[str, Unit] = {}
        self.boards: dict[str, dict] = {}
        self.history: dict[str, list] = {}
        self.saved_history = {}
        self.sent: dict[str, str] = {}
        self.retry: dict[str, float] = {}
        self.stop = threading.Event()
        self.thread: Optional[threading.Thread] = None
        self.path = self.home / "logs" / "subagent-widget.json"

    def cfg(self, key: str, default: Any) -> Any:
        value = self.get(key, default)
        return default if value is None else value

    def load(self) -> None:
        if not self.path.exists():
            return
        data = json.loads(self.path.read_text())
        if data.get("version") != 2 or data.get("home") != str(self.home):
            return  # Unscoped legacy snapshots cannot prove ownership.
        self.boards = data["boards"]
        self.history = {board: [row for row in rows if board.partition(":")[2] == row["key"]]
                        for board, rows in data["history"].items() if board in self.boards}

    def save(self) -> None:
        from utils.files import atomic_json_write
        with self.lock:
            atomic_json_write(self.path, {"version": 2, "home": str(self.home),
                                         "boards": self.boards, "history": self.history}, mode=0o600, fsync_dir=True)
            self.saved_history = deepcopy(self.history)

    def ensure_thread(self) -> None:
        if self.cfg("gateway_only", True) and "gateway" not in " ".join(sys.argv):
            return
        if not self.thread or not self.thread.is_alive():
            self.thread = threading.Thread(target=contextvars.Context().run, args=(self.loop,),
                                           name="subagent-widget", daemon=True)
            self.thread.start()

    def loop(self) -> None:
        from agent.runtime_scope import bind_profile_scope
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lease:
            # Reload can start a replacement before the old worker returns from Telegram.
            if sys.platform == "win32":
                import msvcrt
                lease.seek(0)
                msvcrt.locking(lease.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(lease, fcntl.LOCK_EX)
            if self.stop.is_set():
                return
            with bind_profile_scope(self.home):
                self.load()
                last = 0.0
                while not self.stop.wait(SAMPLE_S):
                    try:
                        self.tick(time.time())
                        if time.time() - last >= float(self.cfg("refresh_s", 30)):
                            last = time.time()
                            self.refresh(last)
                    except Exception:
                        log.exception("subagent-widget tick failed")

    def tick(self, now: float) -> None:
        from agent.subagents.background import list_async_delegations
        items = {i["delegation_id"]: i for i in list_async_delegations()
                 if i.get("delegation_id") and i.get("profile_home") == str(self.home)}
        new = []
        for did, item in items.items():
            if did in self.units or item.get("status") not in LIVE:
                continue
            key = str(item.get("session_key") or "")
            if ":telegram:dm:" not in key:
                continue
            dest = destination(self.home, key)
            if not dest:
                continue
            goals = list(item.get("goals") or [item.get("goal") or ""])
            u = Unit(did, str(item.get("parent_session_id") or ""), f"{dest.bot}:{key}", key, goals,
                     float(item.get("dispatched_at") or now), [Child(_short(g, 40)) for g in goals])
            self.units[did] = u
            new.append(u)
        with self.lock:
            for did, u in list(self.units.items()):
                item = items.get(did)
                if not item or item.get("session_key") != u.key:
                    self.units.pop(did)
                    continue
                status = item.get("status")
                if status in FINAL:
                    self.finish(u, FINAL[status], float(item.get("completed_at") or now))
                    continue
                acts = item.get("children_activity") or []
                while len(u.children) < len(acts):
                    u.children.append(Child(f"subagent {len(u.children) + 1}"))
                for c, a in zip(u.children, acts):
                    tool = a.get("current_tool") if isinstance(a, dict) else None
                    if tool != c.tool:
                        c.tool, c.tool_since = tool, now
        for u in new:
            threading.Thread(target=contextvars.copy_context().run, args=(self.titles, u), daemon=True).start()

    def finish(self, u: Unit, status: str, now: float) -> None:
        """Caller holds the lock."""
        self.units.pop(u.did, None)
        eta = self.supervisor().get(u.did, {}).get("eta", 0)
        rows = self.history.setdefault(u.board, [])
        for i, c in enumerate(u.children):
            rows.append({"id": f"{u.did}:{i}", "label": c.label, "start": u.start, "end": now, "eta": eta,
                         "status": status, "key": u.key, "parent": u.parent, "reply": None})
        del rows[:-int(self.cfg("rows", 6)) * 2]

    def titles(self, u: Unit) -> None:
        """Short names through Hermes's own title generator (auxiliary.title_generation)."""
        try:
            from agent.title_generator import generate_title
        except Exception:
            return
        for i, goal in enumerate(u.goals):
            if self.stop.is_set():
                return
            try:
                title = generate_title(goal, timeout=15)
            except Exception as exc:
                log.info("subagent-widget: title failed: %s", exc)
                continue
            if not title:
                continue
            label = _short(title.strip().strip('"«»'), 40)
            with self.lock:
                if i < len(u.children):
                    u.children[i].label = label
                for r in self.history.get(u.board, []):
                    if r["id"] == f"{u.did}:{i}":
                        r["label"] = label

    # ---- data from other places ------------------------------------------------------------------
    def supervisor(self) -> dict:
        """ETA and status per delegation from hermes-subagent-supervisor, if it runs in this profile."""
        try:
            data = json.loads((self.home / "logs" / "subagent-supervisor-state.json").read_text())
            if data.get("home") != str(self.home) or time.time() - float(data.get("at") or 0) > 120:
                return {}
            return {t["id"]: {"eta": float(t.get("eta_min") or 0) * 60, "status": t.get("status")}
                    for t in data.get("tracks") or []}
        except Exception:
            return {}

    def replies(self, now: float) -> bool:
        """When did the answer for a finished subagent actually reach the chat (delivery_obligations)."""
        from hermes_constants import get_routing_process_hermes_home
        window = float(self.cfg("reply_window_min", 15)) * 60
        pending = {board: [row for row in rows if row.get("reply") is None]
                   for board, rows in self.history.items()}
        if not any(pending.values()):
            return False
        changed = False
        # The gateway writes receipts in the launch database, including for named profiles.
        path = get_routing_process_hermes_home() / "state.db"
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
                for board, rows in pending.items():
                    if not rows:
                        continue
                    bot, _, key = board.partition(":")
                    dest = destination(self.home, key)
                    if not dest or str(dest.bot) != bot:
                        continue
                    for row in rows:
                        when = db.execute(
                            "SELECT min(created_at) FROM delivery_obligations "
                            "WHERE session_key=? AND state='delivered' AND platform='telegram' "
                            "AND chat_id=? AND COALESCE(thread_id,'')=? AND COALESCE(adapter_profile,'')=? "
                            "AND created_at BETWEEN ? AND ?",
                            (key, dest.chat, dest.thread or "", dest.transport or "",
                             row["end"], row["end"] + window)).fetchone()[0]
                        if when or now > row["end"] + window:
                            row["reply"] = float(when or 0)
                            changed = True
        except sqlite3.Error as exc:
            log.warning("subagent-widget: receipts unavailable (%s)", type(exc).__name__)
        return changed

    # ---- render ----------------------------------------------------------------------------------
    def pin_once(self, tg, entry: dict) -> None:
        if "pin_attempted" in entry:
            return
        entry["pin_attempted"] = True
        self.save()
        if not tg.pin(entry["mid"]):
            log.warning("subagent-widget: pin not confirmed for message %s", entry["mid"])

    def refresh(self, now: float) -> None:
        lang = str(self.cfg("language", "en"))
        changed = self.replies(now)
        sup = self.supervisor()
        hang = float(self.cfg("hang_alert_min", 10)) * 60
        with self.lock:
            rows_by: dict[str, list] = {}
            for u in sorted(self.units.values(), key=lambda x: x.start, reverse=True):
                info = sup.get(u.did, {})
                for c in u.children:
                    stuck = c.tool and now - c.tool_since > hang
                    rows_by.setdefault(u.board, []).append({
                        "label": c.label, "start": u.start, "end": None, "reply": None,
                        "status": "attention" if info.get("status") == "attention" else "running",
                        "elapsed": now - u.start, "eta": info.get("eta", 0),
                        "warn": strings(lang)["hang"].format(tool=c.tool, n=round((now - c.tool_since) / 60)) if stuck else ""})
            for chat, rows in self.history.items():
                for r in sorted(rows, key=lambda x: x["end"], reverse=True):
                    rows_by.setdefault(chat, []).append({**r, "elapsed": r["end"] - r["start"], "warn": ""})
        limit, pin = int(self.cfg("rows", 6)), bool(self.cfg("pin", True))
        for board, rows in rows_by.items():
            if self.stop.is_set() or not rows:
                continue
            if now < self.retry.get(board, 0):
                continue
            entry = self.boards.get(board)
            native = entry.get("native", False) if entry else self.cfg("native_widget", False)
            text = telegram.widget_data(rows[:limit], now) if native else telegram.render(rows[:limit], lang)
            if self.sent.get(board) == text:
                continue
            bot_id, key = board.split(":", 1)
            live = any(u.board == board for u in self.units.values())
            if not entry and not live and now - max(r["end"] for r in rows) > 120:
                continue
            target = destination(self.home, key)
            if not target or str(target.bot) != bot_id:
                continue
            tg = telegram.Telegram(target, lang, native)
            if entry:
                if not entry.get("mid"):
                    continue
                edited = tg.edit(entry["mid"], text)
                if edited:
                    self.sent[board] = text
                    if pin:
                        self.pin_once(tg, entry)
                elif edited is False:
                    # Never fight an explicit deletion or repin on a failed edit.
                    entry["mid"] = None
                    self.save()
                else:
                    log.warning("subagent-widget: edit not confirmed for message %s", entry["mid"])
                continue
            # Reserve before sending. A timeout may already have created a message.
            self.boards[board] = {"mid": None}
            self.save()
            result = tg.send(text)
            if not result.get("ok"):
                if result.get("error_code") == 429:
                    self.boards.pop(board)
                    self.save()
                    self.retry[board] = now + max(30, int(result.get("parameters", {}).get("retry_after", 30)))
                log.warning("subagent-widget: send not confirmed (%s)", result.get("error_code"))
                continue
            message = result["result"]
            if (str(message["chat"]["id"]) != target.chat
                    or str(message.get("message_thread_id") or "") != (target.thread or "")
                    or message["from"]["id"] != target.bot):
                log.error("subagent-widget: Telegram returned a different destination")
                continue
            mid = message["message_id"]
            self.boards[board] = {"mid": mid, "native": bool(native)}
            self.sent[board] = text
            self.save()
            if pin and not self.stop.is_set():
                self.pin_once(tg, self.boards[board])
        if changed or (rows_by and self.history != self.saved_history):
            self.save()


def _short(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"
