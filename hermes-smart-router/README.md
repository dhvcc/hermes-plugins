# hermes-smart-router

A Hermes plugin that routes every turn across OpenAI's latest ChatGPT/Codex subscription models — **GPT-6 Luna**, **GPT-6.1 Terra** (or **GPT-6.2 Sol**), and **GPT-6.3 Astra (`low`)** — using price- and prompt-cache-aware selection.

- **Light turns** (quick lookups, chat recall, small talk, simple follow-ups) go to **GPT-6 Luna** (`high`) — `medium` drops follow-up accuracy and `max` overthinks/stalls, while `high` keeps follow-ups fast and 10–20× cheaper than Terra/Sol.
- **Standard turns** (browser automation, computer use / screenshots, MCP chat search, document gathering, hallucination-sensitive QA, long-context logs, everyday coding & errands) go to **GPT-6.1 Terra** (`high`) — or **GPT-6.2 Sol** (`low`) if configured — hitting 98.7% solo across 15 scenarios at less than half the Codex credits of Sol or Astra.
- **Heavy turns** (complex multi-rule audits, tricky debugging, bug fixes, multi-constraint optimization) escalate to **GPT-6.3 Astra** at **`low` reasoning effort**, which delivers 100% quality, ~40% fewer output tokens, and ~21% faster completion than Sol at `high`, at virtually identical Codex subscription credit burn thanks to OpenAI's permanent 3× quota multiplier for `gpt-6.3-astra` (Plus, Pro, Business).

## Setup

```sh
hermes plugins install dhvcc/hermes-plugins/hermes-smart-router
hermes plugins enable hermes-smart-router
hermes smart-router setup
hermes auth add openai-codex          # sign in with ChatGPT; skip if already signed in
hermes config set model.provider openai-codex
hermes config set model.default gpt-6.1-terra   # or gpt-6.3-astra (or gpt-6.2-sol if standard_model: gpt-6.2-sol)
hermes config set --force agent.reasoning_effort high   # ceiling for routed turns
```

Restart Hermes, and the gateway if you use one, to load the plugin.

`hermes smart-router setup` picks the OpenAI API key for the turn classifier and checks it with OpenAI:

- A working `OPENAI_API_KEY` is used without questions.
- Otherwise, if you have a voice key (`VOICE_TOOLS_OPENAI_KEY`), it asks whether to use that one.
- Otherwise, or if you say no, it asks you to paste a key and saves it to the profile's `.env`.

Without a working key the plugin does nothing and Hermes runs as usual. Your Codex login stays with Hermes; the plugin never touches it.

