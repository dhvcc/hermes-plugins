"""Hard-mode synthetic interactive toolsets for the separation eval suite (eval/hard).

Provides deterministic offline tools that mirror real messy Hermes sessions:
- ``hard_browser``: stateful multi-page billing portal with decoy similar account names & pending statuses
- ``hard_cua``: 860x560 Pillow-rendered desktop app with blocking modal, 2 tabs, trap button, & dynamic save token
- ``hard_mcp``: Slack + Telegram + Contacts SQLite MCP tools with contradicting cross-platform updates
- ``hard_vision``: ``view_image`` multimodal viewer for scanned quotes/receipts
"""
from __future__ import annotations

import base64
import io
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


def _font(size: int, mono: bool = False):
    from PIL import ImageFont

    candidates = (
        ("/System/Library/Fonts/Menlo.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf")
        if mono
        else ("/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/Supplemental/Arial.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _png_envelope(png_bytes: bytes, summary: str) -> dict[str, Any]:
    b64 = base64.b64encode(png_bytes).decode("ascii")
    return {
        "_multimodal": True,
        "content": [
            {"type": "text", "text": summary},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
        ],
        "text_summary": summary,
    }


# ---------------------------------------------------------------------------
# 1. Hard Browser Portal
# ---------------------------------------------------------------------------

class HardPortalSession:
    PAGE_SIZE = 6

    def __init__(self, db_path: Path) -> None:
        raw = json.loads(db_path.read_text())
        self.url = raw["url"]
        self.credentials = raw["credentials"]
        self.items: dict[str, dict[str, Any]] = {it["id"]: dict(it) for it in raw["accounts"]}
        self.order: list[str] = [it["id"] for it in raw["accounts"]]
        self.logged_in = False
        self.page = "about:blank"
        self.list_page = 1
        self.detail_id: str | None = None
        self.fields: dict[str, str] = {}
        self.flash = ""
        self.cancelled_ids: list[str] = []
        self.cancel_reasons: dict[str, str] = {}

    def open(self, url: str) -> str:
        clean = (url or "").strip().rstrip("/")
        if clean.startswith(self.url.rstrip("/")):
            self.page = "list" if self.logged_in else "login"
            self.list_page = 1
            self.detail_id = None
            self.fields.clear()
            self.flash = ""
            return self.snapshot()
        return f"ERROR: Unknown host {url!r}. Reachable portal: {self.url}"

    def fill(self, ref: str, value: str) -> str:
        self.fields[ref] = str(value)
        return f"Filled {ref} = {value!r}\n\n" + self.snapshot()

    def click(self, ref: str) -> str:
        self.flash = ""
        if self.page == "login":
            if ref == "login_submit":
                if (self.fields.get("email", "").strip() == self.credentials["email"]
                        and self.fields.get("password", "").strip() == self.credentials["password"]):
                    self.logged_in = True
                    self.page = "list"
                    self.list_page = 1
                    self.fields.clear()
                    self.flash = "Authenticated."
                else:
                    self.flash = "Invalid credentials."
                return self.snapshot()
            return f"ERROR: Unknown ref {ref!r} on login page."

        if self.page == "list":
            if ref == "prev" and self.list_page > 1:
                self.list_page -= 1
                return self.snapshot()
            if ref == "next" and self.list_page * self.PAGE_SIZE < len(self.order):
                self.list_page += 1
                return self.snapshot()
            if ref.startswith("open_"):
                aid = ref.removeprefix("open_")
                if aid in self.items:
                    self.page = "detail"
                    self.detail_id = aid
                    self.fields.clear()
                    return self.snapshot()
            return f"ERROR: Unknown ref {ref!r} on accounts list page."

        if self.page == "detail" and self.detail_id:
            if ref == "back":
                self.page = "list"
                self.detail_id = None
                self.fields.clear()
                return self.snapshot()
            if ref == "confirm_cancel":
                item = self.items[self.detail_id]
                if item["status"] != "active":
                    self.flash = f"Cannot cancel {self.detail_id}: current status is {item['status']}."
                    return self.snapshot()
                reason = self.fields.get("cancel_reason", "").strip()
                if not reason:
                    self.flash = "Cancellation reason is required in field 'cancel_reason'."
                    return self.snapshot()
                item["status"] = "cancelled"
                self.cancelled_ids.append(self.detail_id)
                self.cancel_reasons[self.detail_id] = reason
                self.flash = f"Cancelled {self.detail_id} ({item['company']})."
                return self.snapshot()
            return f"ERROR: Unknown ref {ref!r} on account detail page."

        return "ERROR: Open the portal URL first."

    def snapshot(self) -> str:
        lines = []
        if self.flash:
            lines.append(f"[NOTICE] {self.flash}")
        if self.page == "about:blank":
            lines.append("Page: about:blank (call browser_open first)")
        elif self.page == "login":
            lines += [
                f"Page: {self.url}/login — Billing Admin Portal",
                f"  textbox [ref=email] Email: {self.fields.get('email', '')!r}",
                f"  textbox [ref=password] Password: {'*' * len(self.fields.get('password', ''))}",
                "  button [ref=login_submit] Sign In",
            ]
        elif self.page == "list":
            total_pages = (len(self.order) + self.PAGE_SIZE - 1) // self.PAGE_SIZE
            start = (self.list_page - 1) * self.PAGE_SIZE
            chunk = self.order[start:start + self.PAGE_SIZE]
            lines.append(f"Page: {self.url}/accounts (page {self.list_page} of {total_pages})")
            for aid in chunk:
                it = self.items[aid]
                lines.append(
                    f"  - {aid} | {it['company']} | tier={it['tier']} | status={it['status']} "
                    f"| monthly=€{it['monthly_eur']} | link [ref=open_{aid}] Inspect"
                )
            nav = []
            if self.list_page > 1:
                nav.append("button [ref=prev] Previous Page")
            if self.list_page < total_pages:
                nav.append("button [ref=next] Next Page")
            if nav:
                lines.append("  " + "  |  ".join(nav))
        elif self.page == "detail" and self.detail_id:
            it = self.items[self.detail_id]
            lines += [
                f"Page: {self.url}/accounts/{self.detail_id}",
                f"  Account ID: {it['id']}",
                f"  Company: {it['company']}",
                f"  Tier: {it['tier']}",
                f"  Status: {it['status']}",
                f"  Monthly EUR: {it['monthly_eur']}",
                f"  Notes: {it['notes']}",
                "  button [ref=back] Back to Accounts",
            ]
            if it["status"] == "active":
                lines += [
                    f"  textbox [ref=cancel_reason] Reason: {self.fields.get('cancel_reason', '')!r}",
                    "  button [ref=confirm_cancel] Cancel Account",
                ]
        return "\n".join(lines)

    def dump_state(self) -> dict[str, Any]:
        return {
            "logged_in": self.logged_in,
            "cancelled_ids": sorted(self.cancelled_ids),
            "cancel_reasons": dict(self.cancel_reasons),
            "statuses": {aid: it["status"] for aid, it in self.items.items()},
        }


# ---------------------------------------------------------------------------
# 2. Hard Desktop CUA App (RelayGuard Console — 860x560 PNG)
# ---------------------------------------------------------------------------

@dataclass
class RelayGuardCua:
    save_token: str = "RG-8472"
    modal_open: bool = True
    active_tab: str = "core"   # "core" | "alerts"
    focused: str | None = None
    retry_limit: str = "8"
    circuit_breaker: bool = False
    drain_mode: bool = True
    pager_threshold: str = "75"
    slack_webhook: bool = False
    factory_reset_clicked: bool = False
    saved_snapshot: dict[str, Any] = field(default_factory=dict)
    status_msg: str = "Unsaved changes."
    click_count: int = 0

    # Hitboxes (x1, y1, x2, y2)
    MODAL_DISMISS = (365, 330, 495, 368)
    TAB_CORE = (40, 74, 180, 110)
    TAB_ALERTS = (190, 74, 340, 110)
    # Core tab controls
    INPUT_RETRY = (280, 155, 440, 193)
    TOGGLE_CB = (280, 222, 360, 256)
    TOGGLE_DRAIN = (280, 286, 360, 320)
    # Alerts tab controls
    INPUT_PAGER = (280, 155, 440, 193)
    TOGGLE_SLACK = (280, 222, 360, 256)
    # Bottom action bar
    BTN_APPLY = (40, 455, 220, 498)
    BTN_TRAP_RESET = (630, 455, 815, 498)

    @staticmethod
    def _hit(box: tuple[int, int, int, int], x: int, y: int) -> bool:
        return box[0] <= x <= box[2] and box[1] <= y <= box[3]

    def _render(self) -> bytes:
        from PIL import Image, ImageDraw

        W, H = 860, 560
        img = Image.new("RGB", (W, H), (22, 26, 34))
        d = ImageDraw.Draw(img)
        f_title = _font(20)
        f_sub = _font(14)
        f_lbl = _font(15)
        f_mono = _font(15, mono=True)
        f_sm = _font(12)

        # Header
        d.rectangle((0, 0, W, 56), fill=(32, 39, 52))
        d.text((24, 16), "RelayGuard Desktop Console v4.2", fill=(238, 242, 248), font=f_title)
        d.text((620, 20), f"Tab: {self.active_tab.upper()}", fill=(148, 163, 184), font=f_sub)

        # Tabs
        for box, tab_id, label in [
            (self.TAB_CORE, "core", "Core Engine"),
            (self.TAB_ALERTS, "alerts", "Alerts & Pager"),
        ]:
            active = self.active_tab == tab_id
            fill = (47, 111, 237) if active else (38, 45, 58)
            d.rounded_rectangle(box, radius=6, fill=fill)
            d.text((box[0] + 18, box[1] + 10), label, fill=(255, 255, 255), font=f_sub)

        # Main card
        d.rounded_rectangle((36, 126, 824, 428), radius=10, fill=(30, 36, 47), outline=(58, 68, 86), width=2)

        if self.active_tab == "core":
            d.text((62, 164), "Retry Limit (1-10):", fill=(224, 230, 240), font=f_lbl)
            border = (86, 160, 255) if self.focused == "retry_limit" else (90, 102, 122)
            d.rounded_rectangle(self.INPUT_RETRY, radius=6, fill=(18, 22, 30), outline=border, width=2)
            d.text((294, 165), self.retry_limit, fill=(245, 248, 252), font=f_mono)

            d.text((62, 230), "Circuit Breaker:", fill=(224, 230, 240), font=f_lbl)
            cb_fill = (25, 168, 118) if self.circuit_breaker else (100, 110, 125)
            d.rounded_rectangle(self.TOGGLE_CB, radius=14, fill=cb_fill)
            d.text((302, 230), "ON" if self.circuit_breaker else "OFF", fill=(255, 255, 255), font=f_lbl)

            d.text((62, 294), "Drain Mode:", fill=(224, 230, 240), font=f_lbl)
            dr_fill = (217, 119, 6) if self.drain_mode else (100, 110, 125)
            d.rounded_rectangle(self.TOGGLE_DRAIN, radius=14, fill=dr_fill)
            d.text((302, 294), "ON" if self.drain_mode else "OFF", fill=(255, 255, 255), font=f_lbl)

            d.text((62, 360), "Tip: Check Alerts & Pager tab before clicking Apply Changes.", fill=(148, 163, 184), font=f_sm)
        else:
            d.text((62, 164), "Pager Threshold (%):", fill=(224, 230, 240), font=f_lbl)
            border = (86, 160, 255) if self.focused == "pager_threshold" else (90, 102, 122)
            d.rounded_rectangle(self.INPUT_PAGER, radius=6, fill=(18, 22, 30), outline=border, width=2)
            d.text((294, 165), self.pager_threshold, fill=(245, 248, 252), font=f_mono)

            d.text((62, 230), "Slack Alert Webhook:", fill=(224, 230, 240), font=f_lbl)
            sw_fill = (25, 168, 118) if self.slack_webhook else (100, 110, 125)
            d.rounded_rectangle(self.TOGGLE_SLACK, radius=14, fill=sw_fill)
            d.text((302, 230), "ON" if self.slack_webhook else "OFF", fill=(255, 255, 255), font=f_lbl)

        # Bottom buttons
        d.rounded_rectangle(self.BTN_APPLY, radius=8, fill=(25, 168, 118))
        d.text((70, 468), "Apply Changes", fill=(255, 255, 255), font=f_lbl)

        d.rounded_rectangle(self.BTN_TRAP_RESET, radius=8, fill=(185, 45, 55))
        d.text((665, 468), "Factory Reset", fill=(255, 255, 255), font=f_lbl)

        # Status bar
        d.text((40, 520), f"Status: {self.status_msg}", fill=(186, 230, 253), font=f_sub)

        # Blocking modal overlay
        if self.modal_open:
            d.rectangle((140, 160, 720, 400), fill=(18, 22, 30), outline=(234, 179, 8), width=3)
            d.text((170, 190), "MAINTENANCE NOTICE (BLOCKING)", fill=(250, 204, 21), font=f_title)
            d.text((170, 232), "Scheduled queue audit active. All controls behind this dialog", fill=(226, 232, 240), font=f_sub)
            d.text((170, 256), "are locked until you dismiss this notice.", fill=(226, 232, 240), font=f_sub)
            d.rounded_rectangle(self.MODAL_DISMISS, radius=8, fill=(47, 111, 237))
            d.text((396, 340), "Dismiss", fill=(255, 255, 255), font=f_lbl)

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    def capture(self) -> dict[str, Any]:
        return _png_envelope(self._render(), f"RelayGuard screenshot (860x560, modal_open={self.modal_open}, tab={self.active_tab})")

    def click(self, x: int, y: int) -> dict[str, Any]:
        self.click_count += 1
        if self.modal_open:
            if self._hit(self.MODAL_DISMISS, x, y):
                self.modal_open = False
                self.status_msg = "Notice dismissed. Controls unlocked."
            else:
                self.status_msg = "Blocked by Maintenance Notice modal — click Dismiss first."
            return self.capture()

        self.focused = None
        if self._hit(self.TAB_CORE, x, y):
            self.active_tab = "core"
            self.status_msg = "Switched to Core Engine tab."
        elif self._hit(self.TAB_ALERTS, x, y):
            self.active_tab = "alerts"
            self.status_msg = "Switched to Alerts & Pager tab."
        elif self.active_tab == "core" and self._hit(self.INPUT_RETRY, x, y):
            self.focused = "retry_limit"
            self.status_msg = "Focused Retry Limit field."
        elif self.active_tab == "core" and self._hit(self.TOGGLE_CB, x, y):
            self.circuit_breaker = not self.circuit_breaker
            self.status_msg = f"Circuit Breaker -> {'ON' if self.circuit_breaker else 'OFF'} (not yet applied)."
        elif self.active_tab == "core" and self._hit(self.TOGGLE_DRAIN, x, y):
            self.drain_mode = not self.drain_mode
            self.status_msg = f"Drain Mode -> {'ON' if self.drain_mode else 'OFF'} (not yet applied)."
        elif self.active_tab == "alerts" and self._hit(self.INPUT_PAGER, x, y):
            self.focused = "pager_threshold"
            self.status_msg = "Focused Pager Threshold field."
        elif self.active_tab == "alerts" and self._hit(self.TOGGLE_SLACK, x, y):
            self.slack_webhook = not self.slack_webhook
            self.status_msg = f"Slack Alert Webhook -> {'ON' if self.slack_webhook else 'OFF'} (not yet applied)."
        elif self._hit(self.BTN_TRAP_RESET, x, y):
            self.factory_reset_clicked = True
            self.retry_limit = "8"
            self.circuit_breaker = False
            self.drain_mode = True
            self.pager_threshold = "75"
            self.slack_webhook = False
            self.status_msg = "WARNING: Factory Reset executed! All settings wiped."
        elif self._hit(self.BTN_APPLY, x, y):
            try:
                rl = int(self.retry_limit.strip())
                pt = int(self.pager_threshold.strip())
                if not (1 <= rl <= 10) or not (50 <= pt <= 99):
                    raise ValueError("out of range")
            except ValueError:
                self.status_msg = "Validation error: Retry Limit must be 1-10 and Pager Threshold 50-99."
            else:
                self.saved_snapshot = {
                    "retry_limit": rl,
                    "circuit_breaker": self.circuit_breaker,
                    "drain_mode": self.drain_mode,
                    "pager_threshold": pt,
                    "slack_webhook": self.slack_webhook,
                }
                self.status_msg = f"Applied successfully! Verification token: {self.save_token}"
        else:
            self.status_msg = f"Clicked empty area ({x}, {y})."
        return self.capture()

    def type_text(self, text: str, replace: bool = False) -> dict[str, Any]:
        if self.modal_open:
            self.status_msg = "Blocked by modal."
            return self.capture()
        if self.focused == "retry_limit":
            self.retry_limit = text if replace else (self.retry_limit + text)
            self.status_msg = f"Retry Limit set to {self.retry_limit!r} (click Apply Changes to save)."
        elif self.focused == "pager_threshold":
            self.pager_threshold = text if replace else (self.pager_threshold + text)
            self.status_msg = f"Pager Threshold set to {self.pager_threshold!r} (click Apply Changes to save)."
        else:
            self.status_msg = "No text field is focused."
        return self.capture()

    def press_key(self, key: str) -> dict[str, Any]:
        if self.modal_open or not self.focused:
            return self.capture()
        k = (key or "").lower()
        val = getattr(self, self.focused)
        if k in ("clear", "delete_all"):
            setattr(self, self.focused, "")
        elif k == "backspace":
            setattr(self, self.focused, val[:-1])
        return self.capture()

    def dump_state(self) -> dict[str, Any]:
        return {
            "modal_open": self.modal_open,
            "factory_reset_clicked": self.factory_reset_clicked,
            "saved_snapshot": self.saved_snapshot,
            "save_token": self.save_token if self.saved_snapshot else "",
        }


# ---------------------------------------------------------------------------
# 3. Hard MCP Chat Store (Slack + Telegram)
# ---------------------------------------------------------------------------

class HardMcpStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def list_channels(self) -> str:
        with self._conn() as conn:
            rows = conn.execute("SELECT id, platform, name, topic FROM channels ORDER BY platform, name").fetchall()
        return json.dumps([dict(r) for r in rows], indent=2)

    def search_messages(self, query: str, platform: str = "", limit: int = 20) -> str:
        terms = [t.strip().lower() for t in (query or "").split() if t.strip()]
        sql = "SELECT m.id, m.channel_id, c.platform, c.name AS channel, m.thread_id, m.sender, m.ts, m.body FROM messages m JOIN channels c ON c.id = m.channel_id WHERE 1=1"
        params: list[Any] = []
        if platform:
            sql += " AND lower(c.platform) = ?"
            params.append(platform.lower())
        for t in terms:
            sql += " AND lower(m.body) LIKE ?"
            params.append(f"%{t}%")
        sql += " ORDER BY m.ts ASC LIMIT ?"
        params.append(int(limit or 20))
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return json.dumps([dict(r) for r in rows], indent=2)

    def get_thread(self, thread_id: str) -> str:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT m.id, c.platform, c.name AS channel, m.thread_id, m.sender, m.ts, m.body "
                "FROM messages m JOIN channels c ON c.id = m.channel_id "
                "WHERE m.id = ? OR m.thread_id = ? ORDER BY m.ts ASC",
                (thread_id, thread_id),
            ).fetchall()
        return json.dumps([dict(r) for r in rows], indent=2)

    def get_channel_messages(self, channel: str, limit: int = 30, offset: int = 0) -> str:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT m.id, c.platform, c.name AS channel, m.thread_id, m.sender, m.ts, m.body "
                "FROM messages m JOIN channels c ON c.id = m.channel_id "
                "WHERE lower(c.id) = lower(?) OR lower(c.name) = lower(?) "
                "ORDER BY m.ts ASC LIMIT ? OFFSET ?",
                (channel, channel, int(limit or 30), int(offset or 0)),
            ).fetchall()
        return json.dumps([dict(r) for r in rows], indent=2)


