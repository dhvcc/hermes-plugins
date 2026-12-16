"""Settings from ``plugins.entries.hermes-smart-router.settings`` in the profile config."""
from __future__ import annotations

from dataclasses import dataclass, fields
import re
from typing import Any, Callable

MODES = ("route", "shadow")
COST_BASES = ("codex_credits", "api")
EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")
HEAVY_EFFORTS = ("inherit", *EFFORTS)
DEFAULT_DECISIONS_URL = "https://api.openai.com/v1/decisions"
_ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")


@dataclass(frozen=True)
class Settings:
    mode: str = "route"
    cost_basis: str = "codex_credits"
    api_key_env: str = "OPENAI_API_KEY"
    decisions_url: str = DEFAULT_DECISIONS_URL
    light_model: str = "gpt-6-luna"
    standard_model: str = "gpt-6.1-terra"
    heavy_model: str = "gpt-6.3-astra"
    light_effort: str = "high"
    standard_effort: str = "high"
    heavy_effort: str = "low"
    skip_platforms: tuple[str, ...] = ("cron",)
    cache_ttl_seconds: float = 300.0

    @classmethod
    def load(cls, get: Callable[[str, Any], Any]) -> "Settings":
        """Raises ValueError on an invalid value; the caller then leaves Hermes native."""
        defaults = cls()
        raw = {f.name: get(f.name, getattr(defaults, f.name)) for f in fields(cls)}
        settings = cls(
            mode=_choice(raw["mode"], MODES, "mode"),
            cost_basis=_choice(raw["cost_basis"], COST_BASES, "cost_basis"),
            api_key_env=_env_name(raw["api_key_env"], "api_key_env"),
            decisions_url=_url(raw["decisions_url"], "decisions_url"),
            light_model=_text(raw["light_model"], "light_model"),
            standard_model=_text(raw["standard_model"], "standard_model"),
            heavy_model=_text(raw["heavy_model"], "heavy_model"),
            light_effort=_choice(raw["light_effort"], EFFORTS, "light_effort"),
            standard_effort=_choice(raw["standard_effort"], EFFORTS, "standard_effort"),
            heavy_effort=_choice(raw["heavy_effort"], HEAVY_EFFORTS, "heavy_effort"),
            skip_platforms=_texts(raw["skip_platforms"], "skip_platforms"),
            cache_ttl_seconds=_number(raw["cache_ttl_seconds"], 0, 86_400, "cache_ttl_seconds"),
        )
        if len({settings.light_model, settings.standard_model, settings.heavy_model}) < 2:
            raise ValueError("at least two distinct models must be configured")
        return settings

    @property
    def models(self) -> tuple[str, str, str]:
        return self.light_model, self.standard_model, self.heavy_model


def _choice(value: Any, allowed: tuple[str, ...], name: str) -> str:
    if value not in allowed:
        raise ValueError(f"{name} must be one of {', '.join(allowed)}")
    return value


def _env_name(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _ENV_NAME.match(value.strip()):
        raise ValueError(f"{name} must be a valid environment variable name")
    return value.strip()


def _url(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip().startswith(("https://", "http://")):
        raise ValueError(f"{name} must be an http(s) URL")
    return value.strip()


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _texts(value: Any, name: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{name} must be a list of strings")
    return tuple(value)


def _number(value: Any, low: float, high: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(f"{name} must be a number in [{low}, {high}]")
    return float(value)
