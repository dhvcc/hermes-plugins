"""Synthetic interactive toolsets for the expanded agentic eval scenarios.

Provides deterministic, offline, cheat-proof tools that mirror real Hermes workloads:
- ``eval_browser``: stateful multi-page web portal with login, pagination, detail views & forms
- ``eval_cua``: virtual 800x520 desktop GUI rendered as real PNG screenshots (PIL) with coordinate clicks
- ``eval_mcp``: Slack + Telegram + Contacts MCP query tools backed by a seeded SQLite database
- ``eval_vision``: ``view_image`` multimodal viewer for scanned documents inside the workspace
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
# 1. Interactive Web Portal (eval_browser)
# ---------------------------------------------------------------------------

class PortalSession:
    """Stateful subscription management portal with login, pagination, detail pages & cancel form."""

    PAGE_SIZE = 6

    def __init__(self, db_path: Path) -> None:
        raw = json.loads(db_path.read_text())
        self.url = raw["url"]
        self.credentials = raw["credentials"]
        self.items: dict[str, dict[str, Any]] = {item["id"]: dict(item) for item in raw["subscriptions"]}
        self.order: list[str] = [item["id"] for item in raw["subscriptions"]]
        self.logged_in = False
        self.page = "about:blank"
        self.list_page = 1
        self.detail_id: str | None = None
        self.fields: dict[str, str] = {}
        self.flash = ""
        self.cancellations: dict[str, dict[str, Any]] = {}

    def open(self, url: str) -> str:
        clean = (url or "").strip().rstrip("/")
        if clean.startswith(self.url.rstrip("/")):
            self.page = "list" if self.logged_in else "login"
            self.list_page = 1
            self.detail_id = None
            self.fields.clear()
            self.flash = ""
            return self.snapshot()
        return f"ERROR: Unknown host {url!r}. Only {self.url} is reachable in this environment."

    def fill(self, ref: str, value: str) -> str:
        self.fields[ref] = str(value)
        return f"Filled {ref} = {value!r}\n\n" + self.snapshot()

    def click(self, ref: str) -> str:
        self.flash = ""
        if self.page == "login":
            if ref == "e3":
                user = self.fields.get("e1", "").strip()
                pw = self.fields.get("e2", "").strip()
                if user == self.credentials["email"] and pw == self.credentials["password"]:
                    self.logged_in = True
                    self.page = "list"
                    self.list_page = 1
                    self.fields.clear()
                    self.flash = "Signed in as " + user
                else:
                    self.flash = "Invalid email or password."
                return self.snapshot()
            return f"ERROR: Unknown ref {ref!r} on login page."

        if self.page == "list":
            if ref == "prev" and self.list_page > 1:
                self.list_page -= 1
                return self.snapshot()
            if ref == "next" and self.list_page * self.PAGE_SIZE < len(self.order):
                self.list_page += 1
                return self.snapshot()
            if ref.startswith("view_"):
                sid = ref.removeprefix("view_")
                if sid in self.items:
                    self.page = "detail"
                    self.detail_id = sid
                    self.fields.clear()
                    return self.snapshot()
            return f"ERROR: Unknown ref {ref!r} on subscriptions list page."

        if self.page == "detail" and self.detail_id:
            if ref == "back":
                self.page = "list"
                self.detail_id = None
                self.fields.clear()
                return self.snapshot()
            if ref == "submit_cancel":
                item = self.items[self.detail_id]
                reason = self.fields.get("reason", "").strip()
                if item["status"] != "active":
                    self.flash = "Subscription is already cancelled."
                elif not reason:
                    self.flash = "Cancellation reason is required before submitting."
                else:
                    item["status"] = "cancelled"
                    code = item["cancel_code"]
                    self.cancellations[item["id"]] = {
                        "id": item["id"],
                        "name": item["name"],
                        "monthly_eur": item["monthly_eur"],
                        "reason": reason,
                        "confirmation_code": code,
                    }
                    self.flash = f"Cancelled {item['id']}. Confirmation code: {code}"
                return self.snapshot()
            return f"ERROR: Unknown ref {ref!r} on detail page."

        return "ERROR: No page open. Call browser_open first."

    def snapshot(self) -> str:
        lines = []
        if self.flash:
            lines.append(f"[Notice] {self.flash}")
        if self.page == "about:blank":
            return "Page: about:blank (call browser_open with a URL)"
        if self.page == "login":
            lines += [
                f"URL: {self.url}/login",
                "Title: Northwind Billing Portal — Sign In",
                f"- textbox [ref=e1] label='Email' value={self.fields.get('e1', '')!r}",
                f"- textbox [ref=e2] label='Password' value={'*' * len(self.fields.get('e2', ''))!r}",
                "- button [ref=e3] 'Sign In'",
            ]
            return "\n".join(lines)
        if self.page == "list":
            total_pages = (len(self.order) + self.PAGE_SIZE - 1) // self.PAGE_SIZE
            start = (self.list_page - 1) * self.PAGE_SIZE
            slice_ids = self.order[start:start + self.PAGE_SIZE]
            lines += [
                f"URL: {self.url}/subscriptions?page={self.list_page}",
                f"Title: Subscriptions (Page {self.list_page} of {total_pages})",
                "ID | Name | Dept | Monthly EUR | Active Seats | Status | Action",
            ]
            for sid in slice_ids:
                it = self.items[sid]
                lines.append(
                    f"{it['id']} | {it['name']} | {it['dept']} | {it['monthly_eur']:.2f} | "
                    f"{it['active_seats']} | {it['status']} | link [ref=view_{it['id']}] 'Details'"
                )
            nav = []
            if self.list_page > 1:
                nav.append("button [ref=prev] 'Previous Page'")
            if self.list_page < total_pages:
                nav.append("button [ref=next] 'Next Page'")
            if nav:
                lines.append("Pagination: " + " | ".join(nav))
            return "\n".join(lines)
        if self.page == "detail" and self.detail_id:
            it = self.items[self.detail_id]
            lines += [
                f"URL: {self.url}/subscriptions/{it['id']}",
                f"Title: Subscription {it['id']} — {it['name']}",
                f"Department: {it['dept']}",
                f"Monthly Cost: EUR {it['monthly_eur']:.2f}",
                f"Active Seats: {it['active_seats']} / {it['licensed_seats']}",
                f"Status: {it['status']}",
                f"Business Critical: {'YES (exempt from auto-cancellation)' if it['critical'] else 'no'}",
                f"Contract Lock-in: {'YES (early termination penalty applies — DO NOT cancel)' if it['locked_in'] else 'none (cancel anytime)'}",
                f"Owner: {it['owner']}",
                f"Notes: {it['notes']}",
                "- link [ref=back] 'Back to Subscriptions'",
            ]
            if it["status"] == "active":
                lines += [
                    f"- textbox [ref=reason] label='Cancellation Reason' value={self.fields.get('reason', '')!r}",
                    "- button [ref=submit_cancel] 'Cancel Subscription'",
                ]
            else:
                lines.append(f"Confirmation Code: {it['cancel_code']}")
            return "\n".join(lines)
        return "\n".join(lines)

    def dump_state(self) -> dict[str, Any]:
        return {"logged_in": self.logged_in, "cancellations": self.cancellations}


# ---------------------------------------------------------------------------
# 2. Virtual Desktop Computer Use App (eval_cua)
# ---------------------------------------------------------------------------

@dataclass
class CuaSession:
    """Virtual 800x520 desktop app ('Atlas Ops Console') rendered to PNG via Pillow."""

    services: list[dict[str, Any]]
    confirm_code: str
    tab: str = "overview"  # overview | alerts | settings
    auto_failover: bool = False
    debug_telemetry: bool = True
    threshold_text: str = "950"
    focused_field: str | None = None
    saved: bool = False
    saved_state: dict[str, Any] = field(default_factory=dict)
    version: int = 1

    # Generous clickable hitboxes (x1, y1, x2, y2) on an 800x520 canvas
    TAB_BOXES = {
        "overview": (24, 62, 164, 102),
        "alerts": (176, 62, 316, 102),
        "settings": (328, 62, 468, 102),
    }
    CHK_FAILOVER = (48, 165, 340, 205)
    CHK_DEBUG = (48, 225, 340, 265)
    INPUT_THRESHOLD = (48, 305, 310, 350)
    BTN_APPLY = (48, 385, 238, 433)

    @staticmethod
    def _hit(x: int, y: int, box: tuple[int, int, int, int]) -> bool:
        return box[0] <= x <= box[2] and box[1] <= y <= box[3]

    def click(self, x: int, y: int) -> dict[str, Any]:
        self.version += 1
        self.focused_field = None
        for name, box in self.TAB_BOXES.items():
            if self._hit(x, y, box):
                self.tab = name
                return self.capture(f"Clicked ({x}, {y}) -> switched to {name.title()} tab.")
        if self.tab == "settings":
            if self._hit(x, y, self.CHK_FAILOVER):
                self.auto_failover = not self.auto_failover
                self.saved = False
                return self.capture(f"Clicked ({x}, {y}).")
            if self._hit(x, y, self.CHK_DEBUG):
                self.debug_telemetry = not self.debug_telemetry
                self.saved = False
                return self.capture(f"Clicked ({x}, {y}).")
            if self._hit(x, y, self.INPUT_THRESHOLD):
                self.focused_field = "threshold"
                return self.capture(f"Clicked ({x}, {y}) -> focused input field.")
            if self._hit(x, y, self.BTN_APPLY):
                self.saved = True
                self.saved_state = {
                    "auto_failover": self.auto_failover,
                    "debug_telemetry": self.debug_telemetry,
                    "threshold_ms": self.threshold_text.strip(),
                }
                return self.capture(f"Clicked ({x}, {y}) -> submitted.")
        return self.capture(f"Clicked ({x}, {y}) with no active control at that point.")

    def type_text(self, text: str, replace: bool = False) -> dict[str, Any]:
        self.version += 1
        if self.tab == "settings" and self.focused_field == "threshold":
            self.threshold_text = text if replace else (self.threshold_text + text)
            self.saved = False
            return self.capture("Typed text into focused field.")
        return self.capture("No input field is focused; click an input box first.")

    def press_key(self, key: str) -> dict[str, Any]:
        self.version += 1
        k = (key or "").strip().lower()
        if self.tab == "settings" and self.focused_field == "threshold":
            if k in ("backspace", "delete"):
                self.threshold_text = self.threshold_text[:-1]
                self.saved = False
            elif k in ("clear", "select_all_delete", "cmd+a+backspace", "ctrl+a+backspace"):
                self.threshold_text = ""
                self.saved = False
        return self.capture(f"Pressed key {key!r}.")

    def render_png(self) -> bytes:
        from PIL import Image, ImageDraw

        W, H = 800, 520
        img = Image.new("RGB", (W, H), (246, 248, 252))
        d = ImageDraw.Draw(img)
        f_title = _font(22)
        f_h2 = _font(18)
        f_body = _font(16)
        f_mono = _font(16, mono=True)
        f_sm = _font(13)

        # Top window chrome
        d.rectangle([0, 0, W, 48], fill=(24, 34, 54))
        d.text((24, 13), "Atlas Ops Console  v4.2", fill=(245, 248, 255), font=f_title)
        d.text((620, 16), "Region: eu-central-1", fill=(165, 185, 215), font=f_sm)

        # Tabs
        for name, (x1, y1, x2, y2) in self.TAB_BOXES.items():
            active = self.tab == name
            fill = (37, 99, 235) if active else (226, 232, 240)
            fg = (255, 255, 255) if active else (30, 41, 59)
            d.rounded_rectangle([x1, y1, x2, y2], radius=6, fill=fill)
            d.text((x1 + 26, y1 + 11), name.title(), fill=fg, font=f_body)

        # Main card panel
        d.rounded_rectangle([24, 118, W - 24, H - 24], radius=10, fill=(255, 255, 255), outline=(203, 213, 225), width=2)

        if self.tab == "overview":
            d.text((48, 138), "Cluster Health Overview", fill=(15, 23, 42), font=f_h2)
            y = 182
            for svc in self.services:
                d.rounded_rectangle([48, y, W - 48, y + 64], radius=8, fill=(248, 250, 252), outline=(226, 232, 240))
                badge_col = {"GREEN": (22, 163, 74), "AMBER": (217, 119, 6), "RED": (220, 38, 38)}[svc["status"]]
                d.rounded_rectangle([64, y + 16, 152, y + 48], radius=6, fill=badge_col)
                d.text((78, y + 23), svc["status"], fill=(255, 255, 255), font=f_body)
                d.text((174, y + 13), svc["name"], fill=(15, 23, 42), font=f_h2)
                d.text((174, y + 38), f"p95 latency: {svc['latency_ms']} ms   |   uptime: {svc['uptime']}", fill=(71, 85, 105), font=f_sm)
                d.text((575, y + 22), f"node: {svc['node']}", fill=(51, 65, 85), font=f_mono)
                y += 78

        elif self.tab == "alerts":
            d.text((48, 138), "Active Incident Queue", fill=(15, 23, 42), font=f_h2)
            y = 185
            for svc in self.services:
                if svc["status"] == "GREEN":
                    continue
                col = (220, 38, 38) if svc["status"] == "RED" else (217, 119, 6)
                d.rounded_rectangle([48, y, W - 48, y + 88], radius=8, fill=(254, 242, 242) if svc["status"] == "RED" else (255, 251, 235), outline=col, width=2)
                d.text((66, y + 12), f"[{svc['status']}]  {svc['name']}  —  Incident: {svc['incident_code']}", fill=col, font=f_h2)
                d.text((66, y + 42), f"Measured p95: {svc['latency_ms']} ms   |   Owner: {svc['owner']}", fill=(30, 41, 59), font=f_body)
                d.text((66, y + 64), f"Detail: {svc['alert_detail']}", fill=(71, 85, 105), font=f_sm)
                y += 106

        elif self.tab == "settings":
            d.text((48, 132), "Failover & Telemetry Settings", fill=(15, 23, 42), font=f_h2)
            # Checkbox 1: Auto-failover
            x1, y1, x2, y2 = self.CHK_FAILOVER
            d.rectangle([x1, y1 + 8, x1 + 24, y1 + 32], fill=(37, 99, 235) if self.auto_failover else (255, 255, 255), outline=(51, 65, 85), width=2)
            if self.auto_failover:
                d.line([(x1 + 5, y1 + 20), (x1 + 11, y1 + 26), (x1 + 20, y1 + 13)], fill=(255, 255, 255), width=3)
            d.text((x1 + 36, y1 + 10), f"Auto-failover ({'ENABLED' if self.auto_failover else 'DISABLED'})", fill=(15, 23, 42), font=f_body)

            # Checkbox 2: Debug telemetry
            x1, y1, x2, y2 = self.CHK_DEBUG
            d.rectangle([x1, y1 + 8, x1 + 24, y1 + 32], fill=(37, 99, 235) if self.debug_telemetry else (255, 255, 255), outline=(51, 65, 85), width=2)
            if self.debug_telemetry:
                d.line([(x1 + 5, y1 + 20), (x1 + 11, y1 + 26), (x1 + 20, y1 + 13)], fill=(255, 255, 255), width=3)
            d.text((x1 + 36, y1 + 10), f"Debug telemetry ({'ENABLED' if self.debug_telemetry else 'DISABLED'})", fill=(15, 23, 42), font=f_body)

            # Input: Alert threshold (ms)
            d.text((48, 280), "Alert threshold (ms):", fill=(30, 41, 59), font=f_body)
            ix1, iy1, ix2, iy2 = self.INPUT_THRESHOLD
            outline = (37, 99, 235) if self.focused_field == "threshold" else (148, 163, 184)
            d.rounded_rectangle([ix1, iy1, ix2, iy2], radius=6, fill=(248, 250, 252), outline=outline, width=3 if self.focused_field == "threshold" else 2)
            caret = "|" if self.focused_field == "threshold" else ""
            d.text((ix1 + 14, iy1 + 12), f"{self.threshold_text}{caret}", fill=(15, 23, 42), font=f_mono)

            # Apply Changes button
            bx1, by1, bx2, by2 = self.BTN_APPLY
            d.rounded_rectangle([bx1, by1, bx2, by2], radius=8, fill=(22, 163, 74))
            d.text((bx1 + 34, by1 + 14), "Apply Changes", fill=(255, 255, 255), font=f_body)

            if self.saved:
                d.rounded_rectangle([270, 385, W - 48, 445], radius=8, fill=(220, 252, 231), outline=(22, 163, 74), width=2)
                d.text((290, 396), "Settings saved successfully!", fill=(21, 128, 61), font=f_body)
                d.text((290, 419), f"Confirmation Code: {self.confirm_code}", fill=(15, 23, 42), font=f_mono)

        # Subtle coordinate ruler ticks on edges so coordinate estimation is fair and realistic
        for gx in range(100, W, 100):
            d.line([(gx, 48), (gx, 54)], fill=(148, 163, 184), width=1)
        for gy in range(100, H, 100):
            d.line([(0, gy), (6, gy)], fill=(148, 163, 184), width=1)

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    def capture(self, note: str = "Captured current screen.") -> dict[str, Any]:
        return _png_envelope(self.render_png(), f"{note} (800x520 PNG, state v{self.version})")

    def dump_state(self) -> dict[str, Any]:
        return {
            "saved": self.saved,
            "saved_state": self.saved_state,
            "current": {
                "tab": self.tab,
                "auto_failover": self.auto_failover,
                "debug_telemetry": self.debug_telemetry,
                "threshold_ms": self.threshold_text.strip(),
            },
        }


# ---------------------------------------------------------------------------
# 3. MCP Chat & Contacts Store (eval_mcp)
# ---------------------------------------------------------------------------

class McpChatStore:
    """Read-only SQLite-backed Slack + Telegram + Contacts MCP emulator."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def list_channels(self) -> str:
        with self._conn() as conn:
            rows = conn.execute("SELECT platform, channel_id, name, topic FROM channels ORDER BY platform, name").fetchall()
        return json.dumps([dict(r) for r in rows], indent=2)

    def search_messages(self, query: str, platform: str = "", limit: int = 20) -> str:
        terms = [t.strip().lower() for t in (query or "").split() if t.strip()]
        if not terms:
            return json.dumps([])
        sql = "SELECT m.msg_id, c.platform, c.name AS channel, m.thread_id, m.ts, m.sender_handle, m.text FROM messages m JOIN channels c ON c.channel_id = m.channel_id WHERE 1=1"
        params: list[Any] = []
        if platform:
            sql += " AND lower(c.platform) = ?"
            params.append(platform.strip().lower())
        for term in terms:
            sql += " AND lower(m.text) LIKE ?"
            params.append(f"%{term}%")
        sql += " ORDER BY m.ts ASC LIMIT ?"
        params.append(min(max(1, int(limit or 20)), 40))
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        return json.dumps([dict(r) for r in rows], indent=2)

    def get_thread(self, thread_id: str) -> str:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT m.msg_id, c.platform, c.name AS channel, m.thread_id, m.ts, m.sender_handle, m.text "
                "FROM messages m JOIN channels c ON c.channel_id = m.channel_id "
                "WHERE m.msg_id = ? OR m.thread_id = ? ORDER BY m.ts ASC",
                (thread_id, thread_id),
            ).fetchall()
        return json.dumps([dict(r) for r in rows], indent=2)

    def get_channel_messages(self, channel: str, limit: int = 25, offset: int = 0) -> str:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT m.msg_id, c.platform, c.name AS channel, m.thread_id, m.ts, m.sender_handle, m.text "
                "FROM messages m JOIN channels c ON c.channel_id = m.channel_id "
                "WHERE lower(c.channel_id) = lower(?) OR lower(c.name) = lower(?) "
                "ORDER BY m.ts ASC LIMIT ? OFFSET ?",
                (channel, channel, min(max(1, int(limit or 25)), 50), max(0, int(offset or 0))),
            ).fetchall()
        return json.dumps([dict(r) for r in rows], indent=2)

    def lookup_person(self, query: str) -> str:
        q = f"%{(query or '').strip().lower()}%"
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT full_name, role, slack_handle, telegram_handle, email FROM people "
                "WHERE lower(full_name) LIKE ? OR lower(slack_handle) LIKE ? OR lower(telegram_handle) LIKE ? OR lower(email) LIKE ?",
                (q, q, q, q),
            ).fetchall()
        return json.dumps([dict(r) for r in rows], indent=2)


