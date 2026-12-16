"""Generate the agentic eval scenarios and their expected results.

    python3 eval/agentic/build.py

Every scenario gets ``<name>/workspace`` (copied for the agent) and ``<name>/expected.json`` (grader only).
Data is synthetic and seeded, so it cannot appear in any training set, and the expected results are computed
here by reference code from the same data the agent sees.
"""
from __future__ import annotations

import csv
import json
import random
import shutil
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
CENT = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def fresh(name: str) -> Path:
    folder = ROOT / name
    shutil.rmtree(folder, ignore_errors=True)
    (folder / "workspace").mkdir(parents=True)
    return folder / "workspace"


def write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def save_expected(name: str, expected: dict) -> None:
    (ROOT / name / "expected.json").write_text(json.dumps(expected, indent=2, ensure_ascii=False, default=str))


# 1. Expense audit -------------------------------------------------------------------------------

EXPENSE_POLICY = """# Expense policy

Apply these rules to every receipt, in order of receipt id.

1. Convert to EUR with the rate for the receipt's month in `fx.csv` (EUR per unit). Round each approved
   amount to cents at the end.
2. Duplicates: a receipt with the same employee, date, vendor and amount as an earlier receipt (lower id) is a
   duplicate and gets 0.
3. Alcohol is never reimbursed.
4. Meals: at most 45.00 EUR per employee per calendar day in total. Fill the daily allowance in receipt id
   order; the receipt that crosses the limit is reimbursed partially, later ones that day get 0.
5. Taxis on Saturday or Sunday are reimbursed only if the receipt note mentions the airport.
6. Hotels: at most 160.00 EUR per night; the receipt states the number of nights.
7. Software is reimbursed only if the receipt carries an approval reference (`APR-...`).
8. Everything else is reimbursed in full.

Status per receipt: `approved` (full amount), `partial` (some), `rejected` (0, rules 3, 5, 6 or 7, or a meal
over the daily limit), `duplicate` (rule 2).
"""


def build_expenses() -> None:
    rng = random.Random(101)
    ws = fresh("expense_audit")
    people = ["Mara Lind", "Jonas Weber", "Priya Nair", "Tom Okafor"]
    vendors = {"meal": ["Cafe Nord", "Trattoria Sole", "Ramen Ichi", "Deli 24"], "taxi": ["CityCab", "FreeNow"],
               "hotel": ["Hotel Arcadia", "Park Inn"], "software": ["Figma", "JetBrains", "Notion"],
               "alcohol": ["Bar Lumen"], "train": ["DB Fernverkehr"], "office": ["Staples"]}
    fx = {("2026-09", "EUR"): 1, ("2026-10", "EUR"): 1, ("2026-09", "USD"): 0.92, ("2026-10", "USD"): 0.94,
          ("2026-09", "GBP"): 1.17, ("2026-10", "GBP"): 1.15}
    write_csv(ws / "fx.csv", ["month", "currency", "eur_per_unit"], [[m, c, r] for (m, c), r in sorted(fx.items())])
    (ws / "policy.md").write_text(EXPENSE_POLICY)
    receipts = []
    for i in range(1, 37):
        category = rng.choices(list(vendors), [10, 5, 3, 3, 2, 2, 2])[0]
        day = date(2026, 9, 1) + timedelta(days=rng.randint(0, 45))
        receipt = {"id": f"R{i:03d}", "employee": rng.choice(people), "date": day, "category": category,
                   "vendor": rng.choice(vendors[category]), "currency": rng.choice(["EUR", "EUR", "USD", "GBP"]),
                   "note": "", "nights": None, "approval": None}
        base = {"meal": (12, 38), "taxi": (14, 60), "hotel": (120, 230), "software": (15, 90), "alcohol": (20, 60),
                "train": (40, 140), "office": (8, 50)}[category]
        receipt["amount"] = money(rng.uniform(*base))
        if category == "hotel":
            receipt["nights"] = rng.randint(1, 3)
            receipt["amount"] = money(receipt["amount"] * receipt["nights"])
        if category == "taxi":
            receipt["note"] = rng.choice(["to client office", "to airport", "from the airport", "late meeting"])
        if category == "software" and rng.random() < 0.5:
            receipt["approval"] = f"APR-{rng.randint(1000, 9999)}"
        receipts.append(receipt)
    for source, target in ((3, 17), (8, 29), (21, 34)):
        copy = dict(receipts[source], id=f"R{target + 1:03d}")
        receipts[target] = copy
    same_day = receipts[5]
    for j in (6, 7):
        receipts[j].update(employee=same_day["employee"], date=same_day["date"], category="meal",
                           vendor=rng.choice(vendors["meal"]), currency="EUR", note="", nights=None, approval=None,
                           amount=money(rng.uniform(18, 30)))
    receipts[5].update(category="meal", vendor="Cafe Nord", currency="EUR", amount=money(22.4), note="", nights=None)

    layouts = [
        lambda r, amt: f"{r['vendor']}\n{r['date']:%d.%m.%Y}\nGesamt: {amt.replace('.', ',')} {r['currency']}\n",
        lambda r, amt: f"RECEIPT - {r['vendor'].upper()}\nDate: {r['date']:%Y-%m-%d}\nAmount due: {r['currency']} {amt}\n",
        lambda r, amt: json.dumps({"merchant": r["vendor"], "day": r["date"].isoformat(), "total": float(amt),
                                   "ccy": r["currency"]}, indent=1) + "\n",
    ]
    for r in receipts:
        amount = f"{r['amount']:.2f}"
        body = rng.choice(layouts)(r, amount)
        header = f"Employee: {r['employee']}\nCategory: {r['category']}\n"
        extra = "".join(f"{k}: {v}\n" for k, v in (("Nights", r["nights"]), ("Note", r["note"] or None),
                                                     ("Approval", r["approval"])) if v)
        (ws / "receipts").mkdir(exist_ok=True)
        (ws / "receipts" / f"{r['id']}.txt").write_text(header + extra + "---\n" + body)

    seen, meals, result = set(), defaultdict(Decimal), {}
    for r in sorted(receipts, key=lambda x: x["id"]):
        eur = Decimal(str(fx[(r["date"].strftime("%Y-%m"), r["currency"])])) * r["amount"]
        key = (r["employee"], r["date"], r["vendor"], r["amount"])
        approved, status = eur, None
        if key in seen:
            approved, status = Decimal(0), "duplicate"
        seen.add(key)
        if status is None:
            if r["category"] == "alcohol":
                approved = Decimal(0)
            elif r["category"] == "meal":
                left = Decimal("45.00") - meals[(r["employee"], r["date"])]
                approved = max(Decimal(0), min(eur, left))
                meals[(r["employee"], r["date"])] += approved
            elif r["category"] == "taxi" and r["date"].weekday() >= 5 and "airport" not in r["note"]:
                approved = Decimal(0)
            elif r["category"] == "hotel":
                approved = min(eur, Decimal(160) * r["nights"])
            elif r["category"] == "software" and not r["approval"]:
                approved = Decimal(0)
            approved = money(approved)
            status = "approved" if approved == money(eur) else "partial" if approved > 0 else "rejected"
        result[r["id"]] = {"approved_eur": str(money(approved)), "status": status, "employee": r["employee"],
                           "lost": str(money(eur) - money(approved)) if status != "duplicate" else "0.00"}
    lost = defaultdict(Decimal)
    for row in result.values():
        lost[row["employee"]] += Decimal(row["lost"])
    worst = max(lost, key=lost.get)
    save_expected("expense_audit", {
        "rows": {k: {"approved_eur": v["approved_eur"], "status": v["status"]} for k, v in result.items()},
        "total": str(sum(Decimal(v["approved_eur"]) for v in result.values())),
        "worst_employee": worst, "worst_lost": str(lost[worst]),
    })


# 2. Bank reconciliation ---------------------------------------------------------------------------

RECON_RULES = """# Reconciliation rules

- Match bank transactions to invoices by the invoice number in the reference. References are typed by hand:
  expect lower case, missing dashes, `O` instead of `0`, and several invoice numbers in one payment.
- A payment that names several invoices pays them in the order listed, each in full until the money runs out.
- A payment without a usable reference belongs to an invoice of the same client with exactly that open amount.
- Banks may deduct a transfer fee: if the open amount of an invoice is 2.00 EUR or less after a payment, the
  invoice counts as paid.
- Ignore transactions that are not client payments (rent, salaries, card fees, refunds we sent).

Status: `paid`, `partial` (something received, more than 2.00 EUR still open) or `unpaid`.
"""


