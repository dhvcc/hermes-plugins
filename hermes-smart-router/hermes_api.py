"""The only Hermes internals the router reads, imported lazily so unit tests run without Hermes."""
from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Any, Optional

DECISIONS_TIMEOUT_S = 2.0
_DATED_SUFFIX = re.compile(r"-\d{4}-\d{2}-\d{2}$")
_TIER_THRESHOLD = 272_000

# Official OpenAI standard API pricing (USD per 1M tokens) used only when Hermes's own
# pricing snapshot doesn't know a newer GPT-6.2/6.3 model yet:
# (input, cache_read, cache_write, output, input_272k+, cache_read_272k+, cache_write_272k+, output_272k+)
_FALLBACK_PRICING: dict[str, tuple[float, float, float, float, float, float, float, float]] = {
    "gpt-6-luna": (0.10, 0.01, 0.125, 0.50, 0.20, 0.02, 0.25, 0.75),
    "gpt-6.1-terra": (1.00, 0.05, 1.25, 5.00, 2.00, 0.10, 2.50, 7.50),
    "gpt-6-sol": (2.00, 0.20, 2.50, 10.00, 4.00, 0.40, 5.00, 15.00),
    "gpt-6.1-sol": (2.00, 0.10, 2.50, 10.00, 4.00, 0.20, 5.00, 15.00),
    "gpt-6.2-sol": (2.00, 0.10, 2.50, 10.00, 4.00, 0.20, 5.00, 15.00),
    "gpt-6-astra": (10.00, 1.00, 12.50, 50.00, 20.00, 2.00, 25.00, 75.00),
    "gpt-6.2-astra": (8.00, 0.40, 10.00, 40.00, 16.00, 0.80, 20.00, 60.00),
    "gpt-6.3-astra": (8.00, 0.40, 10.00, 40.00, 16.00, 0.80, 20.00, 60.00),
}

# Known Codex OAuth context windows for newer GPT-6 models not yet listed in Hermes's static table.
_CODEX_CONTEXT_WINDOWS: dict[str, int] = {
    "gpt-6-luna": 272_000,
    "gpt-6.1-terra": 500_000,
    "gpt-6-sol": 272_000,
    "gpt-6.1-sol": 272_000,
    "gpt-6.2-sol": 500_000,
    "gpt-6-astra": 272_000,
    "gpt-6.2-astra": 272_000,
    "gpt-6.3-astra": 272_000,
}

# Models on Codex OAuth that accept low..max (rejecting `none`).
_NO_DISABLE_GPT6 = ("gpt-6.1-sol", "gpt-6.1-terra", "gpt-6.2-sol", "gpt-6-astra", "gpt-6.2-astra", "gpt-6.3-astra")
_CODEX_GPT6_EFFORTS = ("low", "medium", "high", "xhigh", "max")

# Permanent Codex subscription quota multipliers at Standard speed (Plus, Pro, Business).
# gpt-6.3-astra receives 3x subscription quota, so 1 API USD burns 1/3 as many subscription credits.
_CODEX_QUOTA_MULTIPLIERS: dict[str, float] = {
    "gpt-6.3-astra": 3.0,
}
USD_PER_CODEX_CREDIT = 0.04


def quota_multiplier(model: str, cost_basis: str = "codex_credits") -> float:
    if cost_basis != "codex_credits":
        return 1.0
    return _CODEX_QUOTA_MULTIPLIERS.get(_canonical(model), 1.0)


def _canonical(model: str) -> str:
    bare = (model or "").strip().lower().rsplit("/", 1)[-1]
    bare = bare.removesuffix("-900k").removesuffix("-pro")
    return _DATED_SUFFIX.sub("", bare)


