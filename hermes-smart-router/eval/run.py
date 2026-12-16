"""Run the agentic scenarios through a real Hermes agent on the Codex subscription.

    HERMES_HOME=~/.hermes PYTHONPATH=<hermes-agent> <hermes-venv>/bin/python eval/run.py --mode smart --out eval/results/smart-1.json

Modes:
- ``luna``: plain Hermes on ``gpt-6-luna``
- ``terra``: plain Hermes on ``gpt-6.1-terra``
- ``sol``: plain Hermes on ``gpt-6.2-sol`` (at ``--effort``)
- ``sol-low``: plain Hermes on ``gpt-6.2-sol`` at ``low`` reasoning effort
- ``astra-low``: plain Hermes on ``gpt-6.3-astra`` at ``low`` reasoning effort
- ``astra``: plain Hermes on ``gpt-6.3-astra`` (at ``--effort``)
- ``smart``: Hermes on ``gpt-6.2-sol`` (or ``--base-model``) with this repo's ``hermes-smart-router`` plugin active

Each scenario runs in a fresh copy of its workspace with terminal, file, and any scenario-specific synthetic
toolsets (browser, computer use, MCP chats, image viewer). Follow-up turns continue the same session.
Costs are API-equivalent USD using official OpenAI rates (falling back when Hermes's static price snapshot
hasn't added the newest GPT-6.2/6.3 slugs yet), Decisions API calls included.
"""
from __future__ import annotations

import argparse
import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

EVAL = Path(__file__).resolve().parent
PLUGIN_ROOT = EVAL.parent
SCENARIOS = EVAL / "agentic"

# (model, forced_effort_or_None)
MODES: dict[str, tuple[str, str | None]] = {
    "luna": ("gpt-6-luna", None),
    "luna-xhigh": ("gpt-6-luna", "xhigh"),
    "luna-max": ("gpt-6-luna", "max"),
    "terra": ("gpt-6.1-terra", None),
    "sol": ("gpt-6.2-sol", None),
    "sol-low": ("gpt-6.2-sol", "low"),
    "astra-low": ("gpt-6.3-astra", "low"),
    "astra": ("gpt-6.3-astra", None),
    "smart": ("gpt-6.1-terra", None),
    "smart-sol": ("gpt-6.2-sol", None),
}
DECISIONS_USD_PER_INPUT_TOKEN = 0.10 / 1e6
# Permanent 3x Codex subscription quota multiplier on gpt-6.3-astra (Plus/Pro/Business, Standard speed).
CODEX_QUOTA_MULTIPLIER: dict[str, float] = {
    "gpt-6.3-astra": 3.0,
}
USD_PER_CODEX_CREDIT = 0.04

# Official OpenAI standard API pricing (USD per 1M tokens):
# (input, cache_read, cache_write, output, input_272k+, cache_read_272k+, cache_write_272k+, output_272k+)
OFFICIAL_RATES: dict[str, tuple[float, float, float, float, float, float, float, float]] = {
    "gpt-6-luna": (0.10, 0.01, 0.125, 0.50, 0.20, 0.02, 0.25, 0.75),
    "gpt-6.1-terra": (1.00, 0.05, 1.25, 5.00, 2.00, 0.10, 2.50, 7.50),
    "gpt-6-sol": (2.00, 0.20, 2.50, 10.00, 4.00, 0.40, 5.00, 15.00),
    "gpt-6.1-sol": (2.00, 0.10, 2.50, 10.00, 4.00, 0.20, 5.00, 15.00),
    "gpt-6.2-sol": (2.00, 0.10, 2.50, 10.00, 4.00, 0.20, 5.00, 15.00),
    "gpt-6-astra": (10.00, 1.00, 12.50, 50.00, 20.00, 2.00, 25.00, 75.00),
    "gpt-6.2-astra": (8.00, 0.40, 10.00, 40.00, 16.00, 0.80, 20.00, 60.00),
    "gpt-6.3-astra": (8.00, 0.40, 10.00, 40.00, 16.00, 0.80, 20.00, 60.00),
}
TIER_THRESHOLD = 272_000