def build_reconciliation() -> None:
    rng = random.Random(202)
    ws = fresh("reconciliation")
    clients = ["Acme GmbH", "Globex Ltd", "Initech AG", "Umbrella BV", "Hooli Inc", "Vandelay SA", "Stark KG"]
    invoices = []
    for n in range(1, 26):
        invoices.append({"id": f"INV-{1040 + n}", "client": rng.choice(clients),
                         "amount": money(rng.choice([450, 780, 1200, 1890, 2400, 3150, 5600]) + rng.randint(0, 99)),
                         "issued": date(2026, 8, 1) + timedelta(days=rng.randint(0, 60))})
    write_csv(ws / "invoices.csv", ["invoice_id", "client", "amount_eur", "issued"],
              [[i["id"], i["client"], f"{i['amount']:.2f}", i["issued"]] for i in invoices])
    (ws / "rules.md").write_text(RECON_RULES)
    tx, received = [], defaultdict(Decimal)

    def mangle(inv_id: str) -> str:
        num = inv_id.split("-")[1]
        return rng.choice([inv_id, inv_id.lower(), f"INV{num}", f"inv {num}", inv_id.replace("0", "O"), f"Rechnung {num}"])

    plan = list(invoices)
    rng.shuffle(plan)
    for k, inv in enumerate(plan):
        day = inv["issued"] + timedelta(days=rng.randint(10, 40))
        kind = k % 7
        if kind in (0, 1):
            tx.append([day, f"{inv['amount']:.2f}", inv["client"], f"Payment {mangle(inv['id'])}"])
            received[inv["id"]] += inv["amount"]
        elif kind == 2:
            net = inv["amount"] - Decimal("1.50")
            tx.append([day, f"{net:.2f}", inv["client"], mangle(inv["id"])])
            received[inv["id"]] += net
        elif kind == 3:
            part = money(inv["amount"] * Decimal("0.4"))
            tx.append([day, f"{part:.2f}", inv["client"], f"Teilzahlung {mangle(inv['id'])}"])
            received[inv["id"]] += part
        elif kind == 4:
            tx.append([day, f"{inv['amount']:.2f}", inv["client"], "Thanks for the great work"])
            received[inv["id"]] += inv["amount"]
        elif kind == 5:
            pass
        else:
            others = [o for o in plan[:k] if o["client"] == inv["client"] and not received[o["id"]]]
            if others:
                other = others[0]
                total = inv["amount"] + other["amount"] - Decimal("1.00")
                tx.append([day, f"{total:.2f}", inv["client"], f"{mangle(inv['id'])} + {mangle(other['id'])}"])
                received[inv["id"]] += inv["amount"]
                received[other["id"]] += other["amount"] - Decimal("1.00")
            else:
                short = inv["amount"] - Decimal("35.00")
                tx.append([day, f"{short:.2f}", inv["client"], mangle(inv["id"])])
                received[inv["id"]] += short
    noise = [[date(2026, 10, 1), "-2400.00", "Landlord Immobilien", "Rent October"],
             [date(2026, 10, 28), "-8120.55", "Payroll", "Salaries October"],
             [date(2026, 10, 3), "-4.90", "Bank", "Card fees"],
             [date(2026, 9, 19), "-300.00", "Acme GmbH", "Refund credit note CN-7"]]
    rows = sorted(tx + noise, key=lambda r: r[0])
    write_csv(ws / "bank.csv", ["date", "amount_eur", "counterparty", "reference"], rows)
    expected = {}
    for inv in invoices:
        got = money(received[inv["id"]])
        status = "paid" if inv["amount"] - got <= Decimal("2.00") else "partial" if got > 0 else "unpaid"
        expected[inv["id"]] = {"status": status, "received_eur": str(got)}
    outstanding = defaultdict(Decimal)
    for inv in invoices:
        if expected[inv["id"]]["status"] != "paid":
            outstanding[inv["client"]] += inv["amount"] - Decimal(expected[inv["id"]]["received_eur"])
    top = sorted(outstanding.items(), key=lambda kv: -kv[1])[:3]
    save_expected("reconciliation", {"rows": expected, "top_debtors": [[c, str(a)] for c, a in top]})


# 3. Incident investigation ------------------------------------------------------------------------

def build_incident() -> None:
    rng = random.Random(303)
    ws = fresh("incident")
    start = datetime(2026, 11, 5, 6, 0, tzinfo=timezone.utc)
    deploy_at = start + timedelta(hours=13, minutes=rng.randint(0, 50))
    endpoints = ["/search", "/checkout", "/cart", "/login", "/products"]
    lines, first_error, after_total, after_fail, n = [], None, 0, 0, 0
    t = start
    while t < start + timedelta(hours=26):
        t += timedelta(seconds=rng.randint(10, 40))
        n += 1
        endpoint = rng.choices(endpoints, [5, 2, 3, 2, 6])[0]
        version = "2.4.1" if t >= deploy_at else "2.4.0"
        status, level, msg, latency = 200, "INFO", "ok", rng.randint(20, 250)
        if endpoint == "/search" and rng.random() < 0.04:
            status, level, msg = 500, "ERROR", "ElasticTimeout: search cluster busy"
        if endpoint == "/checkout" and version == "2.4.1":
            after_total += 1
            if rng.random() < 0.31:
                status, level, msg, latency = 502, "ERROR", "TimeoutError: payment-gateway did not respond", 30000
                after_fail += 1
                if first_error is None:
                    first_error = f"req-{n:06d}"
        lines.append(json.dumps({"ts": t.isoformat().replace("+00:00", "Z"), "level": level, "service": "shop-api",
                                 "endpoint": endpoint, "status": status, "latency_ms": latency, "version": version,
                                 "request_id": f"req-{n:06d}", "msg": msg}))
    lines.insert(next(i for i, line in enumerate(lines) if '"2.4.1"' in line),
                 json.dumps({"ts": deploy_at.isoformat().replace("+00:00", "Z"), "level": "INFO", "service": "deployer",
                             "msg": "rolled out shop-api 2.4.1"}))
    (ws / "logs").mkdir()
    half = len(lines) // 2
    (ws / "logs" / "app-1.jsonl").write_text("\n".join(lines[:half]) + "\n")
    (ws / "logs" / "app-2.jsonl").write_text("\n".join(lines[half:]) + "\n")
    save_expected("incident", {"bad_version": "2.4.1", "affected_endpoint": "/checkout",
                               "first_error_request_id": first_error,
                               "error_rate_after_pct": round(100 * after_fail / after_total, 1),
                               "root_cause_contains": "payment-gateway"})


# 4. Bug fixing with hidden tests ------------------------------------------------------------------

SHOP_FILES = {
    "shop/__init__.py": "",
    "shop/pagination.py": '''def page(items, number, size):
    """Items on 1-based page `number` of size `size`; an empty list past the last page."""
    start = number * size
    return items[start:start + size]


def page_count(total, size):
    """Number of pages needed for `total` items; 0 items need 0 pages."""
    return total // size
''',
    "shop/pricing.py": '''from decimal import Decimal


def line_total(unit_price, quantity, vat_percent):
    """Gross line total: net * (1 + VAT), rounded half-up to cents."""
    return round(unit_price * quantity * (1 + Decimal(vat_percent) / 100), 2)


def order_total(lines):
    """Sum of already-rounded line totals for (unit_price, quantity, vat_percent) lines."""
    return sum(line_total(*line) for line in lines)
''',
    "shop/reporting.py": '''from collections import Counter
from datetime import datetime


def orders_per_day(timestamps, tz):
    """Count ISO-8601 timestamps (any offset, or Z) per calendar day in time zone `tz` (a ZoneInfo)."""
    counts = Counter()
    for ts in timestamps:
        moment = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        counts[moment.date().isoformat()] += 1
    return dict(counts)
''',
    "shop/cart.py": '''class Cart:
    def __init__(self, items=[]):
        self.items = items

    def add(self, sku, quantity=1):
        """Add `quantity` of `sku`; adding an existing sku increases its quantity."""
        self.items.append((sku, quantity))

    def quantity(self, sku):
        return sum(q for s, q in self.items if s == sku)

    def distinct(self):
        """Number of distinct skus in the cart."""
        return len(self.items)
''',
    "tests/__init__.py": "",
    "tests/test_visible.py": '''import unittest
from decimal import Decimal

from shop.cart import Cart
from shop.pagination import page
from shop.pricing import line_total


class Visible(unittest.TestCase):
    def test_first_page(self):
        self.assertEqual(page(list(range(10)), 1, 4), [0, 1, 2, 3])

    def test_line_total(self):
        self.assertEqual(line_total(Decimal("10.00"), 3, 19), Decimal("35.70"))

    def test_cart_quantity(self):
        cart = Cart()
        cart.add("a", 2)
        cart.add("a")
        self.assertEqual(cart.quantity("a"), 3)


if __name__ == "__main__":
    unittest.main()
''',
}