def price(model: str, prompt_tokens: int, cached_tokens: int, output_tokens: int,
          *, cost_basis: str = "codex_credits") -> Optional[float]:
    """Effective USD cost (subscription-quota-weighted when ``cost_basis='codex_credits'``, else raw API USD)."""
    cached = max(0, min(cached_tokens, prompt_tokens))
    uncached = max(0, prompt_tokens - cached)
    canon = _canonical(model)
    mult = quota_multiplier(model, cost_basis)
    try:
        from agent.usage_pricing import CanonicalUsage, estimate_usage_cost

        usage = CanonicalUsage(cache_read_tokens=cached, cache_write_tokens=uncached, output_tokens=output_tokens)
        result = estimate_usage_cost(model, usage, provider="openai")
        if (result.status == "estimated" and result.amount_usd is not None
                and (getattr(result, "source", "") == "official_docs"
                     or prompt_tokens <= _TIER_THRESHOLD
                     or canon not in _FALLBACK_PRICING)):
            return float(result.amount_usd) / mult
    except Exception:
        pass

    rates = _FALLBACK_PRICING.get(canon)
    if not rates:
        return None
    _, r_read, r_write, r_out = rates[4:] if prompt_tokens > _TIER_THRESHOLD else rates[:4]
    return ((cached * r_read + uncached * r_write + output_tokens * r_out) / 1e6) / mult


def catalog() -> frozenset[str]:
    """Account-scoped Codex model ids from Hermes's cache; falls back to live/cached Codex list when empty."""
    from hermes_cli.models import cached_provider_model_ids

    ids = cached_provider_model_ids("openai-codex", non_blocking=True) or ()
    if ids:
        return frozenset(ids)
    try:
        from hermes_cli.codex_models import get_codex_model_ids

        return frozenset(get_codex_model_ids() or ())
    except Exception:
        return frozenset()


def estimate_tokens(messages: list, tools: Optional[list]) -> int:
    from agent.model_metadata import estimate_request_tokens_rough

    return estimate_request_tokens_rough(messages, tools=tools)


def clamp_effort(model: str, effort: str) -> Optional[str]:
    from agent.reasoning_effort import clamp_effort as clamp, codex_supported_efforts

    canon = _canonical(model)
    if canon in _NO_DISABLE_GPT6:
        return clamp(effort, _CODEX_GPT6_EFFORTS)
    return clamp(effort, codex_supported_efforts(model))


def context_window(model: str) -> int:
    if (model or "").strip().lower().endswith("-900k"):
        return 900_000
    canon = _canonical(model)
    if canon in _CODEX_CONTEXT_WINDOWS:
        return _CODEX_CONTEXT_WINDOWS[canon]
    from agent.model_metadata import get_model_context_length

    return get_model_context_length(model, provider="openai-codex")


def decisions_classifier(key_env: str, decisions_url: Optional[str] = None):
    """Decisions API tier using the key in `key_env`; None (Hermes stays native) while that key is unset."""
    def classify_turn(history: Any, user_message: Any, session_id: str) -> Optional[tuple[str, float]]:
        from .decisions import API_URL, classify

        api_key = secret(key_env)
        if not api_key:
            return None
        return classify(
            history, user_message, api_key=api_key, session_id=session_id,
            timeout=DECISIONS_TIMEOUT_S, api_url=decisions_url or API_URL,
        )
    return classify_turn


def key_works(api_key: str, decisions_url: Optional[str] = None) -> bool:
    """One tiny Decisions call: False when OpenAI rejects the key; other failures raise."""
    from urllib.error import HTTPError
    from .decisions import API_URL, classify

    try:
        classify([], "hello", api_key=api_key, session_id="setup", timeout=10, api_url=decisions_url or API_URL)
    except HTTPError as exc:
        if exc.code in (401, 403):
            return False
        raise
    return True


def secret(name: str) -> Optional[str]:
    try:
        from agent.secret_scope import get_secret

        value = get_secret(name)
        if value:
            return value
    except Exception:
        pass
    value = os.environ.get(name)
    if value:
        return value
    try:
        from hermes_constants import get_hermes_home

        for line in (Path(get_hermes_home()) / ".env").read_text().splitlines():
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'") or None
    except Exception:
        pass
    return None


def save_env(name: str, value: str) -> None:
    from hermes_cli.config import save_env_value

    save_env_value(name, value)
