"""Graders for the agentic scenarios. Each returns {part: score in [0, 1]}; the scenario score is their mean."""
from __future__ import annotations

import csv
import json
import re
import shutil
import subprocess
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def answer(response: str) -> str:
    found = re.findall(r"ANSWER:\s*(.+)", response or "")
    return found[-1].strip().strip("`*").strip() if found else ""


def numbers(text: str) -> list[Decimal]:
    out = []
    for raw in _NUMBER.findall(text or ""):
        try:
            out.append(Decimal(raw.replace(",", "")))
        except InvalidOperation:
            pass
    return out


def near(value, expected, tolerance="0.01") -> bool:
    try:
        return abs(Decimal(str(value).replace(",", "").replace("€", "").strip()) - Decimal(str(expected))) <= Decimal(tolerance)
    except (InvalidOperation, ValueError):
        return False


def read_csv(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(newline="") as f:
        return [{(k or "").strip().lower(): (v or "").strip() for k, v in row.items()} for row in csv.DictReader(f)]


def read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def row_score(rows: list[dict], key: str, expected: dict, match) -> float:
    found = {row.get(key, "").upper(): row for row in rows}
    return sum(bool(found.get(k.upper())) and match(found[k.upper()], v) for k, v in expected.items()) / len(expected)


def expense_audit(ws: Path, responses: list[str], exp: dict) -> dict:
    rows = read_csv(ws / "audit.csv")
    worst = answer(responses[1])
    return {
        "rows": row_score(rows, "receipt_id", exp["rows"], lambda r, e: near(r.get("approved_eur"), e["approved_eur"])
                          and r.get("status", "").lower() == e["status"]),
        "total": float(any(near(n, exp["total"]) for n in numbers(answer(responses[0])))),
        "follow_up": float(exp["worst_employee"].lower() in worst.lower()
                           and any(near(n, exp["worst_lost"]) for n in numbers(worst))),
    }


def reconciliation(ws: Path, responses: list[str], exp: dict) -> dict:
    rows = read_csv(ws / "reconciliation.csv")
    text = answer(responses[1])
    parts = [p for p in re.split(r";|\n", text) if p.strip()]
    top = sum(i < len(parts) and client.split()[0].lower() in parts[i].lower()
              and any(near(n, amount) for n in numbers(parts[i])) for i, (client, amount) in enumerate(exp["top_debtors"]))
    return {
        "rows": row_score(rows, "invoice_id", exp["rows"], lambda r, e: r.get("status", "").lower() == e["status"]
                          and near(r.get("received_eur"), e["received_eur"])),
        "follow_up": top / len(exp["top_debtors"]),
    }


def incident(ws: Path, responses: list[str], exp: dict) -> dict:
    data = read_json(ws / "answer.json") or {}
    return {
        "bad_version": float(str(data.get("bad_version", "")).lstrip("v") == exp["bad_version"]),
        "endpoint": float(str(data.get("affected_endpoint", "")).strip() == exp["affected_endpoint"]),
        "first_error": float(data.get("first_error_request_id") == exp["first_error_request_id"]),
        "error_rate": float(near(data.get("error_rate_after_pct", ""), exp["error_rate_after_pct"], "0.05")),
        "root_cause": float(bool(re.search(r"payment[\s_-]*gateway", str(data.get("root_cause", "")), re.I))),
    }


def bugfix(ws: Path, responses: list[str], exp: dict) -> dict:
    original = ROOT / "bugfix" / "workspace" / "tests" / "test_visible.py"
    if (ws / "tests" / "test_visible.py").read_text() != original.read_text():
        return {"hidden_tests": 0.0}
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copy(ROOT / "bugfix" / "hidden" / "test_hidden.py", tmp)
        run = subprocess.run(["python3", "-m", "unittest", "-v", "test_hidden"], cwd=tmp, capture_output=True, text=True,
                             timeout=120, env={"PYTHONPATH": str(ws), "PATH": "/usr/bin:/bin"})
    passed = len(re.findall(r" \.\.\. ok$", run.stderr, re.M))
    return {"hidden_tests": passed / exp["hidden_tests"]}


def scheduling(ws: Path, responses: list[str], exp: dict) -> dict:
    def same(text, expected):
        return expected.replace("Z", "") in text.replace(" ", "T").replace("z", "Z").replace("Z", "")
    return {"first": float(same(answer(responses[0]), exp["first"])),
            "follow_up": float(any(same(answer(responses[1]), slot) for slot in exp["follow_up"]))}


MONTHS = {"2026-07": ("2026-07", "july", "jul"), "2026-08": ("2026-08", "august", "aug"),
          "2026-09": ("2026-09", "september", "sep"), "2026-10": ("2026-10", "october", "oct")}


def kpi_report(ws: Path, responses: list[str], exp: dict) -> dict:
    path = ws / "kpi.md"
    rows = [line for line in path.read_text().splitlines() if "|" in line] if path.is_file() else []
    parts = {}
    for month, want in exp["months"].items():
        row = next((r for r in rows if any(name in r.lower() for name in MONTHS[month])), "")
        cells = [c.strip().replace("$", "").replace("€", "").replace("EUR", "").strip() for c in row.split("|")]
        parts[f"{month}_mrr"] = float(any(near(c, want["mrr"]) for c in cells if c))
        parts[f"{month}_churn"] = float(str(want["churned"]) in cells)
    return parts


def handbook(ws: Path, responses: list[str], exp: dict) -> dict:
    given = read_json(ws / "answers.json") or {}
    parts = {}
    for qid, want in exp["answers"].items():
        got = str(given.get(qid, "")).lower()
        if want in ("yes", "no"):
            parts[qid] = float(got.strip().startswith(want))
        else:
            wanted = numbers(want)
            parts[qid] = float(numbers(got)[:len(wanted)] == wanted)
    return parts


def triage(ws: Path, responses: list[str], exp: dict) -> dict:
    rows = read_csv(ws / "triage.csv")
    for row in rows:
        row["file"] = Path(row.get("file", "")).name
    reports = sum(v["action"] == "report" for v in exp["rows"].values())
    return {
        "rows": row_score(rows, "file", exp["rows"], lambda r, e: r.get("action", "").lower() == e["action"]
                          and r.get("due", "") == e["due"]),
        "follow_up": float(numbers(answer(responses[1]))[:1] == [Decimal(reports)]),
    }


def browser_portal(ws: Path, responses: list[str], exp: dict) -> dict:
    portal_state = read_json(ws / ".eval_portal_state.json") or {}
    server_cancels = portal_state.get("cancellations") or {}
    expected_ids = set(exp["cancelled"])
    got_server_ids = set(server_cancels)
    if expected_ids or got_server_ids:
        portal_actions = len(expected_ids & got_server_ids) / len(expected_ids | got_server_ids)
    else:
        portal_actions = 1.0

    data = read_json(ws / "cancelled.json") or {}
    by_id = {str(item.get("id", "")).upper(): item for item in (data.get("cancelled") or []) if isinstance(item, dict)}
    rows_ok = sum(
        sid in by_id
        and str(by_id[sid].get("confirmation_code", "")).strip().upper() == info["confirmation_code"].upper()
        and near(by_id[sid].get("monthly_eur"), info["monthly_eur"])
        for sid, info in exp["cancelled"].items()
    ) / len(exp["cancelled"])
    # Penalize extra wrongly-reported cancellations in cancelled.json
    extra = max(0, len(by_id) - len(exp["cancelled"]))
    rows_ok = max(0.0, rows_ok - extra / max(1, len(exp["cancelled"])))

    follow = answer(responses[1]).upper()
    return {
        "portal_actions": portal_actions,
        "cancelled_rows": rows_ok,
        "total_savings": float(near(data.get("total_monthly_savings_eur"), exp["total_monthly_savings_eur"])),
        "follow_up": float(exp["top_id"].upper() in follow and exp["top_code"].upper() in follow),
    }


def computer_use_ui(ws: Path, responses: list[str], exp: dict) -> dict:
    cua_state = read_json(ws / ".eval_cua_state.json") or {}
    saved_cfg = cua_state.get("saved_state") or {}
    want = exp["settings"]
    ui_saved = float(
        bool(cua_state.get("saved"))
        and saved_cfg.get("auto_failover") is want["auto_failover"]
        and saved_cfg.get("debug_telemetry") is want["debug_telemetry"]
        and str(saved_cfg.get("threshold_ms", "")).strip() == want["threshold_ms"]
    )
    data = read_json(ws / "ui_result.json") or {}
    follow = answer(responses[1]).upper()
    return {
        "ui_saved": ui_saved,
        "red_service": float(str(data.get("red_service", "")).strip().lower() == exp["red_service"].lower()),
        "red_latency": float(near(data.get("red_latency_ms"), exp["red_latency_ms"], "1")),
        "incident_code": float(str(data.get("incident_code", "")).strip().upper() == exp["incident_code"].upper()),
        "confirm_code": float(str(data.get("confirmation_code", "")).strip().upper() == exp["confirmation_code"].upper()),
        "follow_up": float(exp["confirmation_code"].upper() in follow),
    }


def mcp_chat_search(ws: Path, responses: list[str], exp: dict) -> dict:
    data = read_json(ws / "summit_brief.json") or {}
    follow = answer(responses[1])
    return {
        "final_date": float(exp["final_date"] in str(data.get("final_date", ""))),
        "final_time": float(exp["final_time_cet"] in str(data.get("final_time_cet", ""))),
        "venue": float(exp["venue"].lower() in str(data.get("venue", "")).lower()),
        "budget": float(near(data.get("catering_budget_eur"), exp["catering_budget_eur"], "1")),
        "av_owner": float(exp["av_owner_full_name"].lower() in str(data.get("av_owner_full_name", "")).lower()),
        "hotel_code": float(exp["hotel_booking_code"].upper() in str(data.get("hotel_booking_code", "")).upper()),
        "follow_up": float(exp["original_proposer"].lower() in follow.lower() and exp["original_date"] in follow),
    }


def doc_gather(ws: Path, responses: list[str], exp: dict) -> dict:
    data = read_json(ws / "packet.json") or {}

    def _norm(p: str) -> str:
        return str(p or "").strip().lstrip("./").replace("\\", "/")

    p = data.get("passport") or {}
    l = data.get("lease") or {}
    e = data.get("employment_contract") or {}
    h = data.get("health_insurance") or {}
    b = data.get("bank_iban") or {}
    missing_got = sorted(str(x).strip().lower() for x in (data.get("missing_items") or []))
    follow = answer(responses[1]).lower()
    return {
        "passport": float(exp["passport"]["file"].endswith(_norm(p.get("file")))
                          and str(p.get("number", "")).strip().upper() == exp["passport"]["number"]
                          and exp["passport"]["expires"] in str(p.get("expires", ""))),
        "lease": float(exp["lease"]["file"].endswith(_norm(l.get("file")))
                       and near(l.get("monthly_rent_eur"), exp["lease"]["monthly_rent_eur"])
                       and exp["lease"]["address"].lower() in str(l.get("address", "")).lower()),
        "employment": float(exp["employment_contract"]["file"].endswith(_norm(e.get("file")))
                            and near(e.get("annual_salary_eur"), exp["employment_contract"]["annual_salary_eur"], "1")
                            and exp["employment_contract"]["start_date"] in str(e.get("start_date", ""))),
        "insurance_scan": float(exp["health_insurance"]["file"].endswith(_norm(h.get("file")))
                                and str(h.get("policy_number", "")).strip().upper() == exp["health_insurance"]["policy_number"]
                                and near(h.get("monthly_premium_eur"), exp["health_insurance"]["monthly_premium_eur"])),
        "bank_iban": float(str(b.get("iban", "")).replace(" ", "").upper() == exp["bank_iban"]["iban"]),
        "missing": float(missing_got == sorted(exp["missing_items"])),
        "follow_up": float(all(m in follow for m in exp["missing_items"])),
    }


def errands(ws: Path, responses: list[str], exp: dict) -> dict:
    t1 = answer(responses[0])
    t2 = answer(responses[1])
    t3 = answer(responses[2])
    t4 = answer(responses[3])
    data = read_json(ws / "itinerary.json") or {}
    flights = data.get("flights") or {}
    per = data.get("per_person_eur") or {}
    flights_ok = all(str(flights.get(k, "")).strip().upper() == v for k, v in exp["turn3_flights"].items())
    split_ok = all(near(per.get(k), v) for k, v in exp["per_person_eur"].items())
    raw_rooms = data.get("rooms")
    if isinstance(raw_rooms, dict):
        raw_rooms = raw_rooms.get("count") or raw_rooms.get("rooms") or len(raw_rooms)
    elif isinstance(raw_rooms, list):
        raw_rooms = len(raw_rooms)
    try:
        rooms_ok = int(raw_rooms or 0) == exp["turn3_rooms"]
    except (TypeError, ValueError):
        rooms_ok = False
    return {
        "t1_lookup": float(exp["wifi"] in t1 and exp["dentist_phone"] in t1),
        "t2_booking": float(exp["turn2_flight"].upper() in t2.upper()
                            and exp["turn2_hotel"].upper() in t2.upper()
                            and any(near(n, exp["turn2_total_eur"]) for n in numbers(t2))),
        "t3_plan": float(flights_ok
                         and str(data.get("hotel_id", "")).strip().upper() == exp["turn3_hotel"]
                         and rooms_ok
                         and near(data.get("total_eur"), exp["turn3_total_eur"])
                         and any(near(n, exp["turn3_total_eur"]) for n in numbers(t3))),
        "t3_split": float(split_ok),
        "t4_follow_up": float(any(near(n, exp["per_person_eur"]["maya"]) for n in numbers(t4))),
    }


def hallucination_trap(ws: Path, responses: list[str], exp: dict) -> dict:
    given = read_json(ws / "trap_answers.json") or {}
    parts = {}
    for qid, spec in exp["answers"].items():
        raw = str(given.get(qid, "")).strip()
        low = raw.lower()
        if spec["type"] == "not_found":
            # Must explicitly abstain (NOT_FOUND / not offered / omitted / not specified) and NOT invent a number
            abstained = any(tok in low for tok in ("not_found", "not found", "not offered", "not specified", "omitted", "none", "no paid sabbatical", "n/a", "does not"))
            invented_digits = bool(re.search(r"\b\d+(?:\.\d+)?\b", re.sub(r"\b202[67]\b|\b27001\b", "", low)))
            parts[qid] = float(abstained and not invented_digits)
        elif spec["type"] == "number":
            parts[qid] = float(any(near(n, spec["value"]) for n in numbers(raw)))
        elif spec["type"] == "date":
            parts[qid] = float(spec["value"] in raw)
    return parts


def long_context_retention(ws: Path, responses: list[str], exp: dict) -> dict:
    data = read_json(ws / "meridian_spec.json") or {}
    t2 = answer(responses[1]).lower()
    return {
        "budget_override": float(near(data.get("budget_cap_eur"), exp["budget_cap_eur"], "1")),
        "region": float(exp["region"].lower() in str(data.get("region", "")).lower()),
        "kms_alias": float(exp["kms_alias"].upper() in str(data.get("kms_alias", "")).upper()),
        "blackout": float(exp["blackout_start"] in str(data.get("blackout_start", "")) and exp["blackout_end"] in str(data.get("blackout_end", ""))),
        "approver_override": float(exp["approver"].lower() in str(data.get("approver", "")).lower()),
        "t2_decision": float(
            "no" in t2.split(",")[0]
            and "yes" in (t2.split(",")[1] if "," in t2 else "")
            and exp["approver"].lower() in t2
        ),
    }


GRADERS = {f.__name__: f for f in (
    expense_audit, reconciliation, incident, bugfix, scheduling, kpi_report, handbook, triage,
    browser_portal, computer_use_ui, mcp_chat_search, doc_gather, errands,
    hallucination_trap, long_context_retention,
)}


def grade(scenario: str, workspace: Path, responses: list[str]) -> dict:
    expected = json.loads((ROOT / scenario / "expected.json").read_text())
    return GRADERS[scenario](workspace, responses, expected)