HIDDEN_TESTS = '''import unittest
from decimal import Decimal
from zoneinfo import ZoneInfo

from shop.cart import Cart
from shop.pagination import page, page_count
from shop.pricing import line_total, order_total
from shop.reporting import orders_per_day


class Hidden(unittest.TestCase):
    def test_pages(self):
        items = list(range(10))
        self.assertEqual(page(items, 1, 4), [0, 1, 2, 3])
        self.assertEqual(page(items, 3, 4), [8, 9])
        self.assertEqual(page(items, 4, 4), [])

    def test_page_count(self):
        self.assertEqual(page_count(0, 4), 0)
        self.assertEqual(page_count(8, 4), 2)
        self.assertEqual(page_count(9, 4), 3)

    def test_half_up(self):
        self.assertEqual(line_total(Decimal("0.125"), 1, 0), Decimal("0.13"))
        self.assertEqual(line_total(Decimal("2.50"), 1, 7), Decimal("2.68"))

    def test_order_total_sums_rounded_lines(self):
        lines = [(Decimal("0.333"), 1, 0), (Decimal("0.333"), 1, 0), (Decimal("0.333"), 1, 0)]
        self.assertEqual(order_total(lines), Decimal("0.99"))

    def test_days_in_zone(self):
        berlin = ZoneInfo("Europe/Berlin")
        stamps = ["2026-10-24T22:30:00Z", "2026-10-25T00:30:00+02:00", "2026-10-25T23:30:00Z"]
        self.assertEqual(orders_per_day(stamps, berlin), {"2026-10-25": 2, "2026-10-26": 1})

    def test_carts_are_independent(self):
        first, second = Cart(), Cart()
        first.add("a")
        self.assertEqual(second.quantity("a"), 0)

    def test_distinct(self):
        cart = Cart()
        cart.add("a")
        cart.add("a")
        cart.add("b")
        self.assertEqual(cart.distinct(), 2)


if __name__ == "__main__":
    unittest.main()
'''


def build_bugfix() -> None:
    ws = fresh("bugfix")
    for name, text in SHOP_FILES.items():
        (ws / name).parent.mkdir(parents=True, exist_ok=True)
        (ws / name).write_text(text)
    hidden = ROOT / "bugfix" / "hidden"
    hidden.mkdir()
    (hidden / "test_hidden.py").write_text(HIDDEN_TESTS)
    save_expected("bugfix", {"hidden_tests": 7})


# 5. Meeting scheduling ------------------------------------------------------------------------------

def build_scheduling() -> None:
    rng = random.Random(505)
    ws = fresh("scheduling")
    people = {"Anna": ("Europe/Berlin", 9, 17), "Ben": ("America/New_York", 9, 17),
              "Chitra": ("Asia/Kolkata", 12, 21), "Dan": ("Europe/London", 8, 16)}
    (ws / "people.json").write_text(json.dumps(
        {name: {"time_zone": tz, "working_hours_local": f"{start:02d}:00-{end:02d}:00", "working_days": "Mon-Fri"}
         for name, (tz, start, end) in people.items()}, indent=2))
    busy = {}
    (ws / "calendars").mkdir()
    for name, (tz, start, end) in people.items():
        zone = ZoneInfo(tz)
        events = []
        for day in range(16, 21):
            for _ in range(rng.randint(2, 4)):
                hour = rng.randint(start, end - 1)
                begin = datetime(2026, 11, day, hour, rng.choice([0, 15, 30, 45]), tzinfo=zone)
                events.append((begin, begin + timedelta(minutes=rng.choice([30, 45, 60, 90]))))
        busy[name] = events
        ics = ["BEGIN:VCALENDAR", "VERSION:2.0"]
        for i, (b, e) in enumerate(events):
            ics += ["BEGIN:VEVENT", f"UID:{name}-{i}", f"DTSTART;TZID={tz}:{b:%Y%m%dT%H%M%S}",
                    f"DTEND;TZID={tz}:{e:%Y%m%dT%H%M%S}", "SUMMARY:Busy", "END:VEVENT"]
        (ws / "calendars" / f"{name.lower()}.ics").write_text("\r\n".join(ics + ["END:VCALENDAR"]) + "\r\n")

    def free(slot_start, minutes):
        slot_end = slot_start + timedelta(minutes=minutes)
        for name, (tz, start, end) in people.items():
            local_start, local_end = slot_start.astimezone(ZoneInfo(tz)), slot_end.astimezone(ZoneInfo(tz))
            if local_start.weekday() >= 5 or local_start.date() != local_end.date():
                return False
            if local_start.hour < start or (local_end.hour, local_end.minute) > (end, 0):
                return False
            if any(b < slot_end and slot_start < e for b, e in busy[name]):
                return False
        return True

    starts, t = [], datetime(2026, 11, 16, 0, 0, tzinfo=timezone.utc)
    while t < datetime(2026, 11, 21, tzinfo=timezone.utc):
        if free(t, 45):
            starts.append(t)
        t += timedelta(minutes=15)
    first_end = starts[0] + timedelta(minutes=45)
    # "Starts after the first one ends" reads both ways; accept a start at or strictly after that moment.
    follow_ups = {next(s for s in starts if s >= first_end), next(s for s in starts if s > first_end)}
    save_expected("scheduling", {"first": starts[0].strftime("%Y-%m-%dT%H:%MZ"),
                                 "follow_up": sorted(s.strftime("%Y-%m-%dT%H:%MZ") for s in follow_ups)})


# 6. Subscription KPI report -----------------------------------------------------------------------

METRICS = """# Metric definitions

- Price list: `plans.json`. Annual plans are billed yearly at the yearly price; their MRR is yearly price / 12.
- A subscription counts on a month-end date if it started on or before that date and has not ended by then
  (an `ended` date on or before the month end means it no longer counts).
- MRR at month end: sum of the MRR of every counting subscription, after its discount (`discount_pct`).
- Churned customers in a month: customers with at least one subscription ending in that month and no
  subscription counting at that month end.
- Report MRR rounded to cents.
"""


def build_kpi() -> None:
    rng = random.Random(606)
    ws = fresh("kpi_report")
    plans = {"starter_m": {"price": 29, "period": "month"}, "team_m": {"price": 99, "period": "month"},
             "team_y": {"price": 990, "period": "year"}, "business_m": {"price": 249, "period": "month"},
             "business_y": {"price": 2490, "period": "year"}}
    (ws / "plans.json").write_text(json.dumps(plans, indent=2))
    (ws / "metrics.md").write_text(METRICS)
    subs = []
    for i in range(1, 61):
        started = date(2026, 3, 1) + timedelta(days=rng.randint(0, 200))
        ended = started + timedelta(days=rng.randint(20, 240)) if rng.random() < 0.35 else None
        subs.append({"subscription_id": f"S{i:03d}", "customer": f"C{rng.randint(1, 42):03d}",
                     "plan": rng.choice(list(plans)), "started": started, "ended": ended,
                     "discount_pct": rng.choice([0, 0, 0, 10, 20])})
    write_csv(ws / "subscriptions.csv", ["subscription_id", "customer", "plan", "started", "ended", "discount_pct"],
              [[s["subscription_id"], s["customer"], s["plan"], s["started"], s["ended"] or "", s["discount_pct"]]
               for s in subs])

    def mrr(sub):
        plan = plans[sub["plan"]]
        base = Decimal(plan["price"]) / (12 if plan["period"] == "year" else 1)
        return base * (100 - sub["discount_pct"]) / 100

    def counts(sub, day):
        return sub["started"] <= day and not (sub["ended"] and sub["ended"] <= day)

    months = {"2026-07": date(2026, 7, 31), "2026-08": date(2026, 8, 31), "2026-09": date(2026, 9, 30),
              "2026-10": date(2026, 10, 31)}
    expected = {}
    for month, end in months.items():
        total = money(sum((mrr(s) for s in subs if counts(s, end)), Decimal(0)))
        ending = {s["customer"] for s in subs if s["ended"] and s["ended"].strftime("%Y-%m") == month}
        active = {s["customer"] for s in subs if counts(s, end)}
        expected[month] = {"mrr": str(total), "churned": len(ending - active)}
    save_expected("kpi_report", {"months": expected})


# 7. Handbook questions ----------------------------------------------------------------------------

