"""Hermes Telegram Generative UI: the agent draws charts, tables and cards as Telegram widgets."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from urllib.request import Request, urlopen

from . import render

log = logging.getLogger("hermes_telegram_generative_ui")

RULES = ("Write only body content: inline <style>, <script>, inline <svg>. It runs in a sandbox, not a browser. "
         "Hard limits: 4096 bytes after zlib (roughly 12-20 KB of HTML), 600px tall (more is clipped, nothing "
         "scrolls), 2000 nodes, 400 CSS rules. No network, no external scripts, fonts or images (data: PNG/JPEG "
         "or inline SVG only), no input/select/textarea (only <button>), no vh units, no overflow scroll, no "
         "alert or window.open. Open links with TelegramWidget.openLink(url) from a click handler. Width is "
         "about 320-430px on phones: use fluid widths, give charts a fixed pixel height. Stay compact: short "
         "class names, no comments, only the data points that matter.")
THEME = ("Use CSS variables, not fixed colors: --foreground, --muted-foreground, --card, --border, --primary, "
         "--primary-foreground, --accent, --link, --destructive, --success, --warning, --chart-1 to --chart-6, "
         "--radius, --font-sans, --font-mono. The base sheet sets text color, font and padding; give body and "
         "the outer element no background, border, outer card or banner title.")

RENDER_SCHEMA = {
    "name": "ui_render",
    "description": ("Show a finished page (chart, table, status card, small dashboard, mockup) in this Telegram "
                    "chat as a live widget, above your final reply. Answer data with a trend or comparison with a "
                    "chart. Do not announce or restate what it shows. Anything the widget would break is refused "
                    "with the reason; fix it and call again. " + RULES + " "
                    + THEME),
    "parameters": {"type": "object", "properties": {
        "html": {"type": "string", "description": "Body HTML"},
        "title": {"type": "string", "description": "Short caption under it, optional"},
    }, "required": ["html"]},
}


def _target(home):
    from gateway.config import Platform
    from gateway.run import _gateway_runner_ref
    from gateway.session_context import bound_session_env, bound_session_key

    key = bound_session_key()
    if not key or bound_session_env("HERMES_SESSION_PLATFORM") != "telegram":
        return None
    chat = bound_session_env("HERMES_SESSION_CHAT_ID")
    thread = bound_session_env("HERMES_SESSION_THREAD_ID") or ""
    if not chat or not chat.isdecimal() or (thread and not thread.isdecimal()):
        return None
    runner = _gateway_runner_ref()
    if not runner or not runner._running or runner._draining:
        return None
    entry = runner.session_store.lookup_by_session_key(key)
    if not entry or not entry.origin or (runner.config.multiplex_profiles and not entry.transport_profile):
        return None
    source = runner._restored_source(entry)
    if (not source or source.platform != Platform.TELEGRAM or source.chat_type != "dm"
            or str(source.chat_id) != chat or str(source.user_id) != chat or source.shared_session
            or str(source.thread_id or "") != thread or runner._session_key_for_source(source) != key
            or runner._resolve_profile_home_for_source(source).resolve() != home
            or not runner._is_user_authorized_for_source(source, allow_adapter_delegation=False)):
        return None
    adapter = runner._delivery_adapter_for(source)
    if adapter is None or runner._intake_adapter_for(source) is not adapter:
        return None
    current = adapter.build_source(chat_id=chat, user_id=chat, chat_type="dm", thread_id=thread or None)
    if (current.profile_route_rejected or runner._session_key_for_source(current) != key
            or runner._resolve_profile_home_for_source(current).resolve() != home):
        return None
    bot = getattr(adapter, "_bot", None)
    if not bot or not bot.token or bot.token.partition(":")[0] != str(bot.id):
        return None
    return bot.token, chat, thread


def _api(token: str, method: str, fields: dict) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    req = Request(url, data=json.dumps(fields).encode(), headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except Exception as exc:
        try:
            return json.loads(getattr(exc, "read", lambda: b"")())
        except Exception:
            return {"ok": False, "description": type(exc).__name__}


def register(ctx):
    from hermes_constants import get_hermes_home
    home = Path(get_hermes_home()).resolve()

    def show(args: dict, **_) -> str:
        target = _target(home)
        if not target:
            return json.dumps({"ok": False, "error": "No verified private Telegram route for this session"})
        token, chat, thread = target
        doc = render.page(str(args.get("html") or ""))
        title = str(args.get("title") or "")[:1024]
        base = {"chat_id": chat, "disable_notification": True}
        if thread:
            base["message_thread_id"] = int(thread)
        issues = render.check(doc)
        if issues:
            return json.dumps({"ok": False, "error": "Not sent, fix and retry: " + "; ".join(issues)})
        res = _api(token, "sendWidget", {**base, "html": doc, **({"caption": title} if title else {})})
        if res.get("ok"):
            return json.dumps({"ok": True, "message_id": res["result"]["message_id"],
                               "note": "Shown above your reply. Do not restate it."})
        log.warning("sendWidget failed: %s", res.get("description"))
        return json.dumps({"ok": False, "error": res.get("description") or "sendWidget failed"})

    ctx.register_tool(name="ui_render", toolset="ui", schema=RENDER_SCHEMA, handler=show,
                      description=RENDER_SCHEMA["description"], emoji="🖼")
