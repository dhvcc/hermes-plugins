"""Hermes Subagent Supervisor: time awareness and delegation accountability on native Hermes pieces."""
import logging
from pathlib import Path

from .supervisor import Supervisor

log = logging.getLogger("hermes_subagent_supervisor")

DEADLINE_SCHEMA = {
    "name": "subagent_deadline",
    "description": ("Re-plan the expected finish time of one of your running background subagents after you "
                    "checked it and decided to let it continue. The supervisor wakes you again when the new "
                    "deadline passes. Tip: when you know the wall-clock time of a task (a CI run, a deploy), "
                    "write `ETA: <N>m` in the delegate_task goal; otherwise the supervisor estimates it."),
    "parameters": {
        "type": "object",
        "properties": {
            "delegation_id": {"type": "string", "description": "deleg_… id from the Active subagents block"},
            "minutes": {"type": "number", "description": "Minutes from now until you expect the result (1-240)"},
            "reason": {"type": "string", "description": "Why it needs this long, in a few words"},
        },
        "required": ["delegation_id", "minutes", "reason"],
    },
}


def register(ctx):
    from agent.secret_scope import get_secret
    from hermes_constants import get_hermes_home
    home = Path(get_hermes_home()).resolve()
    sup = Supervisor(ctx.get_config, get_secret, home, ctx.profile_name)
    sup.inject = lambda text, key: ctx.inject_message(text, session_key=key)
    ctx.register_hook("pre_llm_call", sup.on_turn)
    ctx.register_hook("post_llm_call", sup.on_turn_end)
    ctx.register_tool(name="subagent_deadline", toolset="delegation", schema=DEADLINE_SCHEMA,
                      handler=sup.deadline, description=DEADLINE_SCHEMA["description"], emoji="⏰")
    ctx.on_unload(sup.stop.set)
    sup.ensure_thread()
