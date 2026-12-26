"""One Telegram board per private session."""
from pathlib import Path

from .widget import Widget


def register(ctx):
    from hermes_constants import get_hermes_home
    home = Path(get_hermes_home()).resolve()
    widget = Widget(ctx.get_config, home)
    ctx.on_unload(widget.stop.set)
    widget.ensure_thread()
