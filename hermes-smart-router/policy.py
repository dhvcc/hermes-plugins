"""Price- and cache-aware model selection across the light/standard/heavy ladder.

Costs are API-equivalent USD from Hermes's official price snapshot (with built-in GPT-6.2/6.3
fallbacks), used as a proxy for subscription quota. The horizon is this turn plus the next one:

    cost(X) = turn(X now) + sum_{t in tiers} p_t * turn(model(t) next | X)

A model's prompt cache counts as warm while its last call is younger than the TTL. Leaving a
higher-tier model lets its cache age; coming back after the TTL pays the whole prefix again.
Output tokens are tracked per model so a token-efficient model (e.g. Astra at low reasoning)
is priced on its actual verbosity rather than a flat assumption.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

from .decisions import HEAVY, LIGHT, STANDARD, TIERS

# price(model, prompt_tokens, cached_tokens, output_tokens) -> USD or None when unknown
Price = Callable[[str, int, int, int], Optional[float]]

ALPHA = 0.4
DEFAULT_OUTPUT_TOKENS = 1500.0


def ewma(current: float, sample: float) -> float:
    return (1 - ALPHA) * current + ALPHA * sample


@dataclass(frozen=True)
class CacheMark:
    prefix_tokens: int
    at: float


@dataclass
class Stats:
    p_light: float = 0.35
    p_standard: float = 0.45
    p_heavy: float = 0.20
    gap_s: float = 60.0
    turn_s: float = 20.0
    calls_per_turn: float = 1.0
    output_tokens: dict[str, float] = field(default_factory=dict)

    def observe_tier(self, tier: str | bool) -> None:
        if isinstance(tier, bool):
            tier = HEAVY if tier else LIGHT
        self.p_light = ewma(self.p_light, 1.0 if tier == LIGHT else 0.0)
        self.p_standard = ewma(self.p_standard, 1.0 if tier == STANDARD else 0.0)
        self.p_heavy = ewma(self.p_heavy, 1.0 if tier == HEAVY else 0.0)

    def tier_probs(self) -> dict[str, float]:
        total = self.p_light + self.p_standard + self.p_heavy
        if total <= 0:
            return {LIGHT: 1 / 3, STANDARD: 1 / 3, HEAVY: 1 / 3}
        return {
            LIGHT: self.p_light / total,
            STANDARD: self.p_standard / total,
            HEAVY: self.p_heavy / total,
        }

    def close_turn(self, *, turn_s: float, gap_s: float, calls: int) -> None:
        self.turn_s = ewma(self.turn_s, max(0.0, turn_s))
        self.gap_s = ewma(self.gap_s, max(0.0, gap_s))
        if calls:
            self.calls_per_turn = ewma(self.calls_per_turn, float(calls))

    def observe_output(self, model: str, tokens: int) -> None:
        self.output_tokens[model] = ewma(self.output_tokens.get(model, DEFAULT_OUTPUT_TOKENS), float(tokens))

    def expected_output(self, model: str) -> int:
        return round(self.output_tokens.get(model, DEFAULT_OUTPUT_TOKENS))


@dataclass(frozen=True)
class Choice:
    model: str
    reason: str
    costs: dict[str, float] = field(default_factory=dict)


def choose(tier_models: dict[str, str], candidates: Sequence[str], *, prompt_tokens: int, now: float,
           cache: dict[str, CacheMark], stats: Stats, ttl: float, price: Price) -> Choice:
    """Cheapest expected model among `candidates` capable of the current turn.

    `candidates` must be ordered from smallest/cheapest tier to strongest; ties prefer the first.
    `tier_models` maps each tier (`light`, `standard`, `heavy`) to the model it will run next turn.
    """
    ordered = list(dict.fromkeys(candidates))
    default = ordered[0]
    if len(ordered) == 1:
        return Choice(default, "only eligible model")

    p = max(0, prompt_tokens)
    continuous = stats.turn_s + stats.gap_s < ttl
    next_at = now + stats.turn_s + stats.gap_s
    probs = stats.tier_probs()

    def warm(model: str, at: float) -> int:
        mark = cache.get(model)
        return min(mark.prefix_tokens, p) if mark and at - mark.at < ttl else 0

    def turn(model: str, cached: int) -> Optional[float]:
        output = stats.expected_output(model)
        first, rest = price(model, p, cached, output), price(model, p, p, output)
        if first is None or rest is None:
            return None
        return first + max(0.0, stats.calls_per_turn - 1) * rest

    def expected(option: str) -> Optional[float]:
        now_cost = turn(option, warm(option, now))
        if now_cost is None:
            return None
        future = 0.0
        for tier in TIERS:
            weight = probs.get(tier, 0.0)
            if weight <= 0:
                continue
            nxt = tier_models[tier]
            cached = p if option == nxt and continuous else warm(nxt, next_at)
            nxt_cost = turn(nxt, cached)
            if nxt_cost is None:
                return None
            future += weight * nxt_cost
        return now_cost + future

    costs: dict[str, float] = {}
    for option in ordered:
        val = expected(option)
        if val is None:
            return Choice(default, "pricing unavailable")
        costs[option] = val

    best = min(ordered, key=lambda m: (costs[m], ordered.index(m)))
    if best == default:
        runner_up = min((costs[m] for m in ordered if m != best), default=costs[best])
        return Choice(best, f"cheaper by ${runner_up - costs[best]:.4f}", costs)
    savings = costs[default] - costs[best]
    if warm(best, now) > 0:
        return Choice(best, f"keeps {best} cache warm, saves ${savings:.4f}", costs)
    return Choice(best, f"cheaper by ${savings:.4f}", costs)
