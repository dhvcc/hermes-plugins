"""Build docs/eval.md, docs/eval.png and docs/eval-dark.png from eval/results/<mode>-<run>.json.

    uv run --with matplotlib python eval/report.py --date 2026-12-16
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
MODES = [
    ("luna", "6 Luna"),
    ("terra", "6.1 Terra"),
    ("sol", "6.2 Sol"),
    ("astra-low", "6.3 Astra (low)"),
    ("smart-sol", "Smart (Sol mid)"),
    ("smart", "Smart router"),
]
THEMES = {
    "light": {
        "series": {
            "luna": "#2a78d6",
            "terra": "#8b63d9",
            "sol": "#eb6834",
            "astra-low": "#d44b6a",
            "smart-sol": "#189ab4",
            "smart": "#1baf7a",
        },
        "ink": "#1f1f1e", "muted": "#6b6a64", "grid": "#e6e5e0", "surface": "#fcfcfb",
    },
    "dark": {
        "series": {
            "luna": "#3987e5",
            "terra": "#9f7aea",
            "sol": "#d95926",
            "astra-low": "#e05c7a",
            "smart-sol": "#28b5cf",
            "smart": "#199e70",
        },
        "ink": "#f0efec", "muted": "#a3a29b", "grid": "#2c2c2a", "surface": "#0d1117",
    },
}
SCENARIOS = {
    "expense_audit": "Audit 36 expense receipts against a policy, then a follow-up question",
    "reconciliation": "Match bank transactions to 25 invoices, then list top debtors",
    "incident": "Find the bad deploy and error rate in ~3,700 log lines",
    "bugfix": "Fix four bugs so hidden tests pass",
    "scheduling": "Find a meeting slot across four calendars and time zones, then the next one",
    "kpi_report": "Monthly MRR and churn report from subscription data",
    "handbook": "Answer six questions from a company handbook",
    "triage": "Triage 24 emails by written rules, then a follow-up count",
    "browser_portal": "Browser portal: sign in, inspect 3 pages of subscriptions, cancel qualifying ones + follow-up",
    "computer_use_ui": "Computer use: read desktop screenshots, fix alert/failover settings via clicks + follow-up",
    "mcp_chat_search": "MCP chats: search Slack & Telegram threads, resolve superseded summit plan + follow-up",
    "doc_gather": "Gather messy documents across nested folders + scanned PNG insurance cert + follow-up",
    "errands": "Mixed-tier errands: quick lookup → trip quotes → constraint-shock itinerary & split → recall",
    "hallucination_trap": "Hallucination traps: 8 doc questions incl. 4 unanswerable traps (must abstain with NOT_FOUND)",
    "long_context_retention": "Long-context retention: ~45k-token ops logs with early policies + late overrides + T2 eval",
}
USD_PER_CODEX_CREDIT = 0.04


def row_sub_usd(row: dict) -> float:
    if "codex_sub_usd" in row and row["codex_sub_usd"] is not None:
        return float(row["codex_sub_usd"])
    models = {m.split("/")[0] for turn in row.get("turn_models") or () for m in turn}
    if models == {"gpt-6.3-astra"}:
        return float(row["llm_usd"]) / 3.0
    return float(row["llm_usd"])


def row_credits(row: dict) -> float:
    if "codex_credits" in row and row["codex_credits"] is not None:
        return float(row["codex_credits"])
    return row_sub_usd(row) / USD_PER_CODEX_CREDIT


def load() -> dict:
    runs = defaultdict(list)
    for path in sorted((ROOT / "eval" / "results").glob("*-*.json")):
        data = json.loads(path.read_text())
        runs[data["mode"]].append(data["rows"])
    return runs


def run_totals(rows: list[dict]) -> dict:
    return {
        "score": mean(r["score"] for r in rows),
        "credits": mean(row_credits(r) for r in rows),
        "sub_usd": mean(row_sub_usd(r) + r["decisions_usd"] for r in rows),
        "usd": mean(r["llm_usd"] + r["decisions_usd"] for r in rows),
        "seconds": mean(r["seconds"] for r in rows),
        "out": mean(r.get("output_tokens") or 0 for r in rows),
    }


def chart(summary: dict, active_modes: list[tuple[str, str]], path: Path, theme: dict) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    metrics = [
        ("score", "Quality (avg score)", lambda v: v * 100, "{:.0f}%"),
        ("credits", "Codex sub credits / session", lambda v: v, "{:.2f} cr"),
        ("usd", "API-equiv cost / session", lambda v: v * 100, "{:.1f}¢"),
        ("seconds", "Time / session", lambda v: v, "{:.0f} s"),
    ]
    ink, muted, grid, surface = theme["ink"], theme["muted"], theme["grid"], theme["surface"]
    fig, axes = plt.subplots(1, 4, figsize=(16, 4.0), dpi=180, facecolor=surface)
    labels = [label for _, label in active_modes][::-1]
    for ax, (key, title, scale, fmt) in zip(axes, metrics):
        ax.set_facecolor(surface)
        vmax = max(scale(run[key]) for m, _ in active_modes for run in summary[m]["runs"]) or 1.0
        for y, (mode, _) in enumerate(active_modes[::-1]):
            color = theme["series"][mode]
            values = [scale(run[key]) for run in summary[mode]["runs"]]
            value = mean(values)
            ax.barh(y, value, height=0.6, color=color, zorder=2)
            if len(values) > 1:
                ax.plot([min(values), max(values)], [y, y], color=ink, linewidth=1.2, zorder=3)
            label_x = max(values) if len(values) > 1 else value
            ax.text(label_x + vmax * 0.025, y, fmt.format(value), color=ink, fontsize=8.5, ha="left", va="center")
        ax.set_yticks(range(len(labels)), labels, fontsize=9, color=ink)
        ax.set_title(title, color=ink, fontsize=10.5, loc="left")
        ax.set_xlim(0, vmax * 1.32)
        ax.grid(axis="x", color=grid, linewidth=0.8, zorder=0)
        ax.tick_params(axis="x", colors=muted, labelsize=8, length=0)
        ax.tick_params(axis="y", length=0)
        for side in ax.spines.values():
            side.set_visible(False)
    fig.text(
        0.01, 0.01,
        "15 scenarios (incl. browser, CUA, MCP chats, doc gather, errands, hallucination traps & ~45k long-context). Credits reflect permanent 3× Codex quota on 6.3 Astra ($0.04/cr).",
        color=muted, fontsize=8,
    )
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    fig.savefig(path, facecolor=surface)


PICTURE = (
    '<picture><source media="(prefers-color-scheme: dark)" srcset="{prefix}eval-dark.png">'
    '<img alt="Quality, cost and time per session" src="{prefix}eval.png"></picture>'
)


def pct(new: float, base: float) -> str:
    return f"{(new - base) / base * 100:+.0f}%"


def _short_model(m: str) -> str:
    return m.split("-2026")[0].replace("gpt-", "")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", required=True)
    args = parser.parse_args()
    runs = load()
    active_modes = [(m, label) for m, label in MODES if runs.get(m)]
    summary = {}
    for mode, _ in active_modes:
        totals = [run_totals(rows) for rows in runs[mode]]
        summary[mode] = {
            "runs": totals,
            **{k: mean(t[k] for t in totals) for k in ("score", "credits", "sub_usd", "usd", "seconds", "out")},
        }
    smart = summary["smart"]
    sol = summary["sol"]
    astra = summary.get("astra-low")
    n_runs = min(len(runs[m]) for m, _ in active_modes)

    headline = (
        f"**Smart router: {smart['score']:.0%} quality vs {sol['score']:.0%} for 6.2 Sol"
        + (f" and {astra['score']:.0%} for 6.3 Astra (low)" if astra else "")
        + f", at {pct(smart['credits'], sol['credits'])} Codex credits ({pct(smart['usd'], sol['usd'])} API cost) and {pct(smart['seconds'], sol['seconds'])} time vs 6.2 Sol"
        + (f" ({pct(smart['credits'], astra['credits'])} Codex credits / {pct(smart['usd'], astra['usd'])} API cost vs 6.3 Astra low)" if astra else "")
        + ".**"
    )
    lines = [
        "# Eval", "",
        headline, "",
        PICTURE.format(prefix=""), "",
        "| Mode | Quality | Codex credits / session (3× Astra) | API-equiv cost / session | Time / session | Avg output tokens |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for mode, label in active_modes:
        s = summary[mode]
        lines.append(
            f"| {label} | {s['score']:.0%} | {s['credits']:.2f} cr (${s['sub_usd']:.3f}) | ${s['usd']:.3f} | {s['seconds']:.0f} s | {s['out']:.0f} |"
        )

    lines += [
        "", "## Setup", "",
        f"Run on {args.date}, {len(SCENARIOS)} scenarios × {n_runs} run(s) per mode on Hermes Agent v1.0.5. Every scenario is a real Hermes agent "
        "session on the ChatGPT/Codex subscription in a fresh copy of a workspace with terminal, file, and scenario-specific "
        "tools (stateful interactive browser portal, PIL-rendered 800×520 computer-use screenshots with coordinate clicks, "
        "SQLite-backed Slack/Telegram/Contacts MCP query tools, and multimodal scanned-document viewing), plus dedicated "
        "hallucination-abstention traps and ~45k-token long-context retention with late overrides.", "",
        "**6 Luna**, **6.1 Terra**, and **6.2 Sol** ran at `high` reasoning effort; **6.3 Astra (low)** ran at `low` reasoning "
        "effort; **Smart router** (default) ran `light -> gpt-6-luna/high`, `standard -> gpt-6.1-terra/high`, and "
        "`heavy -> gpt-6.3-astra/low` with `cost_basis: codex_credits`; **Smart (Sol mid)** ran `gpt-6.2-sol/low` as the middle tier.", "",
        "All data is synthetic and seeded by [`eval/agentic/build.py`](../eval/agentic/build.py). "
        "[`eval/agentic/grade.py`](../eval/agentic/grade.py) checks every output row, value, and server/UI side effect "
        "for a partial-credit score in `[0, 1]`. Both **Codex subscription credits** (applying OpenAI's permanent 3× quota "
        "multiplier on `gpt-6.3-astra` for Plus/Pro/Business at Standard speed, at $0.04/credit) and **API-equivalent USD** "
        "(including Decisions API calls) are reported.", "",
        "## Per scenario", "",
        "| Scenario | " + " | ".join(label for _, label in active_modes) + " | Smart used |",
        "|---|" + "|".join("---" for _ in active_modes) + "|---|",
    ]

    by = {mode: defaultdict(list) for mode, _ in active_modes}
    for mode, _ in active_modes:
        for rows in runs[mode]:
            for row in rows:
                by[mode][row["id"]].append(row)

    for scenario, description in SCENARIOS.items():
        cells = []
        for mode, _ in active_modes:
            rows = by[mode].get(scenario, [])
            if not rows:
                cells.append("—")
                continue
            cells.append(
                f"{mean(r['score'] for r in rows):.0%} · {mean(row_credits(r) for r in rows):.2f} cr"
                f" (${mean(r['llm_usd'] + r['decisions_usd'] for r in rows):.3f})"
                f" · {mean(r['seconds'] for r in rows):.0f} s"
            )
        used = " / ".join(sorted({
            " → ".join("+".join(_short_model(m) for m in turn) or "?" for turn in r["turn_models"])
            for r in by["smart"].get(scenario, [])
        }))
        lines.append(f"| {description} | " + " | ".join(cells) + f" | {used} |")

    lines += [
        "", "Cells: quality · API-equiv cost · wall-clock time, averaged over runs. *Smart used* lists the model per turn.", "",
        "Reproduce: `python3 eval/agentic/build.py`, then `eval/run.py --mode luna|terra|sol|astra-low|smart "
        "--out eval/results/<mode>-<run>.json`, then `uv run --with matplotlib python eval/report.py --date YYYY-MM-DD`.", "",
    ]
    (ROOT / "docs").mkdir(exist_ok=True)
    chart(summary, active_modes, ROOT / "docs" / "eval.png", THEMES["light"])
    chart(summary, active_modes, ROOT / "docs" / "eval-dark.png", THEMES["dark"])
    (ROOT / "docs" / "eval.md").write_text("\n".join(lines))


if __name__ == "__main__":
    main()