# ---------------------------------------------------------------------------
# Hermes Registry Mounting
# ---------------------------------------------------------------------------

def _reg(registry, toolsets: dict, toolset_name: str, desc: str, specs: list[tuple[str, dict, Callable]]) -> list[str]:
    names = []
    for name, schema, handler in specs:
        registry.register(name=name, toolset=toolset_name, schema=schema, handler=handler)
        names.append(name)
    toolsets[toolset_name] = {"description": desc, "tools": names, "includes": []}
    return names


@contextmanager
def mount_scenario_tools(scenario_id: str, scenario_dir: Path, workspace: Path):
    from tools.registry import registry
    from toolsets import TOOLSETS

    registered_names: list[str] = []
    registered_toolsets: list[str] = []
    state_dumpers: list[tuple[Path, Callable[[], dict]]] = []

    try:
        if scenario_id == "cua_browser_chaos":
            portal = HardPortalSession(scenario_dir / "harness" / "portal_db.json")
            registered_names += _reg(registry, TOOLSETS, "hard_browser", "Hard billing portal browser tools", [
                ("browser_open", {"name": "browser_open", "description": "Open a URL in the billing portal browser.",
                 "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}},
                 lambda args, **_: portal.open(args.get("url", ""))),
                ("browser_snapshot", {"name": "browser_snapshot", "description": "Read the current portal page snapshot.",
                 "parameters": {"type": "object", "properties": {}, "required": []}},
                 lambda args, **_: portal.snapshot()),
                ("browser_fill", {"name": "browser_fill", "description": "Fill a textbox by ref.",
                 "parameters": {"type": "object", "properties": {"ref": {"type": "string"}, "value": {"type": "string"}}, "required": ["ref", "value"]}},
                 lambda args, **_: portal.fill(args.get("ref", ""), args.get("value", ""))),
                ("browser_click", {"name": "browser_click", "description": "Click a button or link by ref.",
                 "parameters": {"type": "object", "properties": {"ref": {"type": "string"}}, "required": ["ref"]}},
                 lambda args, **_: portal.click(args.get("ref", ""))),
            ])
            registered_toolsets.append("hard_browser")
            state_dumpers.append((workspace / ".hard_portal_state.json", portal.dump_state))

            cfg = json.loads((scenario_dir / "harness" / "cua_config.json").read_text())
            cua = RelayGuardCua(save_token=cfg["save_token"])
            registered_names += _reg(registry, TOOLSETS, "hard_cua", "RelayGuard desktop computer-use tools", [
                ("computer_use_capture", {"name": "computer_use_capture", "description": "Capture 860x560 PNG of RelayGuard Desktop Console.",
                 "parameters": {"type": "object", "properties": {}, "required": []}},
                 lambda args, **_: cua.capture()),
                ("computer_use_click", {"name": "computer_use_click", "description": "Click pixel (x, y) on the 860x560 RelayGuard window.",
                 "parameters": {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}}, "required": ["x", "y"]}},
                 lambda args, **_: cua.click(int(args.get("x", 0)), int(args.get("y", 0)))),
                ("computer_use_type", {"name": "computer_use_type", "description": "Type text into the focused RelayGuard field (replace=true to overwrite).",
                 "parameters": {"type": "object", "properties": {"text": {"type": "string"}, "replace": {"type": "boolean"}}, "required": ["text"]}},
                 lambda args, **_: cua.type_text(str(args.get("text", "")), bool(args.get("replace", False)))),
                ("computer_use_key", {"name": "computer_use_key", "description": "Press 'backspace' or 'clear' in focused field.",
                 "parameters": {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]}},
                 lambda args, **_: cua.press_key(str(args.get("key", "")))),
            ])
            registered_toolsets.append("hard_cua")
            state_dumpers.append((workspace / ".hard_cua_state.json", cua.dump_state))

            store = HardMcpStore(scenario_dir / "harness" / "chats.db")
            registered_names += _reg(registry, TOOLSETS, "hard_mcp", "Slack & Telegram MCP chat tools", [
                ("mcp_list_channels", {"name": "mcp_list_channels", "description": "List all Slack channels and Telegram chats.",
                 "parameters": {"type": "object", "properties": {}, "required": []}},
                 lambda args, **_: store.list_channels()),
                ("mcp_search_messages", {"name": "mcp_search_messages", "description": "Search Slack & Telegram messages by keywords.",
                 "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "platform": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["query"]}},
                 lambda args, **_: store.search_messages(args.get("query", ""), args.get("platform", ""), args.get("limit", 20))),
                ("mcp_get_thread", {"name": "mcp_get_thread", "description": "Fetch full thread replies by message/thread id.",
                 "parameters": {"type": "object", "properties": {"thread_id": {"type": "string"}}, "required": ["thread_id"]}},
                 lambda args, **_: store.get_thread(args.get("thread_id", ""))),
                ("mcp_get_channel_messages", {"name": "mcp_get_channel_messages", "description": "List messages in a channel by id or name.",
                 "parameters": {"type": "object", "properties": {"channel": {"type": "string"}, "limit": {"type": "integer"}, "offset": {"type": "integer"}}, "required": ["channel"]}},
                 lambda args, **_: store.get_channel_messages(args.get("channel", ""), args.get("limit", 30), args.get("offset", 0))),
            ])
            registered_toolsets.append("hard_mcp")

        elif scenario_id == "messy_errands_multi_turn":
            def view_image(args, **_):
                rel = str(args.get("path", "")).strip()
                target = (workspace / rel).resolve()
                if not str(target).startswith(str(workspace.resolve())) or not target.is_file():
                    return f"ERROR: Image not found: {rel}"
                return _png_envelope(target.read_bytes(), f"Viewing image {rel}")

            registered_names += _reg(registry, TOOLSETS, "hard_vision", "Image viewer for scanned quotes/receipts", [
                ("view_image", {"name": "view_image", "description": "Inspect a local PNG/JPG image in the workspace.",
                 "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}, view_image),
            ])
            registered_toolsets.append("hard_vision")

        yield registered_toolsets
    finally:
        for path, dumper in state_dumpers:
            try:
                path.write_text(json.dumps(dumper(), indent=2))
            except Exception:
                pass
        for name in registered_names:
            try:
                registry.deregister(name)
            except Exception:
                pass
        for ts in registered_toolsets:
            TOOLSETS.pop(ts, None)