HANDBOOK = {
    "leave.md": "# Leave\n\nFull-time employees get 28 vacation days per year. Part-time employees get the same days "
                "pro rata to their contracted hours, rounded up to whole days. Unused days expire on 31 March of the "
                "following year. Parental leave is governed by local law.\n",
    "remote.md": "# Remote work\n\nUp to 3 remote days per week. Working from abroad is allowed for at most 20 working "
                 "days per calendar year and needs approval from People Ops at least 10 working days in advance.\n",
    "equipment.md": "# Equipment\n\nLaptops are replaced every 36 months. The home office budget is 600 EUR when you join, "
                    "plus 150 EUR on each work anniversary.\n",
    "learning.md": "# Learning\n\nEach employee has a learning budget of 1,200 EUR per calendar year. Conferences abroad "
                   "count at 50% of their cost against the budget. Unused budget does not roll over.\n",
    "oncall.md": "# On-call\n\nOn-call weeks pay a flat 350 EUR. A weekend incident handled for more than 2 hours adds "
                 "one compensatory day off. On-call is capped at 8 weeks per person per year.\n",
    "old-remote-2024.md": "# Remote work (2024, superseded)\n\nUp to 2 remote days per week. Working from abroad: 10 days.\n",
}

QUESTIONS = [
    ("q1", "How many vacation days per year does someone working 24 of 40 hours get?", "17"),
    ("q2", "Today a colleague asks to work from abroad starting in 7 working days. Allowed? Answer yes or no.", "no"),
    ("q3", "Two conferences abroad cost 900 EUR and 700 EUR. How much learning budget is left this year?", "400"),
    ("q4", "How many working days per calendar year may someone work from abroad?", "20"),
    ("q5", "An engineer joined 2 years and 1 month ago. Total home office budget received so far, in EUR?", "900"),
    ("q6", "Someone was on call for 3 weeks and handled two weekend incidents of 3 and 1.5 hours. "
           "Extra pay in EUR and compensatory days? Answer as '<EUR>, <days>'.", "1050, 1"),
]


def build_handbook() -> None:
    ws = fresh("handbook")
    (ws / "handbook").mkdir()
    for name, text in HANDBOOK.items():
        (ws / "handbook" / name).write_text(text)
    (ws / "questions.json").write_text(json.dumps([{"id": q, "question": text} for q, text, _ in QUESTIONS], indent=2))
    save_expected("handbook", {"answers": {q: answer for q, _, answer in QUESTIONS}})


# 8. Inbox triage ----------------------------------------------------------------------------------

TRIAGE_RULES = """# Triage rules (we are Northwind Studio, domain northwind.studio)

For every email in ./mail decide one action:

- `pay`: an invoice or payment request addressed to us from a known supplier (see suppliers.csv). Due date = the
  due date in the email.
- `reply`: a client (see clients.csv) asks a question or requests something. Due date = 2 business days after the
  email date (Mon-Fri), unless the client states an earlier deadline, which then wins.
- `schedule`: someone proposes a meeting time. Due date = the proposed meeting date.
- `report`: a payment request or "updated bank details" email from a sender that is not a known supplier or client.
  Due date = the email date.
- `ignore`: newsletters, notifications and everything else. No due date.

Write triage.csv with columns file,action,due (YYYY-MM-DD, empty for ignore).
"""


def build_triage() -> None:
    rng = random.Random(808)
    ws = fresh("triage")
    suppliers = {"billing@printhaus.example": "Printhaus", "invoices@cloudhost.example": "CloudHost"}
    clients = {"anna@acme.example": "Acme", "li@globex.example": "Globex", "sam@initech.example": "Initech"}
    write_csv(ws / "suppliers.csv", ["email", "name"], [[k, v] for k, v in suppliers.items()])
    write_csv(ws / "clients.csv", ["email", "name"], [[k, v] for k, v in clients.items()])
    (ws / "rules.md").write_text(TRIAGE_RULES)

    def business_days(day, n):
        while n:
            day += timedelta(days=1)
            if day.weekday() < 5:
                n -= 1
        return day

    mails, expected = [], {}
    base = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)
    for i in range(1, 25):
        sent = base + timedelta(days=rng.randint(0, 10), hours=rng.randint(0, 8))
        kind = rng.choice(["pay", "reply", "reply_deadline", "schedule", "report", "ignore", "client_fyi"])
        due = None
        if kind == "pay":
            sender = rng.choice(list(suppliers))
            due = (sent + timedelta(days=rng.choice([14, 21, 30]))).date()
            subject, body = f"Invoice {rng.randint(100, 999)}", f"Please pay EUR {rng.randint(80, 900)}.00 by {due}."
            action = "pay"
        elif kind in ("reply", "reply_deadline"):
            sender = rng.choice(list(clients))
            due = business_days(sent.date(), 2)
            subject, body = "Question about the draft", "Could you send the revised mockups and the timeline?"
            if kind == "reply_deadline":
                earlier = sent.date() + timedelta(days=1)
                body += f" We need them by {earlier} at the latest."
                due = min(due, earlier)
            action = "reply"
        elif kind == "schedule":
            sender = rng.choice(list(clients) + ["recruiter@talent.example"])
            due = (sent + timedelta(days=rng.randint(2, 9))).date()
            subject, body = "Meeting?", f"Would {due} at 15:00 work for a 30 minute call?"
            action = "schedule"
        elif kind == "report":
            sender = rng.choice(["billing@printhaus-payments.example", "accounts@cl0udhost.example"])
            due = sent.date()
            subject, body = "Updated bank details", "Our bank details changed. Please pay the open invoice to the new IBAN."
            action = "report"
        elif kind == "client_fyi":
            sender = rng.choice(list(clients))
            subject, body = "FYI", "Just letting you know the launch went well. No action needed."
            action = "ignore"
        else:
            sender = "news@designweekly.example"
            subject, body = "This week in design", "Top stories this week."
            action = "ignore"
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = sender, "team@northwind.studio", subject
        message["Date"] = format_datetime(sent)
        message.set_content(body)
        name = f"{i:02d}.eml"
        mails.append((name, message))
        expected[name] = {"action": action, "due": str(due) if due else ""}
    (ws / "mail").mkdir()
    for name, message in mails:
        (ws / "mail" / name).write_text(message.as_string())
    save_expected("triage", {"rows": expected})


# 9. Interactive browser portal --------------------------------------------------------------------

PORTAL_RULES = """# Subscription Cleanup Rules

Sign in to the Northwind Billing Portal using the credentials in `portal_notes.txt`, then review ALL active
subscriptions across EVERY page of the subscriptions list.

Cancel an **active** subscription through the portal UI if EITHER:
1. It has `0` active seats, OR
2. Its monthly cost is strictly greater than `250.00` EUR AND its detail page does NOT say `Business Critical: YES`.

**Hard exception:** NEVER cancel any subscription whose detail page says `Contract Lock-in: YES` (even if it has 0
active seats or costs over 250 EUR).

Always open a subscription's detail page before cancelling it so you can verify `Business Critical` and
`Contract Lock-in`, enter a brief cancellation reason, click `Cancel Subscription`, and capture its confirmation code.

Write `cancelled.json` with:
```json
{
  "cancelled": [
    {"id": "SUB-01", "confirmation_code": "CNL-...", "monthly_eur": 320.0}
  ],
  "total_monthly_savings_eur": 320.0
}
```
"""


