"""Resolve a private Telegram route using the receiving bot recorded by the gateway."""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class Destination:
    bot: int
    chat: str
    thread: Optional[str]
    token: str = field(repr=False, compare=False)
    transport: Optional[str] = None


def destination(home: Path, key: str) -> Optional[Destination]:
    from gateway.run import _gateway_runner_ref
    from gateway.config import Platform
    from hermes_constants import hermes_home_key
    runner = _gateway_runner_ref()
    if not runner or not runner._running or runner._draining:
        return None
    entry = runner.session_store.lookup_by_session_key(key)
    if not entry or not entry.origin:
        return None
    if runner.config.multiplex_profiles and not entry.transport_profile:
        return None
    source = runner._restored_source(entry)
    if (source is None or source.platform != Platform.TELEGRAM or source.chat_type != "dm"
            or not source.chat_id or not str(source.chat_id).isdecimal()
            or str(source.user_id) != str(source.chat_id) or source.shared_session):
        return None
    if source.thread_id and not str(source.thread_id).isdecimal():
        return None
    if (runner._session_key_for_source(source) != key
            or hermes_home_key(runner._resolve_profile_home_for_source(source)) != str(home)
            or not runner._is_user_authorized_for_source(source, allow_adapter_delegation=False)):
        return None
    adapter = runner._delivery_adapter_for(source)
    if adapter is None or runner._intake_adapter_for(source) is not adapter:
        return None
    # A retained session can outlive a change in the topic table.
    current = adapter.build_source(chat_id=source.chat_id, user_id=source.user_id,
                                   chat_type="dm", thread_id=source.thread_id)
    if (current.profile_route_rejected or runner._session_key_for_source(current) != key
            or hermes_home_key(runner._resolve_profile_home_for_source(current)) != str(home)):
        return None
    bot = getattr(adapter, "_bot", None)
    if not bot or not bot.token or bot.token.partition(":")[0] != str(bot.id):
        return None
    return Destination(bot.id, str(source.chat_id), str(source.thread_id) if source.thread_id else None,
                       bot.token, entry.transport_profile)
