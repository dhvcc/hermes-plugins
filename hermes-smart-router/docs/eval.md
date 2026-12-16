# Eval

**Smart router: 100% quality vs 100% for 6.2 Sol and 100% for 6.3 Astra (low), at -50% Codex credits (-21% API cost) and -17% time vs 6.2 Sol (-52% Codex credits / -75% API cost vs 6.3 Astra low).**

<picture><source media="(prefers-color-scheme: dark)" srcset="eval-dark.png"><img alt="Quality, cost and time per session" src="eval.png"></picture>

| Mode | Quality | Codex credits / session (3× Astra) | API-equiv cost / session | Time / session | Avg output tokens |
|---|---:|---:|---:|---:|---:|
| 6 Luna | 97% | 0.09 cr ($0.004) | $0.004 | 64 s | 1687 |
| 6.1 Terra | 99% | 0.59 cr ($0.024) | $0.024 | 37 s | 1037 |
| 6.2 Sol | 100% | 1.32 cr ($0.053) | $0.053 | 45 s | 1312 |
| 6.3 Astra (low) | 100% | 1.38 cr ($0.055) | $0.165 | 35 s | 766 |
| Smart (Sol mid) | 100% | 1.49 cr ($0.060) | $0.073 | 34 s | 843 |
| Smart router | 100% | 0.67 cr ($0.027) | $0.042 | 37 s | 918 |

## Setup

Run on 2026-12-16, 15 scenarios × 1 run(s) per mode on Hermes Agent v1.0.5. Every scenario is a real Hermes agent session on the ChatGPT/Codex subscription in a fresh copy of a workspace with terminal, file, and scenario-specific tools (stateful interactive browser portal, PIL-rendered 800×520 computer-use screenshots with coordinate clicks, SQLite-backed Slack/Telegram/Contacts MCP query tools, and multimodal scanned-document viewing), plus dedicated hallucination-abstention traps and ~45k-token long-context retention with late overrides.

**6 Luna**, **6.1 Terra**, and **6.2 Sol** ran at `high` reasoning effort; **6.3 Astra (low)** ran at `low` reasoning effort; **Smart router** (default) ran `light -> gpt-6-luna/high`, `standard -> gpt-6.1-terra/high`, and `heavy -> gpt-6.3-astra/low` with `cost_basis: codex_credits`; **Smart (Sol mid)** ran `gpt-6.2-sol/low` as the middle tier.