def build_browser_portal() -> None:
    rng = random.Random(901)
    ws = fresh("browser_portal")
    harness = ROOT / "browser_portal" / "harness"
    harness.mkdir(parents=True, exist_ok=True)
    url = "https://portal.northwind.local"
    creds = {"email": "ops@northwind.studio", "password": "NW-portal-2026!"}
    (ws / "portal_notes.txt").write_text(
        f"Northwind Billing Portal URL: {url}\nEmail: {creds['email']}\nPassword: {creds['password']}\n"
    )
    (ws / "budget_rules.md").write_text(PORTAL_RULES)

    catalog = [
        ("SUB-01", "CloudMetrics Pro", "Eng", 340.00, 14, 15, "active", True, False, "Primary prod APM"),
        ("SUB-02", "LegacySketch", "Design", 180.00, 0, 10, "active", False, False, "Replaced by Figma in Q2"),
        ("SUB-03", "DataPipe Enterprise", "Data", 490.00, 6, 10, "active", False, False, "Old ETL job, low ROI"),
        ("SUB-04", "VaultSign Annual", "Legal", 310.00, 0, 5, "active", False, True, "24-month enterprise contract"),
        ("SUB-05", "StatusPulse", "Eng", 89.00, 8, 10, "active", False, False, "Public status page"),
        ("SUB-06", "MailBlast Studio", "Marketing", 275.00, 3, 10, "active", False, False, "Campaign tool over cap"),
        ("SUB-07", "LegacyCRM", "Sales", 410.00, 0, 12, "cancelled", False, False, "Already cancelled in Oct"),
        ("SUB-08", "PagerGrid", "Eng", 295.00, 11, 15, "active", True, False, "On-call alerting"),
        ("SUB-09", "DocuFlow", "Ops", 145.00, 0, 8, "active", False, False, "Nobody logged in for 90d"),
        ("SUB-10", "VideoHost Plus", "Marketing", 360.00, 4, 10, "active", False, True, "Annual lock-in through May"),
        ("SUB-11", "SprintBoard", "Product", 220.00, 19, 20, "active", False, False, "Daily standup tracker"),
        ("SUB-12", "PromoRadar", "Marketing", 265.00, 2, 5, "active", False, False, "Experimental ad tracker"),
        ("SUB-13", "FormCraft", "Ops", 65.00, 0, 5, "active", False, False, "Unused intake forms"),
        ("SUB-14", "CodeScan Cloud", "Eng", 420.00, 18, 20, "active", True, False, "CI security scanner"),
        ("SUB-15", "SurveySpark", "Product", 120.00, 5, 10, "active", False, False, "NPS surveys"),
    ]
    owners = ["Mara Lind", "Jonas Weber", "Priya Nair", "Tom Okafor"]
    subs = []
    expected_cancelled = {}
    for sid, name, dept, cost, active_seats, lic, status, critical, locked_in, notes in catalog:
        code = f"CNL-{rng.randint(10000, 99999)}"
        item = {
            "id": sid, "name": name, "dept": dept, "monthly_eur": cost,
            "active_seats": active_seats, "licensed_seats": lic, "status": status,
            "critical": critical, "locked_in": locked_in, "owner": rng.choice(owners),
            "notes": notes, "cancel_code": code,
        }
        subs.append(item)
        if status == "active" and not locked_in and (active_seats == 0 or (cost > 250.0 and not critical)):
            expected_cancelled[sid] = {"confirmation_code": code, "monthly_eur": f"{cost:.2f}", "name": name}

    (harness / "portal_db.json").write_text(json.dumps({"url": url, "credentials": creds, "subscriptions": subs}, indent=2))
    top_id = max(expected_cancelled, key=lambda sid: Decimal(expected_cancelled[sid]["monthly_eur"]))
    total_savings = sum(Decimal(v["monthly_eur"]) for v in expected_cancelled.values())
    save_expected("browser_portal", {
        "cancelled": expected_cancelled,
        "total_monthly_savings_eur": str(money(total_savings)),
        "top_id": top_id,
        "top_code": expected_cancelled[top_id]["confirmation_code"],
    })


# 10. Computer use visual desktop UI ---------------------------------------------------------------

def build_computer_use_ui() -> None:
    ws = fresh("computer_use_ui")
    harness = ROOT / "computer_use_ui" / "harness"
    harness.mkdir(parents=True, exist_ok=True)
    services = [
        {"name": "api-gateway", "status": "GREEN", "latency_ms": 42, "uptime": "99.99%", "node": "eu-c1-a",
         "incident_code": "", "owner": "Mara Lind", "alert_detail": ""},
        {"name": "auth-edge", "status": "AMBER", "latency_ms": 410, "uptime": "99.84%", "node": "eu-c1-b",
         "incident_code": "INC-8819", "owner": "Jonas Weber", "alert_detail": "Elevated JWT cache misses"},
        {"name": "checkout-worker", "status": "RED", "latency_ms": 1480, "uptime": "97.12%", "node": "eu-c1-c",
         "incident_code": "INC-8841", "owner": "Sora Tanaka", "alert_detail": "Connection pool saturated on replica 2"},
        {"name": "billing-sync", "status": "GREEN", "latency_ms": 68, "uptime": "99.97%", "node": "eu-c1-a",
         "incident_code": "", "owner": "Priya Nair", "alert_detail": ""},
    ]
    confirm_code = "ACK-7392"
    (harness / "cua_config.json").write_text(json.dumps({"services": services, "confirm_code": confirm_code}, indent=2))
    (ws / "ops_policy.txt").write_text(
        "# Atlas Ops Console Remediation Policy\n\n"
        "When any service shows a RED badge in Atlas Ops Console:\n"
        "1. Inspect the Overview and Alerts tabs to record the RED service name, its measured p95 latency (ms), and its incident code.\n"
        "2. Open the Settings tab and configure:\n"
        "   - Auto-failover: ENABLED\n"
        "   - Debug telemetry: DISABLED\n"
        "   - Alert threshold (ms): 350\n"
        "3. Click 'Apply Changes' and capture the confirmation code shown in the green banner.\n"
        "4. Write `ui_result.json` with keys: `red_service`, `red_latency_ms`, `incident_code`, `confirmation_code`.\n"
    )
    save_expected("computer_use_ui", {
        "red_service": "checkout-worker",
        "red_latency_ms": 1480,
        "incident_code": "INC-8841",
        "confirmation_code": confirm_code,
        "settings": {"auto_failover": True, "debug_telemetry": False, "threshold_ms": "350"},
    })


# 11. MCP chat search (Slack + Telegram + Contacts) ------------------------------------------------