def _load_local_plugin():
    if "hermes_smart_router" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "hermes_smart_router",
            PLUGIN_ROOT / "__init__.py",
            submodule_search_locations=[str(PLUGIN_ROOT)],
        )
        mod = importlib.util.module_from_spec(spec)
        sys.modules["hermes_smart_router"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["hermes_smart_router"]


def _load_dotenv_if_present() -> None:
    env_path = Path(os.environ.get("HERMES_HOME", "~/.hermes")).expanduser() / ".env"
    if not env_path.is_file():
        return
    for raw in env_path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def _normalize_model(model: str) -> str:
    bare = (model or "").strip().lower().rsplit("/", 1)[-1]
    bare = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", bare)
    return bare.removesuffix("-900k").removesuffix("-pro")


def _usd_cost(model: str, usage: dict, estimate_usage_cost, CanonicalUsage) -> float:
    norm = _normalize_model(model)
    inp = int(usage.get("input_tokens") or 0)
    out = int(usage.get("output_tokens") or 0)
    cr = int(usage.get("cache_read_tokens") or 0)
    cw = int(usage.get("cache_write_tokens") or 0)
    prompt_total = int(usage.get("prompt_tokens") or (inp + cr + cw))
    # Prefer Hermes's official pricing snapshot when known.
    canonical = CanonicalUsage(input_tokens=inp, output_tokens=out, cache_read_tokens=cr, cache_write_tokens=cw)
    res = estimate_usage_cost(norm, canonical, provider="openai")
    if res.status == "estimated" and res.amount_usd is not None:
        return float(res.amount_usd)
    rates = OFFICIAL_RATES.get(norm)
    if not rates:
        return 0.0
    r_in, r_cr, r_cw, r_out = rates[4:] if prompt_total > TIER_THRESHOLD else rates[:4]
    # Note: on Codex Responses, uncached input tokens appear in input_tokens (cache_write_tokens is often 0).
    uncached = max(0, prompt_total - cr - cw) if not inp else inp
    return (uncached * r_in + cr * r_cr + cw * r_cw + out * r_out) / 1e6


def _sub_usd(model: str, api_usd: float) -> float:
    mult = CODEX_QUOTA_MULTIPLIER.get(_normalize_model(model), 1.0)
    return api_usd / mult


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=sorted(MODES), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--suite", choices=("agentic", "hard"), default="agentic", help="scenario suite to run")
    parser.add_argument("--ids", default="", help="comma-separated scenario ids (default: all)")
    parser.add_argument("--effort", default="high", help="reasoning effort for non-fixed modes (default: high)")
    parser.add_argument("--base-model", default="", help="override base model for --mode smart")
    parser.add_argument("--decisions-url", default="", help="override Decisions API URL (e.g. local LiteLLM passthrough)")
    parser.add_argument("--api-key-env", default="", help="override env var holding the Decisions API key")
    parser.add_argument("--settings-json", default="", help="JSON overrides for smart-router settings")
    args = parser.parse_args()
    args.out = args.out.resolve()

    _load_dotenv_if_present()
    suite_dir = EVAL / args.suite
    sys.path.insert(0, str(suite_dir))
    from extra_tools import mount_scenario_tools
    from grade import grade

    import hermes_bootstrap  # noqa: F401
    from agent.transports import register_transport
    from agent.transports.codex import ResponsesApiTransport
    from agent.usage_pricing import CanonicalUsage, estimate_usage_cost
    from hermes_cli.plugins import get_plugin_manager
    from hermes_cli.runtime_provider import resolve_runtime_provider
    from run_agent import AIAgent

    base_model, forced_effort = MODES[args.mode]
    if args.mode == "smart" and args.base_model:
        base_model = args.base_model
    run_effort = forced_effort or args.effort

    manager = get_plugin_manager()
    # Start from clean native transport so installed plugins in ~/.hermes/plugins don't collide.
    register_transport("codex_responses", ResponsesApiTransport)
    calls: list[dict] = []
    decision_tokens: list[int] = []
    manager._hooks.setdefault("post_api_request", []).append(
        lambda **kw: calls.append({
            "model": kw.get("response_model") or kw.get("model") or "",
            "effort": ((kw.get("request") or {}).get("reasoning") or {}).get("effort") if isinstance(kw.get("request"), dict) else None,
            "usage": kw.get("usage") or {},
        }))

    unloads: list = []
    if args.mode in ("smart", "smart-sol"):
        pkg = _load_local_plugin()
        from hermes_smart_router import decisions, hermes_api
        from hermes_smart_router.router import Router
        from hermes_smart_router.settings import Settings
        from hermes_smart_router.transport import install_transport

        cfg = json.loads(args.settings_json) if args.settings_json else {}
        if args.mode == "smart-sol":
            cfg.setdefault("standard_model", "gpt-6.2-sol")
            cfg.setdefault("standard_effort", "low")
        if args.decisions_url:
            cfg["decisions_url"] = args.decisions_url
        if args.api_key_env:
            cfg["api_key_env"] = args.api_key_env
        # Auto-detect local LiteLLM passthrough if OPENAI_API_KEY is unset and LITELLM_MASTER_KEY is present.
        if "api_key_env" not in cfg and not os.environ.get("OPENAI_API_KEY") and os.environ.get("LITELLM_MASTER_KEY"):
            cfg["api_key_env"] = "LITELLM_MASTER_KEY"
            cfg.setdefault("decisions_url", "http://127.0.0.1:4000/openai_passthrough/v1/decisions")

        settings = Settings.load(lambda k, d: cfg.get(k, d))

        @contextmanager
        def recording_open(request, timeout):
            with decisions._open(request, timeout=timeout) as response:
                payload = response.read()
            decision_tokens.append(int(json.loads(payload).get("usage", {}).get("input_tokens") or 0))
            yield io.BytesIO(payload)

        def classify(history, message, session_id):
            key = os.environ.get(settings.api_key_env) or hermes_api.secret(settings.api_key_env)
            if not key:
                raise SystemExit(f"no API key in {settings.api_key_env} for the Decisions API")
            url = getattr(settings, "decisions_url", decisions.API_URL) or decisions.API_URL
            return decisions.classify(
                history, message, api_key=key, session_id=session_id,
                timeout=hermes_api.DECISIONS_TIMEOUT_S, open_url=recording_open, api_url=url,
            )

        router = Router(settings, classify=classify)
        ctx = SimpleNamespace(on_unload=unloads.append)
        install_transport(ctx, router)
        manager._hooks.setdefault("pre_llm_call", []).append(router.on_turn)
        manager._hooks.setdefault("post_api_request", []).append(router.on_api_success)
        manager._hooks.setdefault("api_request_error", []).append(router.on_api_error)

    runtime = resolve_runtime_provider(requested="openai-codex", target_model=base_model)
    scenarios = json.loads((suite_dir / "scenarios.json").read_text())
    if args.ids:
        wanted = set(args.ids.split(","))
        scenarios = [s for s in scenarios if s["id"] in wanted]

    rows = []
    try:
        for scenario in scenarios:
            calls.clear()
            decision_tokens.clear()
            workspace = Path(tempfile.mkdtemp(prefix=f"eval-{scenario['id']}-"))
            shutil.copytree(suite_dir / scenario["id"] / "workspace", workspace, dirs_exist_ok=True)
            os.chdir(workspace)
            started, history, responses, turn_models, error = time.monotonic(), None, [], [], None
            with mount_scenario_tools(scenario["id"], suite_dir / scenario["id"], workspace) as extra_toolsets:
                agent = AIAgent(
                    model=base_model, provider=runtime["provider"], api_mode=runtime["api_mode"],
                    base_url=runtime["base_url"], api_key=runtime["api_key"],
                    enabled_toolsets=["terminal", "file", *extra_toolsets],
                    cwd=str(workspace), session_id=f"eval-{args.mode}-{uuid.uuid4().hex[:8]}", platform="cli",
                    quiet_mode=True, skip_memory=True, skip_context_files=True, skip_background_review=True,
                    load_soul_identity=False, reasoning_config={"effort": run_effort}, max_iterations=60,
                )
                try:
                    for prompt in scenario["turns"]:
                        before = len(calls)
                        result = agent.run_conversation(prompt, conversation_history=history)
                        history = result.get("messages", [])
                        responses.append(str(result.get("final_response") or ""))
                        turn_models.append(sorted({
                            f"{c['model']}/{c['effort']}" if c.get("effort") else c["model"]
                            for c in calls[before:]
                        }))
                except Exception as exc:
                    error = f"{type(exc).__name__}: {exc}"[:300]
                finally:
                    agent.close()
            seconds = time.monotonic() - started
            responses += [""] * (len(scenario["turns"]) - len(responses))
            os.chdir(EVAL)
            parts = grade(scenario["id"], workspace, responses)
            shutil.rmtree(workspace, ignore_errors=True)
            out_toks = sum(int((c.get("usage") or {}).get("output_tokens") or 0) for c in calls)
            reas_toks = sum(int((c.get("usage") or {}).get("reasoning_tokens") or 0) for c in calls)
            in_toks = sum(int((c.get("usage") or {}).get("prompt_tokens") or (c.get("usage") or {}).get("input_tokens") or 0) for c in calls)
            cr_toks = sum(int((c.get("usage") or {}).get("cache_read_tokens") or 0) for c in calls)
            call_api_costs = [_usd_cost(c["model"], c["usage"], estimate_usage_cost, CanonicalUsage) for c in calls]
            call_sub_costs = [_sub_usd(c["model"], cost) for c, cost in zip(calls, call_api_costs)]
            llm_usd = sum(call_api_costs)
            sub_usd = sum(call_sub_costs)
            rows.append({
                "id": scenario["id"], "mode": args.mode, "effort": run_effort,
                "score": round(sum(parts.values()) / len(parts), 4),
                "parts": parts, "seconds": round(seconds, 1), "turn_models": turn_models,
                "api_calls": len(calls), "prompt_tokens": in_toks, "cache_read_tokens": cr_toks,
                "output_tokens": out_toks, "reasoning_tokens": reas_toks,
                "llm_usd": round(llm_usd, 6),
                "codex_sub_usd": round(sub_usd, 6),
                "codex_credits": round(sub_usd / USD_PER_CODEX_CREDIT, 4),
                "decisions_usd": round(sum(decision_tokens) * DECISIONS_USD_PER_INPUT_TOKEN, 6),
                "error": error, "answers": [response.strip()[-400:] for response in responses],
            })
            print(json.dumps(rows[-1]), flush=True)
    finally:
        for cb in unloads:
            try:
                cb()
            except Exception:
                pass
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"mode": args.mode, "model": base_model, "effort": run_effort, "rows": rows}, indent=2))


if __name__ == "__main__":
    main()