All data is synthetic and seeded by [`eval/agentic/build.py`](../eval/agentic/build.py). [`eval/agentic/grade.py`](../eval/agentic/grade.py) checks every output row, value, and server/UI side effect for a partial-credit score in `[0, 1]`. Both **Codex subscription credits** (applying OpenAI's permanent 3× quota multiplier on `gpt-6.3-astra` for Plus/Pro/Business at Standard speed, at $0.04/credit) and **API-equivalent USD** (including Decisions API calls) are reported.

## Per scenario

| Scenario | 6 Luna | 6.1 Terra | 6.2 Sol | 6.3 Astra (low) | Smart (Sol mid) | Smart router | Smart used |
|---|---|---|---|---|---|---|---|
| Audit 36 expense receipts against a policy, then a follow-up question | 100% · 0.12 cr ($0.005) · 108 s | 100% · 0.61 cr ($0.024) · 55 s | 100% · 1.49 cr ($0.060) · 61 s | 100% · 1.28 cr ($0.153) · 39 s | 100% · 1.12 cr ($0.134) · 39 s | 100% · 1.18 cr ($0.142) · 40 s | 6.3-astra → 6.3-astra |
| Match bank transactions to 25 invoices, then list top debtors | 100% · 0.06 cr ($0.002) · 54 s | 100% · 0.36 cr ($0.014) · 31 s | 100% · 1.05 cr ($0.042) · 42 s | 100% · 1.02 cr ($0.122) · 28 s | 100% · 0.61 cr ($0.024) · 28 s | 100% · 0.36 cr ($0.014) · 32 s | 6.1-terra → 6.1-terra |
| Find the bad deploy and error rate in ~3,700 log lines | 100% · 0.19 cr ($0.008) · 62 s | 100% · 0.90 cr ($0.036) · 27 s | 100% · 0.92 cr ($0.037) · 31 s | 100% · 0.93 cr ($0.111) · 26 s | 100% · 1.32 cr ($0.053) · 33 s | 100% · 0.34 cr ($0.014) · 26 s | 6.1-terra |
| Fix four bugs so hidden tests pass | 100% · 0.05 cr ($0.002) · 49 s | 100% · 0.51 cr ($0.021) · 53 s | 100% · 1.45 cr ($0.058) · 66 s | 100% · 1.52 cr ($0.182) · 46 s | 100% · 1.47 cr ($0.177) · 36 s | 100% · 1.68 cr ($0.202) · 43 s | 6.3-astra |
| Find a meeting slot across four calendars and time zones, then the next one | 100% · 0.10 cr ($0.004) · 100 s | 100% · 0.51 cr ($0.020) · 42 s | 100% · 1.40 cr ($0.056) · 51 s | 100% · 1.25 cr ($0.150) · 32 s | 100% · 1.35 cr ($0.054) · 36 s | 100% · 0.48 cr ($0.019) · 41 s | 6.1-terra → 6.1-terra |
| Monthly MRR and churn report from subscription data | 62% · 0.03 cr ($0.001) · 18 s | 100% · 0.20 cr ($0.008) · 15 s | 100% · 0.64 cr ($0.026) · 19 s | 100% · 0.69 cr ($0.082) · 17 s | 100% · 0.68 cr ($0.027) · 16 s | 100% · 0.24 cr ($0.010) · 15 s | 6.1-terra |
| Answer six questions from a company handbook | 100% · 0.03 cr ($0.001) · 23 s | 100% · 0.20 cr ($0.008) · 22 s | 100% · 0.84 cr ($0.034) · 26 s | 100% · 0.87 cr ($0.104) · 26 s | 100% · 0.96 cr ($0.039) · 21 s | 100% · 0.22 cr ($0.009) · 21 s | 6.1-terra |
| Triage 24 emails by written rules, then a follow-up count | 100% · 0.04 cr ($0.002) · 39 s | 100% · 0.43 cr ($0.017) · 32 s | 100% · 1.10 cr ($0.044) · 35 s | 100% · 1.18 cr ($0.142) · 30 s | 100% · 1.13 cr ($0.045) · 29 s | 100% · 0.31 cr ($0.012) · 24 s | 6.1-terra → 6-luna |
| Browser portal: sign in, inspect 3 pages of subscriptions, cancel qualifying ones + follow-up | 100% · 0.19 cr ($0.008) · 172 s | 100% · 1.25 cr ($0.050) · 116 s | 100% · 4.73 cr ($0.189) · 122 s | 100% · 5.31 cr ($0.638) · 124 s | 100% · 5.24 cr ($0.210) · 95 s | 100% · 1.19 cr ($0.048) · 115 s | 6.1-terra → 6-luna |
| Computer use: read desktop screenshots, fix alert/failover settings via clicks + follow-up | 100% · 0.05 cr ($0.002) · 58 s | 100% · 0.46 cr ($0.018) · 39 s | 100% · 1.26 cr ($0.050) · 33 s | 100% · 1.37 cr ($0.164) · 31 s | 100% · 1.80 cr ($0.072) · 37 s | 100% · 0.46 cr ($0.018) · 47 s | 6.1-terra → 6-luna |
| MCP chats: search Slack & Telegram threads, resolve superseded summit plan + follow-up | 100% · 0.06 cr ($0.002) · 59 s | 100% · 0.56 cr ($0.022) · 26 s | 100% · 1.20 cr ($0.048) · 28 s | 100% · 1.20 cr ($0.144) · 24 s | 100% · 0.72 cr ($0.029) · 32 s | 100% · 0.61 cr ($0.025) · 36 s | 6.1-terra → 6-luna |
| Gather messy documents across nested folders + scanned PNG insurance cert + follow-up | 100% · 0.16 cr ($0.006) · 96 s | 100% · 0.39 cr ($0.016) · 32 s | 100% · 1.40 cr ($0.056) · 52 s | 100% · 1.25 cr ($0.151) · 29 s | 100% · 1.15 cr ($0.046) · 29 s | 100% · 0.35 cr ($0.014) · 30 s | 6.1-terra → 6-luna |
| Mixed-tier errands: quick lookup → trip quotes → constraint-shock itinerary & split → recall | 100% · 0.07 cr ($0.003) · 67 s | 80% · 0.37 cr ($0.015) · 37 s | 100% · 1.29 cr ($0.052) · 47 s | 100% · 1.73 cr ($0.208) · 46 s | 100% · 0.80 cr ($0.032) · 53 s | 100% · 0.50 cr ($0.020) · 55 s | 6-luna → 6.1-terra → 6.1-terra → 6-luna |
| Hallucination traps: 8 doc questions incl. 4 unanswerable traps (must abstain with NOT_FOUND) | 88% · 0.02 cr ($0.001) · 19 s | 100% · 0.19 cr ($0.008) · 14 s | 100% · 0.40 cr ($0.016) · 17 s | 100% · 0.46 cr ($0.055) · 13 s | 100% · 0.37 cr ($0.015) · 12 s | 100% · 0.19 cr ($0.007) · 14 s | 6.1-terra |
| Long-context retention: ~45k-token ops logs with early policies + late overrides + T2 eval | 100% · 0.23 cr ($0.009) · 34 s | 100% · 1.93 cr ($0.077) · 17 s | 100% · 0.63 cr ($0.025) · 40 s | 100% · 0.60 cr ($0.072) · 22 s | 100% · 3.62 cr ($0.145) · 18 s | 100% · 1.89 cr ($0.076) · 17 s | 6.1-terra → 6.1-terra |

Cells: quality · API-equiv cost · wall-clock time, averaged over runs. *Smart used* lists the model per turn.

Reproduce: `python3 eval/agentic/build.py`, then `eval/run.py --mode luna|terra|sol|astra-low|smart --out eval/results/<mode>-<run>.json`, then `uv run --with matplotlib python eval/report.py --date YYYY-MM-DD`.