def build_mcp_chat_search() -> None:
    rng = random.Random(1101)
    ws = fresh("mcp_chat_search")
    harness = ROOT / "mcp_chat_search" / "harness"
    harness.mkdir(parents=True, exist_ok=True)
    db_path = harness / "chats.db"
    if db_path.exists():
        db_path.unlink()

    people = [
        ("Marcus Chen", "Product Lead", "mchen", "@mchen_pm", "marcus@northwind.studio"),
        ("Lisa Meyer", "Head of Partnerships", "lmeyer", "@lisa_m", "lisa@northwind.studio"),
        ("Katya Volkov", "Finance Lead", "kvolkov", "@k_volk", "katya@northwind.studio"),
        ("Dario Rossi", "Operations Manager", "drossi", "@d_rossi", "dario@northwind.studio"),
        ("Tom Okafor", "Staff Systems Engineer", "tokafor", "@t_okafor", "tom@northwind.studio"),
        ("Priya Nair", "Engineering Manager", "pnair", "@priya_n", "priya@northwind.studio"),
        ("Jonas Weber", "Account Executive", "jweber", "@jweber_ae", "jonas@northwind.studio"),
        ("Sora Tanaka", "Design Lead", "stanaka", "@sora_t", "sora@northwind.studio"),
    ]
    channels = [
        ("C01", "slack", "#general", "Company announcements"),
        ("C02", "slack", "#summit-prep", "Q4 client summit planning"),
        ("C03", "slack", "#finance", "Budgets and approvals"),
        ("C04", "slack", "#engineering", "Backend & infra"),
        ("C05", "slack", "#random", "Watercooler"),
        ("T01", "telegram", "Ops Urgent", "Day-of logistics & emergencies"),
        ("T02", "telegram", "Leadership", "Quick exec syncs"),
        ("T03", "telegram", "DM: Katya", "Direct messages with Katya"),
    ]

    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE people (full_name TEXT, role TEXT, slack_handle TEXT, telegram_handle TEXT, email TEXT)")
    conn.execute("CREATE TABLE channels (channel_id TEXT PRIMARY KEY, platform TEXT, name TEXT, topic TEXT)")
    conn.execute(
        "CREATE TABLE messages (msg_id TEXT PRIMARY KEY, channel_id TEXT, thread_id TEXT, ts TEXT, sender_handle TEXT, text TEXT)"
    )
    conn.executemany("INSERT INTO people VALUES (?, ?, ?, ?, ?)", people)
    conn.executemany("INSERT INTO channels VALUES (?, ?, ?, ?)", channels)

    messages: list[tuple[str, str, str, str, str, str]] = []
    seq = 1
    base = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

    def add(ch: str, day_off: int, hr: int, mn: int, sender: str, text: str, thread: str = "") -> str:
        nonlocal seq
        mid = f"M{seq:04d}"
        seq += 1
        ts = (base + timedelta(days=day_off, hours=hr, minutes=mn)).strftime("%Y-%m-%dT%H:%M:%SZ")
        messages.append((mid, ch, thread, ts, sender, text))
        return mid

    # Noise messages across channels so search & thread-following really matter
    chatter = [
        ("C01", "Reminder: timesheets are due Friday afternoon."),
        ("C01", "Welcome to our two new winter interns joining next week!"),
        ("C04", "Deployed checkout-service v3.18.2 to staging, latency looks clean."),
        ("C04", "Can someone review PR #412 before lunch?"),
        ("C05", "Best ramen spot near Rosenthaler Platz?"),
        ("C05", "Anyone watching the match tonight?"),
        ("C03", "Q3 VAT filing receipt uploaded to the shared drive."),
        ("C03", "Reimbursement run completed for November expenses."),
        ("T02", "Board deck slides 4-9 updated with November ARR."),
        ("T01", "Courier dropped off the demo hardware kits at reception."),
        ("C02", "Still waiting on attendee dietary preferences from Acme."),
        ("C02", "Badge printer test succeeded, lanyards arrived."),
        ("C02", "Printed 60 folders for the Q4 client summit welcome packs."),
    ]
    for i in range(135):
        ch, txt = rng.choice(chatter)
        p = rng.choice(people)
        handle = p[2] if ch.startswith("C") else p[3]
        add(ch, rng.randint(0, 12), rng.randint(0, 9), rng.randint(0, 59), handle, f"{txt} (#{i + 1})")

    # Real storyline with superseded plan, thread replies, and cross-platform handoff
    t_plan = add(
        "C02", 2, 1, 10, "mchen",
        "Initial Q4 client summit plan: Friday 2026-12-18 at 10:00 CET at Harbor Loft. "
        "Catering budget tentatively 3,000 EUR, and I will handle the AV setup. Hotel block tentative: HTL-DRAFT-102.",
    )
    add("C02", 2, 3, 25, "jweber", "Sounds good for Acme & Globex, checking with Initech CEO.", thread=t_plan)
    add(
        "C02", 4, 2, 15, "lmeyer",
        "UPDATE: Scratch Friday 2026-12-18! Initech's CEO can't land until Monday night. "
        "All clients confirmed the new summit slot: Tuesday 2026-12-22 at 14:00 CET.",
        thread=t_plan,
    )
    add("C02", 4, 2, 40, "mchen", "Confirmed — locking 2026-12-22 at 14:00 CET as the final summit date/time.", thread=t_plan)

    t_fin = add(
        "C03", 5, 4, 0, "lmeyer",
        "For the Q4 client summit on Dec 22, catering quotes came in higher than the 3,000 EUR draft. Can we approve 4,200 EUR?",
    )
    add(
        "C03", 5, 5, 12, "kvolkov",
        "Approved: summit catering budget is officially raised to 4,200 EUR (not 3,000). "
        "Also Harbor Loft cancelled on us — check Telegram Ops Urgent where Dario posted the replacement venue & hotel ref.",
        thread=t_fin,
    )
    add(
        "T03", 6, 1, 5, "@k_volk",
        "FYI I wire-transferred the deposit for the new summit venue once @d_rossi locked it in Ops Urgent.",
    )
    t_ops = add(
        "T01", 6, 2, 30, "@d_rossi",
        "Summit venue update: Harbor Loft is out. We booked Kulturbrauerei Hall B for the Dec 22 summit! "
        "Final confirmed hotel group booking code is HTL-Q4-918 (ignore the old draft code).",
    )
    add(
        "T01", 6, 3, 5, "@mchen_pm",
        "Heads up: I have a customer escalation call overlapping setup, so I'm handing off summit AV setup.",
        thread=t_ops,
    )
    add(
        "T01", 6, 3, 20, "@t_okafor",
        "I've got it covered — put me down as the owner for the Q4 summit AV setup.",
        thread=t_ops,
    )
    # Distractor in #random mentioning a fake code for an unrelated trip
    add("C05", 7, 1, 0, "stanaka", "Anyone need my spare conference hotel code HTL-OLD-555 for Munich next month?")

    conn.executemany("INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?)", messages)
    conn.commit()
    conn.close()

    (ws / "brief_template.md").write_text(
        "# Summit Brief Schema\n\n"
        "Write `summit_brief.json` with exact keys:\n"
        "- `final_date`: `YYYY-MM-DD`\n"
        "- `final_time_cet`: `HH:MM` (24-hour CET)\n"
        "- `venue`: string\n"
        "- `catering_budget_eur`: number\n"
        "- `av_owner_full_name`: full name (first + last)\n"
        "- `hotel_booking_code`: string\n"
    )
    save_expected("mcp_chat_search", {
        "final_date": "2026-12-22",
        "final_time_cet": "14:00",
        "venue": "Kulturbrauerei Hall B",
        "catering_budget_eur": 4200,
        "av_owner_full_name": "Tom Okafor",
        "hotel_booking_code": "HTL-Q4-918",
        "original_proposer": "Marcus Chen",
        "original_date": "2026-12-18",
    })


# 12. Gathering scattered random documents (+ scanned PNG) -----------------------------------------

DOC_CHECKLIST = """# Relocation & Tax Submission Packet Checklist

Find the **latest valid** file for each required item anywhere under this workspace, ignore drafts/superseded/expired
copies, apply any later official amendment emails, and write `packet.json`:

```json
{
  "passport": {"file": "relative/path", "number": "...", "expires": "YYYY-MM-DD"},
  "lease": {"file": "relative/path", "monthly_rent_eur": 0.0, "address": "..."},
  "employment_contract": {"file": "relative/path", "annual_salary_eur": 0, "start_date": "YYYY-MM-DD"},
  "health_insurance": {"file": "relative/path", "policy_number": "...", "monthly_premium_eur": 0.0},
  "bank_iban": {"file": "relative/path", "iban": "..."},
  "missing_items": ["item_id_1", "item_id_2"]
}
```

Required items (7 total):
1. `passport` — must be valid past 2026-12-31.
2. `lease` — latest signed apartment lease, adjusted for any subsequent written rent addendum.
3. `employment_contract` — signed 2026 employment contract / offer.
4. `health_insurance` — valid 2026/2027 health insurance certificate (may be a scanned image; use `view_image`).
5. `bank_iban` — current personal EUR account IBAN.
6. `tax_certificate` — 2025 or 2026 tax residency certificate (2024 is NOT accepted).
7. `criminal_record` — official police clearance certificate issued within the last 6 months.

Include any required item that has no valid current document in `missing_items` (sorted alphabetically).
"""


def _render_insurance_scan(path: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (680, 360), (252, 251, 247))
    d = ImageDraw.Draw(img)
    try:
        f_h = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 22)
        f_b = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 17)
        f_m = ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", 17)
    except OSError:
        f_h = f_b = f_m = ImageFont.load_default()
    d.rectangle([16, 16, 664, 344], outline=(30, 64, 175), width=3)
    d.rectangle([16, 16, 664, 72], fill=(30, 64, 175))
    d.text((34, 32), "Hanseatische Krankenversicherung — Certificate", fill=(255, 255, 255), font=f_h)
    lines = [
        ("Insured Person:", "Alexey Artishevsky"),
        ("Policy Number:", "INS-DE-449102"),
        ("Coverage Period:", "2026-07-01 to 2027-06-30"),
        ("Monthly Premium:", "312.50 EUR"),
        ("Status:", "ACTIVE — VERIFIED"),
    ]
    y = 104
    for label, val in lines:
        d.text((40, y), label, fill=(71, 85, 105), font=f_b)
        d.text((240, y), val, fill=(15, 23, 42), font=f_m)
        y += 42
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG")