The key pays for one [Decisions API](https://developers.openai.com/api/docs/guides/decisions) call per turn: $0.10 per 1M input tokens with output free, so a fraction of a cent. You can also point `decisions_url` at a local OpenAI-compatible passthrough (such as LiteLLM).

For long contexts, the router guards every candidate model against its Codex context window per turn (so a >245k-token prompt on 500k `gpt-6.1-terra` or `gpt-6.2-sol` stays there instead of overflowing 272k `gpt-6-luna` or `gpt-6.3-astra`), and `-900k` variants route within their own `-900k` group.

## How it works

1. **Classify the turn.** The Decisions API reads the new message (marking images as `[image]`) and the last few plain-text messages, labeling the turn `light`, `standard`, or `heavy`. Follow-ups like "continue" or cross-file calculations stay on `standard`/`heavy`; direct recall and simple lookups go to `light`. Any ≥40% chance of `heavy` escalates to `heavy`.
2. **Heavy goes to `heavy_model` (`gpt-6.3-astra`)** at `heavy_effort` (`low` by default, capped at your reasoning effort; or `inherit` to use your effort verbatim). If Astra isn't entitled on your account or is rate-limited, heavy turns degrade cleanly to `standard_model` at your full reasoning effort.
3. **Light and standard pick the cheapest capable model**, factoring in real prompt cache state, your turn cadence, per-model measured output verbosity, and official OpenAI rates. If leaving a warm higher-tier cache would let it expire right before you probably need that tier again, the router keeps it warm only when that saves money.
4. **Multimodal & computer-use ready.** Messages with `image_url` / `input_image` screenshots (browser & `computer_use`) remain routable across the GPT-6 vision lineup, while non-image media (audio/video) and active server-side `compaction` history stay native.
5. **One model per turn.** Tool loops never switch mid-turn.

The model is chosen inside Hermes's Responses transport, before Hermes builds the request. Hermes's own history conversion, reasoning replay filtering, streaming, retries and fallbacks stay unchanged.

If anything goes wrong, Hermes behaves as if the plugin weren't installed. The plugin never retries on its own:
- A failed routed call hands the rest of the turn back to Hermes.
- A rate-limited or missing model is skipped for a while.
- If the Decisions API fails, routing pauses for 5 minutes. A rejected key turns routing off until restart.

## Privacy and requirements

- Each user turn sends the new message and up to six recent user and assistant messages (text only, with `[image]` placeholders; earlier messages cut to 2,000 characters, the new one to 4,000) to `decisions_url` (`https://api.openai.com/v1/decisions` by default), using `api_key_env`. Tool output and files are not sent.
- The plugin makes no other network calls, writes no files, stores no credentials and sends no telemetry. Decisions are logged to Hermes's `agent.log` without message text.
- The model is swapped by a subclass of Hermes's Responses transport, registered through `agent.transports.register_transport`. This needs the default `plugins.isolation: in_process`; under `host` isolation the plugin refuses to load and Hermes runs normally.

## Settings

All optional, in `config.yaml`:

```yaml
plugins:
  entries:
    hermes-smart-router:
      settings:
        mode: route            # or shadow: log decisions without changing anything
        cost_basis: codex_credits  # codex_credits (permanent 3x Astra quota) or api (raw API list prices)
        api_key_env: OPENAI_API_KEY
        decisions_url: https://api.openai.com/v1/decisions
        light_model: gpt-6-luna
        standard_model: gpt-6.1-terra   # or gpt-6.2-sol (with standard_effort: low)
        heavy_model: gpt-6.3-astra
        light_effort: high
        standard_effort: high
        heavy_effort: low      # or inherit to keep your agent.reasoning_effort
        skip_platforms: [cron]
        cache_ttl_seconds: 300
```

Each decision is logged to `logs/agent.log`:

```
smart-router: session=… tier=heavy (p_heavy=0.84) -> gpt-6.3-astra/low, prompt~4k tokens, heavy task
```

## Eval

Fifteen assistant scenarios on a real Hermes Agent (`v1.0.5`) — the original eight (receipts audit, bank reconciliation, log incident, bugfix, timezone scheduling, KPI report, handbook, inbox triage), five real-world workflows (interactive browser portal, desktop computer use with rendered PNG screenshots and coordinate clicks, SQLite-backed Slack/Telegram MCP chat search, messy multi-folder document gathering with a scanned PNG certificate, 4-turn mixed-tier errands), plus two stress tests (8-question hallucination abstention traps and ~45k-token long-context retention with late overrides). Every output value and server/UI side effect is graded. Details in [docs/eval.md](docs/eval.md).

| Mode | Quality | Codex credits / session (3× Astra) | API-equiv cost / session | Time / session | Avg output tokens |
|---|---:|---:|---:|---:|---:|
| 6 Luna (`high`) | 97% | 0.09 cr ($0.004) | $0.004 | 64 s | 1,687 |
| 6.1 Terra (`high`) | 99% | 0.59 cr ($0.024) | $0.024 | 37 s | 1,037 |
| 6.2 Sol (`high`) | 100% | 1.32 cr ($0.053) | $0.053 | 45 s | 1,312 |
| 6.3 Astra (`low`) | 100% | 1.38 cr ($0.055) | $0.165 | 35 s | 767 |
| Smart (`Sol` mid) | 100% | 1.49 cr ($0.060) | $0.074 | 34 s | 843 |
| **Smart router (default)** | **100%** | **0.67 cr ($0.027)** | **$0.042** | **37 s** | **918** |

- **`gpt-6.3-astra (low)` vs `gpt-6.2-sol (high)`**: Under OpenAI's **permanent 3× ChatGPT/Codex subscription quota boost** (Plus, Pro, Business at Standard speed), Astra-low burns almost the exact same subscription quota as 6.2 Sol (**1.38 vs 1.32 credits/session**), while finishing **21% faster** (35 s vs 45 s) with **42% fewer output tokens** (767 vs 1,312). At raw API list prices it is 3.1× pricier ($0.165 vs $0.053).
- **Smart router (`6 Luna high` → `6.1 Terra high` → `6.3 Astra low`)**: **100% quality (15/15)**, **-49% Codex credits vs 6.2 Sol**, **-51% Codex credits vs 6.3 Astra-low** (**-75% raw API cost vs Astra-low**, **-21% raw API cost vs Sol**), and **17% faster than 6.2 Sol**.

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/eval-dark.png"><img alt="Quality, cost and time per session" src="docs/eval.png"></picture>

## Tests

```sh
python3 -m unittest discover -s tests
```

With the Hermes runtime on `PYTHONPATH`, the same command also runs contract tests against the real Hermes transport.

## License

MIT
