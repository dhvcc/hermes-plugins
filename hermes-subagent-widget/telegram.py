"""Send a muted message once and edit it in place."""
from __future__ import annotations

import json
import time
from html import escape
from typing import Optional
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .i18n import strings

WIDGET_HTML: dict = {}
CODES = {"running": "r", "attention": "a", "done": "d", "error": "e", "stopped": "s"}


def widget_html(lang: str = "en") -> str:
    if lang not in WIDGET_HTML:
        from pathlib import Path
        from .i18n import strings
        keys = ("min", "left", "since", "of", "done", "error", "stopped", "no_reply", "reply", "empty")
        t = {k: v for k, v in strings(lang).items() if k in keys}
        WIDGET_HTML[lang] = (Path(__file__).parent / "widget.html").read_text().replace(
            "__STRINGS__", json.dumps(t, ensure_ascii=False))
    return WIDGET_HTML[lang]


def widget_data(rows: list[dict], now: float) -> str:
    """Rows: [title, status, started HH:MM, elapsed s, eta s, warning, ended HH:MM, answered HH:MM | "" | "!"]."""
    def hm(ts):
        return time.strftime("%H:%M", time.localtime(ts))
    out = []
    for r in rows:
        reply = r.get("reply")
        out.append([r["label"][:40], CODES.get(r["status"], "r"), hm(r["start"]), int(r["elapsed"]), int(r["eta"]),
                    r.get("warn") or "", hm(r["end"]) if r.get("end") else "",
                    hm(reply) if reply else "!" if reply == 0 else ""])
    while True:
        data = json.dumps({"r": out}, ensure_ascii=False, separators=(",", ":"))
        if len(data.encode()) <= 1024 or not out:
            return data
        out.pop()


ICONS = {"running": "\u23f3", "attention": "\u26a0", "done": "\u2705",
         "error": "\u274c", "stopped": "\u23f9"}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def render(rows: list[dict], lang: str) -> str:
    labels = strings(lang)
    lines = [f"<b>{escape(labels['caption'])}</b>"]

    def hm(ts):
        return time.strftime("%H:%M", time.localtime(ts))

    for row in rows:
        line = f"{ICONS[row['status']]} {escape(row['label'][:40])} · {hm(row['start'])}"
        if row.get("end"):
            line += "–" + hm(row["end"])
        else:
            line += f" · {int(row['elapsed'] // 60)} {labels['min']}"
            if row["eta"]:
                line += f" {labels['of']}{int(row['eta'] // 60)}"
        if row.get("reply"):
            line += f" · {labels['reply']} {hm(row['reply'])}"
        elif row.get("reply") == 0:
            line += " · " + labels["no_reply"]
        if row.get("warn"):
            line += "\n   " + escape(row["warn"][:100])
        if sum(map(len, lines)) + len(line) > 3900:
            break
        lines.append(line)
    return "\n".join(lines)


class Telegram:
    def __init__(self, target, lang="en", native=False):
        self.target, self.lang, self.native = target, lang, native

    def _call(self, method: str, fields: dict) -> dict:
        req = Request(f"https://api.telegram.org/bot{self.target.token}/{method}",
                      data=json.dumps({"chat_id": self.target.chat, **fields}).encode(),
                      headers={"Content-Type": "application/json"})
        try:
            with build_opener(_NoRedirect).open(req, timeout=12) as result:
                return json.loads(result.read())
        except HTTPError as exc:
            with exc:
                try:
                    return json.loads(exc.read())
                except ValueError:
                    return {"error_code": exc.code}
        except Exception:
            return {}

    def send(self, text: str) -> dict:
        fields = {"text": text, "parse_mode": "HTML", "disable_notification": True,
                  "link_preview_options": {"is_disabled": True}}
        if self.native:
            fields = {"html": widget_html(self.lang), "chat_data": text, "disable_notification": True,
                      "caption": strings(self.lang)["caption"]}
        if self.target.thread:
            fields["message_thread_id"] = int(self.target.thread)
        return self._call("sendWidget" if self.native else "sendMessage", fields)

    def pin(self, mid: int) -> bool:
        return bool(self._call("pinChatMessage", {"message_id": mid, "disable_notification": True}).get("ok"))

    def edit(self, mid: int, text: str) -> Optional[bool]:
        if self.native:
            res = self._call("editMessageWidgetData", {"message_id": mid, "chat_data": text})
        else:
            res = self._call("editMessageText", {"message_id": mid, "text": text, "parse_mode": "HTML",
                                                 "link_preview_options": {"is_disabled": True}})
        desc = str(res.get("description", "")).lower()
        if res.get("ok") or "message is not modified" in desc:
            return True
        if res.get("error_code") == 400 and "message to edit not found" in desc:
            return False
        return None
