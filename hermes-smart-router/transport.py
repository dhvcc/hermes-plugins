"""Swap the model before Hermes's native Responses transport converts history.

Hermes then filters replayed reasoning, stamps provenance and normalizes the response for
the model actually sent. Selecting the model after ``build_kwargs`` (request middleware)
would leave the reasoning stamped with the wrong model.
"""
from __future__ import annotations

import logging
import os

log = logging.getLogger("hermes_smart_router")
API_MODE = "codex_responses"


def install_transport(ctx, router) -> type:
    if os.environ.get("HERMES_PLUGIN_HOST_PROCESS") == "1":
        raise RuntimeError("needs plugins.isolation: in_process; a plugin host cannot reach Hermes's transport")
    from agent.transports import get_transport, register_transport
    from agent.transports.codex import ResponsesApiTransport
    from hermes_constants import get_hermes_home

    native = type(get_transport(API_MODE))
    if native is not ResponsesApiTransport:
        raise RuntimeError(f"{API_MODE} transport is already replaced by {native.__module__}")
    home = get_hermes_home().resolve()
    active = True

    class RoutingTransport(native):
        def build_kwargs(self, model, messages, tools=None, **params):
            plan = None
            if active and get_hermes_home().resolve() == home:
                try:
                    plan = router.plan(model, messages, tools, params)
                except Exception:
                    log.debug("smart-router: planning failed; native request", exc_info=True)
            if plan is None:
                return super().build_kwargs(model, messages, tools, **params)
            routed_model, reasoning = plan
            routed_params = dict(params, reasoning_config=reasoning)
            if routed_model != model:
                routed_params.pop("context_management", None)
            try:
                return super().build_kwargs(routed_model, messages, tools, **routed_params)
            except Exception:
                log.debug("smart-router: routed build failed; native request", exc_info=True)
                router.abandon_turn(params.get("session_id"))
                return super().build_kwargs(model, messages, tools, **params)

    def uninstall() -> None:
        nonlocal active
        active = False
        if type(get_transport(API_MODE)) is RoutingTransport:
            register_transport(API_MODE, native)

    ctx.on_unload(uninstall)
    register_transport(API_MODE, RoutingTransport)
    return RoutingTransport
