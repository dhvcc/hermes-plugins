"""One silent status message in the Telegram home chat while the gateway is down: sent as the Telegram
connection stops, deleted when it connects again. Pair with platforms.telegram.gateway_restart_notification:
false so Hermes' own shutdown and online pings stay quiet."""
import asyncio
import json
import logging
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

log = logging.getLogger("hermes_offline_status")
TEXT = {"en": {"restart": "🔄 Hermes is restarting…", "stop": "⏸ Hermes stopped at {t}"},
        "ru": {"restart": "🔄 Hermes перезапускается…", "stop": "⏸ Hermes остановлен в {t}"}}


def _api(token, method, body):
    req = Request(f"https://api.telegram.org/bot{token}/{method}", json.dumps(body).encode(),
                  {"Content-Type": "application/json"})
    with urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def _state_lock(state):
    lock = state.with_suffix(".lock").open("a")
    try:
        if sys.platform == "win32":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
    except BaseException:
        lock.close()
        raise
    return lock


def _clear(state, token, chat):
    with _state_lock(state):
        try:
            data = json.loads(state.read_text())
        except FileNotFoundError:
            return
        if data.get("bot_id") != token.partition(":")[0] or data.get("chat") != chat:
            state.replace(state.with_suffix(".unverified"))
            return
        if data.get("mid") is None:
            state.unlink()
            return
        try:
            result = _api(token, "deleteMessage", {"chat_id": chat, "message_id": data["mid"]})
        except HTTPError as exc:
            with exc:
                if exc.code not in (400, 401, 403, 404):
                    raise
                missing = exc.code == 400 and b"message to delete not found" in exc.read().lower()
            if not missing:
                state.replace(state.with_suffix(".rejected"))
                log.warning("offline-status: cannot remove previous status (HTTP %s)", exc.code)
                return
        else:
            if result.get("ok") is not True:
                raise RuntimeError("Telegram did not confirm status deletion")
        state.unlink()


def register(ctx):
    from agent.runtime_scope import bind_profile_scope
    from agent.secret_scope import get_secret
    from hermes_constants import get_hermes_home
    from utils.files import atomic_json_write
    home = Path(get_hermes_home()).resolve()
    state = home / "logs" / "offline-status.json"
    with bind_profile_scope(home):
        token = get_secret("TELEGRAM_BOT_TOKEN")
        chat = str(ctx.get_config("chat_id", None) or get_secret("TELEGRAM_HOME_CHANNEL") or "")
    lang = str(ctx.get_config("language", "en") or "en")[:2]
    if not chat or not token:
        return
    state.parent.mkdir(parents=True, exist_ok=True)

    def send_off():
        with _state_lock(state):
            if state.exists():
                return
            from gateway.restart_notice import planned_restart_marker_path
            kind = "restart" if planned_restart_marker_path().exists() else "stop"
            text = TEXT.get(lang, TEXT["en"])[kind].format(t=time.strftime("%H:%M"))
            data = {"chat": chat, "bot_id": token.partition(":")[0], "mid": None}
            atomic_json_write(state, data, mode=0o600, fsync_dir=True)
            result = _api(token, "sendMessage", {"chat_id": chat, "disable_notification": True, "text": text})
            data["mid"] = result["result"]["message_id"]
            atomic_json_write(state, data, mode=0o600, fsync_dir=True)

    def telegram(app, adapter):
        if app.bot.token != token or getattr(adapter, "_offline_status_wrapped", False):
            return
        original = adapter.disconnect

        async def clear_when_online():
            failures = 0
            while state.exists():
                if adapter.is_connected and not getattr(adapter, "send_path_degraded", False):
                    try:
                        await asyncio.to_thread(_clear, state, token, chat)
                        return
                    except Exception as exc:
                        failures += 1
                        log.warning("offline-status: delete failed (%s)", type(exc).__name__)
                        if failures >= 3:
                            return
                await asyncio.sleep(3 * 2 ** failures)

        cleanup = asyncio.create_task(clear_when_online())

        async def disconnect(*args, **kwargs):
            cleanup.cancel()
            try:
                await asyncio.wait_for(asyncio.to_thread(send_off), 8)
            except Exception as exc:
                log.warning("offline-status: send failed (%s)", type(exc).__name__)
            return await original(*args, **kwargs)

        adapter.disconnect = disconnect
        adapter._offline_status_wrapped = True

    ctx.register_telegram_handler(telegram)
