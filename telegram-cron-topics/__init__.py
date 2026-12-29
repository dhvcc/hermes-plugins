import logging
import sys
import threading
from dataclasses import replace
from pathlib import Path

log = logging.getLogger("telegram_cron_topics")


def destination(runner, home, name, target):
    from gateway.config import Platform
    from gateway.profile_routing import match_profile_route
    if not runner or not runner._running or runner._draining or not runner.config.multiplex_profiles:
        raise ValueError("gateway unavailable")
    routes = runner.config.profile_routes
    matches = [r for r in routes if r.enabled and r.name == name and r.platform == "telegram"
               and r.profile == home.name and r.bot_profile and r.chat_id and r.thread_id]
    if len(matches) != 1:
        raise ValueError("missing or ambiguous topic route")
    route = matches[0]
    chat, topic = route.chat_id, route.thread_id
    if (not chat.isdecimal() or not topic.isdecimal() or str(target.get("chat_id")) != chat
            or str(target.get("thread_id") or "") != topic):
        raise ValueError("destination outside configured topic")
    if match_profile_route(routes, "telegram", chat_id=chat, thread_id=topic, user_id=chat,
                           adapter_profile=route.bot_profile) is not route:
        raise ValueError("topic route shadowed")
    adapter = runner._profile_adapters.get(route.bot_profile, {}).get(Platform.TELEGRAM)
    if not adapter or not getattr(adapter, "_bot", None):
        raise ValueError("receiving bot offline")
    source = adapter.build_source(chat_id=chat, user_id=chat, chat_type="dm", thread_id=topic)
    if (source.profile_route_rejected or source.shared_session
            or runner._resolve_profile_home_for_source(source).resolve() != home
            or not runner._is_user_authorized_for_source(source, allow_adapter_delegation=False)):
        raise ValueError("topic authorization failed")
    return adapter


def register(ctx):
    from cron import scheduler_delivery as delivery
    from gateway.config import Platform, PlatformConfig
    from hermes_constants import get_hermes_home
    root = Path(get_hermes_home()).resolve()
    routes = {(root / "profiles" / profile).resolve(): name
              for profile, name in ctx.get_config("routes", {}).items()}
    if not routes:
        return
    prepare = delivery._prepare_target_delivery
    metadata = delivery._live_route_metadata
    standalone = delivery._deliver_standalone

    def prepare_topic(job, target, **kw):
        if target.get("platform") != "telegram":
            return prepare(job, target, **kw)
        home = Path(get_hermes_home()).resolve()
        name = routes.get(home)
        if not name:
            return prepare(job, target, **kw)
        from gateway.run import _gateway_runner_ref
        try:
            adapter = destination(_gateway_runner_ref(), home, name, target)
        except Exception as exc:
            delivery._note_target_error(job, f"Telegram route {name} refused: {exc}", kw["delivery_errors"])
            return None
        platform = Platform.TELEGRAM
        cfg = kw["config"]
        kw["adapters"] = {platform: adapter}
        kw["config"] = replace(cfg, platforms={**cfg.platforms, platform: PlatformConfig(enabled=True)})
        result = prepare(job, target, **kw)
        if result is None:
            return None
        if result.runtime_adapter is not adapter or str(result.thread_id) != str(target["thread_id"]):
            delivery._note_target_error(job, f"Telegram route {name} changed", kw["delivery_errors"])
            return None
        result.strict_telegram_topic = name
        log.info("Cron %s using route %s", job["id"], name)
        return result

    def topic_metadata(t):
        if not getattr(t, "strict_telegram_topic", None):
            return metadata(t)
        # The Telegram adapter protects both text and media from root-chat retries on this path.
        topic = str(t.thread_id)
        fields = {"thread_id": topic, "notify": t.notify_delivery, "telegram_dm_topic_created_for_send": True}
        text = dict(fields, job_id=t.job["id"])
        if t.run_session_id:
            text["session_id"] = t.run_session_id
        return topic, text, fields

    def fallback(t, content, media_files, target_errors, delivery_errors):
        if not getattr(t, "strict_telegram_topic", None):
            return standalone(t, content, media_files, target_errors, delivery_errors)
        delivery_errors.extend(target_errors or [f"Telegram route {t.strict_telegram_topic} unavailable"])
        return False

    patches = (("_prepare_target_delivery", prepare, prepare_topic),
               ("_live_route_metadata", metadata, topic_metadata),
               ("_deliver_standalone", standalone, fallback))

    stop = threading.Event()

    def check_routes():
        from agent.runtime_scope import bind_profile_scope
        from gateway import run
        from gateway.config import GatewayConfig
        reason = "gateway unavailable"
        for _ in range(60):
            if stop.wait(2):
                return
            runner = run._gateway_runner_ref()
            if runner and runner._running and not runner._draining:
                try:
                    for home, name in routes.items():
                        route = next(r for r in runner.config.profile_routes if r.name == name)
                        origin = {"platform": "telegram", "chat_id": route.chat_id, "thread_id": route.thread_id}
                        job = {"id": "route-check", "origin": origin, "deliver": "origin,telegram"}
                        with bind_profile_scope(home):
                            targets = delivery._resolve_delivery_targets(job)
                            if len(targets) != 1:
                                raise ValueError("home and origin disagree")
                            errors = []
                            t = delivery._prepare_target_delivery(
                                job, targets[0], adapters={}, loop=None, config=GatewayConfig(),
                                notify_delivery=False, mirror_enabled=False, mirror_text="", delivery_errors=errors)
                            if not t or getattr(t, "strict_telegram_topic", None) != name:
                                raise ValueError("route check failed")
                            _, text, media = delivery._live_route_metadata(t)
                            if any(fields.get("thread_id") != route.thread_id for fields in (text, media)):
                                raise ValueError("topic mismatch")
                        log.info("Verified cron route %s via %s", name, route.bot_profile)
                    return
                except Exception as exc:
                    reason = type(exc).__name__ if not isinstance(exc, ValueError) else str(exc)
        log.error("Cron topic validation failed: %s", reason)

    def unload():
        stop.set()
        for key, original, wrapper in patches:
            if getattr(delivery, key) is wrapper:
                setattr(delivery, key, original)

    ctx.on_unload(unload)
    for key, _, wrapper in patches:
        setattr(delivery, key, wrapper)
    if "gateway" in sys.argv:
        threading.Thread(target=check_routes, name="cron-topic-check", daemon=True).start()
    log.info("Cron topic routing enabled for %s", sorted(routes.values()))