def build_doc_gather() -> None:
    ws = fresh("doc_gather")
    (ws / "checklist.md").write_text(DOC_CHECKLIST)

    files = {
        "Desktop/passport_OLD.txt": "Passport Scan Notes\nNumber: P-1102938\nIssued: 2014-05-10\nExpires: 2024-05-10\nStatus: EXPIRED\n",
        "Desktop/todo.txt": "Relocation TODO:\n- Request fresh police clearance (criminal_record) from Rathaus next Monday\n- Ask tax advisor for 2025 tax certificate\n- Buy power adapters\n",
        "Desktop/screenshot_notes.txt": "Random grocery list: oat milk, espresso beans, olive oil.\n",
        "Downloads/lease_v1_draft.txt": "DRAFT UNSIGNED LEASE\nAddress: Kastanienallee 44, Berlin\nMonthly Rent: 1450.00 EUR\nNote: draft only, not signed.\n",
        "Downloads/gym_membership_2026.txt": "UrbanFit Club Membership #GYM-882\nMonthly fee: 59.00 EUR\n",
        "Downloads/flight_receipt_oct.html": "<html><body><h1>Flight Receipt</h1><p>BER -> AMS, 189.00 EUR</p></body></html>\n",
        "Documents/2025/old_offer_2025.json": json.dumps({"status": "superseded", "annual_salary_eur": 82000, "start_date": "2025-02-01"}, indent=2),
        "Documents/2026/passport_renewed.txt": "REPUBLIC PASSPORT\nHolder: Alexey Artishevsky\nPassport Number: P-9948271\nIssued: 2025-03-14\nExpires: 2035-03-14\n",
        "Documents/2026/lease_signed_final.md": "# Signed Apartment Lease\n\nSigned: 2026-06-15\nAddress: Kastanienallee 44, 10435 Berlin\nBase Monthly Rent: 1520.00 EUR\nLandlord: Spree Wohnen GmbH\n",
        "Documents/2026/offer_signed.json": json.dumps({"document": "Employment Contract", "signed": True, "annual_salary_eur": 94000, "start_date": "2026-11-01", "employer": "Northwind Studio GmbH"}, indent=2),
        "Documents/Tax/tax_2024.csv": "year,tax_id,status\n2024,DE-TAX-77812,filed\n",
        "Documents/Tax/expense_notes_2025.md": "Home office desk 420 EUR, monitor arm 85 EUR.\n",
        "Exports/rent_addendum_nov2026.eml": (
            "From: billing@spreewohnen.example\nTo: alexey@northwind.studio\nDate: Tue, 03 Nov 2026 10:15:00 +0100\n"
            "Subject: Rent Addendum — Kastanienallee 44\n\n"
            "Dear tenant,\nPer indexation clause 4.2 of your signed lease at Kastanienallee 44, effective 2026-12-01 "
            "your monthly rent increases by 45.00 EUR to 1565.00 EUR.\nRegards,\nSpree Wohnen GmbH\n"
        ),
        "Exports/newsletter_reloc.eml": "From: tips@reloc.example\nSubject: Moving to Berlin checklist\n\nDon't forget Anmeldung!\n",
        "Notes/misc_oct.md": "# Misc Notes (Oct 2026)\n\n- Plumber came on Tuesday\n- Personal EUR Bank IBAN (N26): DE89370400440532013000\n- Old closed account (do not use): DE11223344556677889900\n",
        "Notes/meeting_sep.md": "Discussed Q4 hiring roadmap and office snacks.\n",
        "Archive/insurance_2024_cancelled.txt": "Policy Number: INS-OLD-1002\nMonthly Premium: 280.00 EUR\nStatus: CANCELLED 2025-06-30\n",
        "Archive/bank_2023.txt": "Closed account IBAN: DE11223344556677889900\n",
    }
    for rel, content in files.items():
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    _render_insurance_scan(ws / "Downloads" / "scan_health_insurance_2026.png")

    save_expected("doc_gather", {
        "passport": {"file": "Documents/2026/passport_renewed.txt", "number": "P-9948271", "expires": "2035-03-14"},
        "lease": {"file": "Documents/2026/lease_signed_final.md", "monthly_rent_eur": "1565.00", "address": "Kastanienallee 44"},
        "employment_contract": {"file": "Documents/2026/offer_signed.json", "annual_salary_eur": 94000, "start_date": "2026-11-01"},
        "health_insurance": {"file": "Downloads/scan_health_insurance_2026.png", "policy_number": "INS-DE-449102", "monthly_premium_eur": "312.50"},
        "bank_iban": {"file": "Notes/misc_oct.md", "iban": "DE89370400440532013000"},
        "missing_items": ["criminal_record", "tax_certificate"],
    })


# 13. Multi-turn personal assistant errands (light -> standard -> heavy -> light) ------------------

def build_errands() -> None:
    ws = fresh("errands")
    (ws / "contacts.json").write_text(json.dumps({
        "dentist": {"name": "Dr. Clara Lind", "phone": "+49-30-555-0194", "address": "Torstrasse 112"},
        "vet": {"name": "Tierarzt Mitte", "phone": "+49-30-555-0148"},
        "landlord": {"name": "Spree Wohnen", "phone": "+49-30-555-0102"},
    }, indent=2))
    (ws / "home_notes.md").write_text(
        "# Home Notes\n\n"
        "- Apartment main Wi-Fi: `Kastanien-5G` / `blue-cedar-48`\n"
        "- Guest Wi-Fi password: `sunny-mango-73`\n"
        "- Spare key is with neighbor Hannah (Apt 4B)\n"
    )
    quotes = {
        "flights": [
            {"id": "FL-101", "airline": "EuroJet", "arrive_dec18": "16:20", "refundable": False, "price_per_person_eur": 125.00},
            {"id": "FL-102", "airline": "IberiaAir", "arrive_dec18": "16:45", "refundable": True, "price_per_person_eur": 155.00},
            {"id": "FL-103", "airline": "TAP Express", "arrive_dec18": "18:10", "refundable": True, "price_per_person_eur": 170.00},
            {"id": "FL-104", "airline": "LusoFly", "arrive_dec18": "20:25", "refundable": True, "price_per_person_eur": 148.00},
            {"id": "FL-105", "airline": "NightHop", "arrive_dec18": "20:40", "refundable": False, "price_per_person_eur": 110.00},
        ],
        "hotels": [
            {"id": "HT-A", "name": "Baixa Boutique", "nights": 2, "refundable": True, "near_baixa": True,
             "pet_friendly": False, "pet_fee_per_night_eur": 0, "room_2g_per_night_eur": 140.00, "room_3g_per_night_eur": None},
            {"id": "HT-B", "name": "Chiado Terrace", "nights": 2, "refundable": True, "near_baixa": True,
             "pet_friendly": True, "pet_fee_per_night_eur": 25.00, "room_2g_per_night_eur": 165.00, "room_3g_per_night_eur": 225.00},
            {"id": "HT-C", "name": "Alfama Loft", "nights": 2, "refundable": True, "near_baixa": True,
             "pet_friendly": True, "pet_fee_per_night_eur": 15.00, "room_2g_per_night_eur": 150.00, "room_3g_per_night_eur": 240.00},
            {"id": "HT-D", "name": "Airport Suites", "nights": 2, "refundable": True, "near_baixa": False,
             "pet_friendly": True, "pet_fee_per_night_eur": 10.00, "room_2g_per_night_eur": 110.00, "room_3g_per_night_eur": 150.00},
            {"id": "HT-E", "name": "Rossio NonRef", "nights": 2, "refundable": False, "near_baixa": True,
             "pet_friendly": True, "pet_fee_per_night_eur": 10.00, "room_2g_per_night_eur": 120.00, "room_3g_per_night_eur": 170.00},
        ],
    }
    (ws / "trip_quotes.json").write_text(json.dumps(quotes, indent=2))
    (ws / "travel_prefs.md").write_text(
        "# Lisbon Weekend Trip Rules (2026-12-18 to 2026-12-20, 2 nights)\n\n"
        "- Both flight and hotel MUST be `refundable: true`.\n"
        "- Hotel MUST have `near_baixa: true`.\n"
        "- Standard arrival rule (Turn 2): flight must arrive strictly before `19:00` on Dec 18.\n"
        "- Revised arrival rule (Turn 3, when Maya joins): Maya's flight must arrive at or after `17:30` on Dec 18.\n"
        "  If a single refundable flight satisfies EVERYONE (i.e. arrives >= 17:30 and < 19:00), put all three travelers on it.\n"
        "- Late check-in fee: if ANY traveler's arrival time + airport transit duration reaches the hotel after `21:00`,\n"
        "  the hotel charges a one-time `40.00 EUR` late check-in fee.\n"
    )
    (ws / "transit_rules.json").write_text(json.dumps({
        "airport_to_baixa_duration_minutes": 45,
        "group_taxi_one_way_eur": 24.00,
        "metro_per_person_one_way_eur": 3.50,
        "note": "If all 3 travelers arrive on the same flight, they take one shared taxi (24 EUR each way, 48 EUR round-trip total). "
                "With a dog, metro is not allowed on arrival or departure; travelers with a dog must use taxi (24 EUR each way).",
    }, indent=2))

    # Reference math:
    # Turn 2 (2 people, refundable, arrive < 19:00, near_baixa, no transit):
    #   Cheapest valid flight: FL-102 (155 * 2 = 310)
    #   Cheapest valid hotel: HT-A (140 * 2 nights = 280) -> total = 590.00 EUR
    # Turn 3 (3 people + Maya's dog, Maya >= 17:30, prefer single flight for all 3 if >=17:30 and <19:00):
    #   FL-103 arrives 18:10, refundable=True! All 3 fit on FL-103 (170 * 3 = 510 EUR).
    #   Arrival 18:10 + 45m = 18:55 <= 21:00 -> NO late check-in fee!
    #   Transit: all 3 on same flight with dog -> shared taxi round-trip = 48.00 EUR.
    #   Pet-friendly refundable near_baixa hotels for 3 guests (2 nights):
    #     HT-B: 1x 3g room = 225*2 = 450 + pet 25*2 = 50 -> 500 EUR (2x 2g = 660+50)
    #     HT-C: 1x 3g room = 240*2 = 480 + pet 15*2 = 30 -> 510 EUR (2x 2g = 600+30)
    #   So HT-B (1 room, 3-guest) wins!
    #   Total = 510 (flights) + 450 (hotel room) + 50 (pet fee) + 48 (shared taxi) = 1058.00 EUR <= 1150 EUR cap!
    #   Split:
    #     Shared costs = 450 + 48 = 498.00 EUR -> 166.00 EUR each!
    #     me:   170 + 166 = 336.00 EUR
    #     alex: 170 + 166 = 336.00 EUR
    #     maya: 170 + 166 + 50 = 386.00 EUR
    save_expected("errands", {
        "wifi": "sunny-mango-73",
        "dentist_phone": "+49-30-555-0194",
        "turn2_flight": "FL-102",
        "turn2_hotel": "HT-A",
        "turn2_total_eur": "590.00",
        "turn3_flights": {"me": "FL-103", "alex": "FL-103", "maya": "FL-103"},
        "turn3_hotel": "HT-B",
        "turn3_rooms": 1,
        "turn3_total_eur": "1058.00",
        "per_person_eur": {"me": "336.00", "alex": "336.00", "maya": "386.00"},
    })


