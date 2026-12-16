from __future__ import annotations

from decimal import Decimal, ROUND_DOWN


def convert(amount: Decimal | str, from_ccy: str, to_ccy: str, rates: dict[tuple[str, str], Decimal]) -> Decimal:
    amt = Decimal(str(amount))
    if from_ccy == to_ccy:
        return amt.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    rate = Decimal(str(rates[(from_ccy, to_ccy)]))
    return (amt * rate).quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def allocate_split(total: Decimal | str, weights: list[int]) -> list[Decimal]:
    if not weights or any(w <= 0 for w in weights):
        raise ValueError("weights must be positive integers")
    total_f = float(total)
    weight_sum = sum(weights)
    return [Decimal(f"{(total_f * w / weight_sum):.2f}") for w in weights]