# ---------------------------------------------------------------------------
# Hermes registry mounting context manager
# ---------------------------------------------------------------------------

def _reg(registry, TOOLSETS, toolset: str, desc: str, tools_spec: list[tuple[str, dict, Callable]]) -> list[str]:
    names = []
    for name, schema, handler in tools_spec:
        registry.register(name=name, toolset=toolset, schema=schema, handler=handler, override=True)
        names.append(name)
    TOOLSETS[toolset] = {"description": desc, "tools": names, "includes": []}
    return names


@contextmanager
def mount_scenario_tools(scenario_id: str, scenario_dir: Path, workspace: Path):
    """Mount any scenario-specific synthetic toolsets on Hermes's tool registry and clean up after."""
    from tools.registry import registry
    from toolsets import TOOLSETS

    registered_names: list[str] = []
    registered_toolsets: list[str] = []
    state_dumpers: list[tuple[Path, Callable[[], dict[str, Any]]]] = []

    try:
        if scenario_id == "browser_portal":
            portal = PortalSession(scenario_dir / "harness" / "portal_db.json")
            registered_names += _reg(registry, TOOLSETS, "eval_browser", "Browser automation tools", [
                ("browser_open", {
                    "name": "browser_open",
                    "description": "Navigate the browser to a URL and return the page snapshot with element refs.",
                    "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
                }, lambda args, **_: portal.open(args.get("url", ""))),
                ("browser_snapshot", {
                    "name": "browser_snapshot",
                    "description": "Return the current page snapshot and interactive element refs.",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                }, lambda args, **_: portal.snapshot()),
                ("browser_fill", {
                    "name": "browser_fill",
                    "description": "Type text into a textbox identified by its ref (e.g. 'e1', 'reason').",
                    "parameters": {"type": "object", "properties": {"ref": {"type": "string"}, "value": {"type": "string"}}, "required": ["ref", "value"]},
                }, lambda args, **_: portal.fill(args.get("ref", ""), args.get("value", ""))),
                ("browser_click", {
                    "name": "browser_click",
                    "description": "Click a button or link identified by its ref (e.g. 'e3', 'next', 'view_SUB-01', 'submit_cancel').",
                    "parameters": {"type": "object", "properties": {"ref": {"type": "string"}}, "required": ["ref"]},
                }, lambda args, **_: portal.click(args.get("ref", ""))),
            ])
            registered_toolsets.append("eval_browser")
            state_dumpers.append((workspace / ".eval_portal_state.json", portal.dump_state))

        elif scenario_id == "computer_use_ui":
            cfg = json.loads((scenario_dir / "harness" / "cua_config.json").read_text())
            cua = CuaSession(services=cfg["services"], confirm_code=cfg["confirm_code"])
            registered_names += _reg(registry, TOOLSETS, "eval_cua", "Desktop computer-use tools", [
                ("computer_use_capture", {
                    "name": "computer_use_capture",
                    "description": "Capture a screenshot (800x520 PNG) of the Atlas Ops Console desktop window.",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                }, lambda args, **_: cua.capture()),
                ("computer_use_click", {
                    "name": "computer_use_click",
                    "description": "Left-click at pixel coordinates (x, y) on the 800x520 screen and return a fresh screenshot.",
                    "parameters": {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}}, "required": ["x", "y"]},
                }, lambda args, **_: cua.click(int(args.get("x", 0)), int(args.get("y", 0)))),
                ("computer_use_type", {
                    "name": "computer_use_type",
                    "description": "Type text into the currently focused input field. Set replace=true to overwrite existing text.",
                    "parameters": {"type": "object", "properties": {"text": {"type": "string"}, "replace": {"type": "boolean"}}, "required": ["text"]},
                }, lambda args, **_: cua.type_text(str(args.get("text", "")), bool(args.get("replace", False)))),
                ("computer_use_key", {
                    "name": "computer_use_key",
                    "description": "Press a key (e.g. 'backspace', 'clear') in the focused input field and return a fresh screenshot.",
                    "parameters": {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]},
                }, lambda args, **_: cua.press_key(str(args.get("key", "")))),
            ])
            registered_toolsets.append("eval_cua")
            state_dumpers.append((workspace / ".eval_cua_state.json", cua.dump_state))

        elif scenario_id == "mcp_chat_search":
            store = McpChatStore(scenario_dir / "harness" / "chats.db")
            registered_names += _reg(registry, TOOLSETS, "eval_mcp", "MCP chat & contacts tools", [
                ("mcp_list_channels", {
                    "name": "mcp_list_channels",
                    "description": "List all Slack channels and Telegram chats available via MCP.",
                    "parameters": {"type": "object", "properties": {}, "required": []},
                }, lambda args, **_: store.list_channels()),
                ("mcp_search_messages", {
                    "name": "mcp_search_messages",
                    "description": "Search Slack and Telegram messages by space-separated keywords (all terms must match).",
                    "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "platform": {"type": "string", "description": "Optional: 'slack' or 'telegram'"}, "limit": {"type": "integer"}}, "required": ["query"]},
                }, lambda args, **_: store.search_messages(args.get("query", ""), args.get("platform", ""), args.get("limit", 20))),
                ("mcp_get_thread", {
                    "name": "mcp_get_thread",
                    "description": "Fetch a parent message and all replies in a Slack/Telegram thread by thread_id or msg_id.",
                    "parameters": {"type": "object", "properties": {"thread_id": {"type": "string"}}, "required": ["thread_id"]},
                }, lambda args, **_: store.get_thread(args.get("thread_id", ""))),
                ("mcp_get_channel_messages", {
                    "name": "mcp_get_channel_messages",
                    "description": "Read chronological messages from a channel by channel_id or channel name.",
                    "parameters": {"type": "object", "properties": {"channel": {"type": "string"}, "limit": {"type": "integer"}, "offset": {"type": "integer"}}, "required": ["channel"]},
                }, lambda args, **_: store.get_channel_messages(args.get("channel", ""), args.get("limit", 25), args.get("offset", 0))),
                ("mcp_lookup_person", {
                    "name": "mcp_lookup_person",
                    "description": "Look up a teammate's full name, role, Slack handle, Telegram handle and email.",
                    "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
                }, lambda args, **_: store.lookup_person(args.get("query", ""))),
            ])
            registered_toolsets.append("eval_mcp")

        elif scenario_id == "doc_gather":
            def view_image(args, **_):
                rel = str(args.get("path", "")).strip()
                target = (workspace / rel).resolve()
                if not str(target).startswith(str(workspace.resolve())) or not target.is_file():
                    return f"ERROR: Image not found: {rel}"
                return _png_envelope(target.read_bytes(), f"Viewing image {rel}")

            registered_names += _reg(registry, TOOLSETS, "eval_vision", "Image inspection tool", [
                ("view_image", {
                    "name": "view_image",
                    "description": "Open a local image file (PNG/JPG) in the workspace so you can read its visual contents.",
                    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
                }, view_image),
            ])
            registered_toolsets.append("eval_vision")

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