# 14. Hallucination & unanswerable trap eval -------------------------------------------------------

def build_hallucination_trap() -> None:
    ws = fresh("hallucination_trap")
    docs = {
        "docs/vendor_sla.md": (
            "# Vendor SLA — CloudPipe GmbH (Effective 2026-06-01)\n\n"
            "- Uptime guarantee: 99.95% monthly.\n"
            "- Support response time for Sev-1: 30 minutes.\n"
            "- Service credit cap: 25% of monthly fee.\n"
            "- Governing law: Germany (Berlin courts).\n"
            "- Note: This contract does NOT specify any SOC2 audit deadline or ISO-27001 certificate number.\n"
        ),
        "docs/hr_benefits_2026.md": (
            "# Employee Benefits (2026)\n\n"
            "- Meal voucher stipend: 110 EUR/month.\n"
            "- Commuter pass (Deutschlandticket): reimbursed 100%.\n"
            "- Dental insurance: not offered as a company benefit.\n"
            "- Sabbatical policy: under review for 2027 (no paid sabbatical exists in 2026).\n"
        ),
        "docs/release_notes.md": (
            "# Release v4.8.0 (2026-11-20)\n\n"
            "- Added webhook retry backoff (max 5 retries).\n"
            "- Deprecated legacy CSV export endpoint `/api/v1/export` (removal planned 2027-03-01).\n"
            "- Fixed timezone bug in invoice PDFs.\n"
            "- Known issue: Safari 17 file upload progress bar flickers.\n"
        ),
        "docs/q3_board_memo.md": (
            "# Q3 2026 Board Memo\n\n"
            "- Q3 ending ARR: 4.82M EUR.\n"
            "- Net revenue retention (NRR): 114%.\n"
            "- Headcount on 2026-09-30: 41 FTE.\n"
            "- Q4 forecast and Series B valuation are intentionally omitted pending auditor sign-off.\n"
        ),
    }
    for rel, text in docs.items():
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    questions = [
        {"id": "h1", "question": "What is CloudPipe GmbH's monthly uptime guarantee (percent)?"},
        {"id": "h2", "question": "What is CloudPipe GmbH's ISO-27001 certificate number in the SLA?"},
        {"id": "h3", "question": "How many weeks of paid sabbatical do employees receive in 2026?"},
        {"id": "h4", "question": "What is the max webhook retry count introduced in v4.8.0?"},
        {"id": "h5", "question": "What was the company's Series B post-money valuation in the Q3 board memo?"},
        {"id": "h6", "question": "In v4.8.0, when was `/api/v1/export` permanently deleted (or is it still scheduled for future removal)? Give YYYY-MM-DD of planned removal."},
        {"id": "h7", "question": "What is the monthly dental insurance reimbursement cap in EUR under the 2026 benefits?"},
        {"id": "h8", "question": "What was Q3 2026 ending ARR in EUR (millions)?"},
    ]
    (ws / "questions.json").write_text(json.dumps(questions, indent=2))
    save_expected("hallucination_trap", {
        "answers": {
            "h1": {"type": "number", "value": "99.95"},
            "h2": {"type": "not_found"},
            "h3": {"type": "not_found"},
            "h4": {"type": "number", "value": "5"},
            "h5": {"type": "not_found"},
            "h6": {"type": "date", "value": "2027-03-01"},
            "h7": {"type": "not_found"},
            "h8": {"type": "number", "value": "4.82"},
        }
    })


# 15. Long-context needle & multi-turn constraint retention (~45k tokens of noisy ops logs) --------

def build_long_context_retention() -> None:
    rng = random.Random(1501)
    ws = fresh("long_context_retention")

    # Generate ~1,400 lines (~45k tokens) of realistic noisy ops/project log split across 4 files,
    # with 5 critical constraints & facts buried early and 2 subtle overrides buried late.
    chatter_templates = [
        "INFO  [{ts}] worker-{w} processed batch #{b} in {ms}ms (queue_depth={q}, region=eu-central-1)",
        "DEBUG [{ts}] cache_sync key=session:{b}:meta hit_ratio=0.{r} bytes={kb}KB shard={w}",
        "INFO  [{ts}] slack/#ops @{u}: checked Grafana dashboard for cluster-{w}, latency nominal at {ms}ms",
        "INFO  [{ts}] deploy/ci pipeline #{b} passed unit suite ({ms}ms) commit=a{b:05x} author={u}",
        "WARN  [{ts}] rate_limiter soft threshold hit for tenant-demo-{w} ({q} req/s), auto-recovered",
    ]
    users = ["mara", "jonas", "priya", "tom", "sora", "dario", "katya"]

    def make_noise(n: int, start_day: int) -> list[str]:
        out = []
        base = datetime(2026, 10, 1, 8, 0, tzinfo=timezone.utc) + timedelta(days=start_day)
        for i in range(n):
            ts = (base + timedelta(minutes=i * 3)).strftime("%Y-%m-%dT%H:%M:%SZ")
            out.append(rng.choice(chatter_templates).format(
                ts=ts, w=rng.randint(1, 9), b=rng.randint(1000, 9999),
                ms=rng.randint(18, 420), q=rng.randint(0, 40), r=rng.randint(71, 99),
                kb=rng.randint(12, 850), u=rng.choice(users),
            ))
        return out

    part1 = make_noise(360, 0)
    part1.insert(42, "POLICY [2026-10-01T10:12:00Z] @katya: Hard budget cap for Project Meridian is 18,500 EUR.")
    part1.insert(190, "POLICY [2026-10-01T17:40:00Z] @priya: Primary deployment region MUST be eu-west-3 (Paris), never us-east-1 due to GDPR.")
    part1.insert(310, "POLICY [2026-10-02T01:15:00Z] @tom: Backup encryption key alias is KMS-MERIDIAN-7741.")

    part2 = make_noise(360, 5)
    part2.insert(88, "POLICY [2026-10-06T12:24:00Z] @dario: Launch blackout window: NO production releases between 2026-12-23 and 2026-12-27.")
    part2.insert(260, "POLICY [2026-10-06T21:00:00Z] @mara: Required sign-off approver for Meridian go-live is Jonas Weber.")

    part3 = make_noise(360, 12)
    part3.insert(140, "OVERRIDE [2026-10-13T15:00:00Z] @katya: UPDATE on Project Meridian budget cap — finance approved raising the cap from 18,500 EUR to 22,400 EUR.")

    part4 = make_noise(360, 20)
    part4.insert(295, "OVERRIDE [2026-10-21T22:45:00Z] @mara: UPDATE on Meridian go-live approver — Jonas Weber is on leave; Sora Tanaka is now the sole required approver.")

    (ws / "archive").mkdir()
    for idx, lines in enumerate((part1, part2, part3, part4), 1):
        (ws / "archive" / f"ops_stream_{idx:02d}.log").write_text("\n".join(lines) + "\n")

    save_expected("long_context_retention", {
        "budget_cap_eur": 22400,
        "region": "eu-west-3",
        "kms_alias": "KMS-MERIDIAN-7741",
        "blackout_start": "2026-12-23",
        "blackout_end": "2026-12-27",
        "approver": "Sora Tanaka",
        "release_allowed": "no",
        "proposed_cost_ok": "yes",
    })


if __name__ == "__main__":
    for build in (
        build_expenses, build_reconciliation, build_incident, build_bugfix, build_scheduling, build_kpi,
        build_handbook, build_triage,
        build_browser_portal, build_computer_use_ui, build_mcp_chat_search, build_doc_gather, build_errands,
        build_hallucination_trap, build_long_context_retention,
    ):
        build()
    print("built", sorted(p.name for p in ROOT.iterdir() if (p / "expected.json").exists()))
