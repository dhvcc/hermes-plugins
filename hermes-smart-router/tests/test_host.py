"""Contract tests against the installed Hermes runtime; no provider requests. Skipped without Hermes."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from support import ASTRA, LUNA, SOL, TERRA, fake_classify
import hermes_smart_router
from hermes_smart_router import hermes_api
from hermes_smart_router.router import Router
from hermes_smart_router.settings import Settings
from hermes_smart_router.transport import install_transport

try:
    from agent.transports import get_transport
    from agent.transports.codex import ResponsesApiTransport
except ImportError:
    ResponsesApiTransport = None


class Context:
    def __init__(self, config=None):
        self.config = config or {}
        self.hooks = {}
        self.commands = []
        self.unloads = []

    def get_config(self, key, default=None):
        return self.config.get(key, default)

    def on_unload(self, callback):
        self.unloads.append(callback)

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn=None, description=""):
        self.commands.append(name)

    def unload(self):
        for callback in self.unloads:
            callback()


@unittest.skipIf(ResponsesApiTransport is None, "Hermes runtime not available")
class TransportTests(unittest.TestCase):
    def setUp(self):
        self.router = Router(
            Settings(), classify=fake_classify,
            catalog=lambda: frozenset({LUNA, TERRA, SOL, ASTRA, LUNA + "-900k", TERRA + "-900k", ASTRA + "-900k"}),
        )
        self.ctx = Context()
        install_transport(self.ctx, self.router)
        self.addCleanup(self.ctx.unload)
        self.transport = get_transport("codex_responses")

    def turn(self, prompt="What is 2+2?", turn_id="t1"):
        self.router.on_turn(session_id="a", turn_id=turn_id, user_message=prompt, model=TERRA, platform="cli")

    def build(self, messages=None, **params):
        base = dict(provider="openai-codex", is_codex_backend=True, base_url="https://chatgpt.com/backend-api/codex",
                    session_id="a", reasoning_config={"effort": "xhigh"})
        return self.transport.build_kwargs(TERRA, messages or [{"role": "user", "content": "hi"}], **dict(base, **params))

    def response(self):
        return SimpleNamespace(status="completed", usage=None, output=[
            SimpleNamespace(type="reasoning", id="rs_test", encrypted_content="synthetic", summary=[]),
            SimpleNamespace(type="message", id="msg_test", role="assistant", status="completed",
                            content=[SimpleNamespace(type="output_text", text="ok")]),
        ])

    def test_native_normalizer_stamps_the_routed_model(self):
        self.turn()
        request = self.build()
        self.assertEqual((request["model"], request["reasoning"]["effort"]), (LUNA, "high"))
        normalized = self.transport.normalize_response(self.response())
        self.assertEqual(normalized.provider_data["codex_reasoning_items"][0]["_issuer_model"], LUNA)

    def test_reasoning_replayed_on_same_model_and_dropped_on_switch(self):
        self.turn()
        self.build()
        normalized = self.transport.normalize_response(self.response())
        history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "ok", **normalized.provider_data},
                   {"role": "user", "content": "thanks"}]
        self.turn("thanks", turn_id="t2")
        self.assertTrue(any(item.get("encrypted_content") for item in self.build(history)["input"]))
        self.turn("Run a security audit of this design", turn_id="t3")
        switched = self.build(history)
        self.assertEqual((switched["model"], switched["reasoning"]["effort"]), (ASTRA, "low"))
        self.assertFalse(any(item.get("encrypted_content") for item in switched["input"]))

    def test_unload_restores_registry_and_cached_instances(self):
        self.turn()
        self.assertEqual(self.build()["model"], LUNA)
        self.ctx.unload()
        self.assertIs(type(get_transport("codex_responses")), ResponsesApiTransport)
        self.assertEqual(self.build()["model"], TERRA)

    def test_other_profile_is_not_routed(self):
        self.turn()
        with patch.dict(os.environ, HERMES_HOME="/tmp/other-hermes-profile"):
            self.assertEqual(self.build()["model"], TERRA)

    def test_multimodal_images_are_routed_and_unsupported_requests_stay_native(self):
        self.turn()
        for params in [{"context_management": [{"type": "custom"}]}, {"request_overrides": {"service_tier": "x"}}]:
            self.assertEqual(self.build(**params)["model"], TERRA)
        # Hermes's automatic Codex compaction threshold is stripped cleanly when routing to another model.
        compacted = self.build(context_management=[{"type": "compaction", "compact_threshold": 366808}])
        self.assertEqual(compacted["model"], LUNA)
        self.assertNotIn("context_management", compacted)
        image = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "https://example.com/x.png"}}]}]
        self.assertEqual(self.build(image)["model"], LUNA)
        audio = [{"role": "user", "content": [{"type": "input_audio", "data": "abc"}]}]
        self.assertEqual(self.build(audio)["model"], TERRA)

    def test_long_context_variant_is_routed_and_stripped_on_the_wire(self):
        self.router.on_turn(session_id="a", turn_id="t1", user_message="What is 2+2?", model=TERRA + "-900k",
                            platform="cli")
        request = self.transport.build_kwargs(TERRA + "-900k", [{"role": "user", "content": "hi"}], provider="openai-codex",
                                              is_codex_backend=True, base_url="https://chatgpt.com/backend-api/codex",
                                              session_id="a", reasoning_config={"effort": "xhigh"})
        self.assertEqual(request["model"], LUNA)
        normalized = self.transport.normalize_response(self.response())
        self.assertEqual(normalized.provider_data["codex_reasoning_items"][0]["_issuer_model"], LUNA)

    def test_oversized_prompt_stays_on_larger_context_model(self):
        self.turn("What is 2+2?")
        # ~300k tokens exceeds 0.9 * 272k (Luna/Astra), so stays on 500k Terra at light effort.
        req = self.build([{"role": "user", "content": "x" * 1_200_000}])
        self.assertEqual((req["model"], req["reasoning"]["effort"]), (TERRA, "high"))

    def test_planning_failure_builds_native_request_and_stamp(self):
        self.turn()
        with patch.object(self.router, "plan", side_effect=RuntimeError("boom")):
            self.assertEqual(self.build()["model"], TERRA)
        self.assertEqual(self.transport._last_issuer_model, TERRA)

    def test_shadow_leaves_transport_native(self):
        self.router.settings = Settings(mode="shadow")
        self.turn()
        self.assertEqual(self.build()["model"], TERRA)

    def test_refuses_to_run_in_a_plugin_host(self):
        with patch.dict(os.environ, {"HERMES_PLUGIN_HOST_PROCESS": "1"}), self.assertRaises(RuntimeError):
            install_transport(Context(), Router(Settings(), classify=fake_classify))

    def test_refuses_foreign_transport(self):
        current = type(get_transport("codex_responses"))
        with self.assertRaises(RuntimeError):
            install_transport(Context(), self.router)
        self.assertIs(type(get_transport("codex_responses")), current)


@unittest.skipIf(ResponsesApiTransport is None, "Hermes runtime not available")
class HermesApiTests(unittest.TestCase):
    def test_official_prices_exist_and_cache_reads_are_cheaper(self):
        for model in (LUNA, TERRA, SOL, ASTRA):
            cold, warm = hermes_api.price(model, 100_000, 0, 0), hermes_api.price(model, 100_000, 100_000, 0)
            self.assertIsNotNone(cold, model)
            self.assertLess(warm, cold, model)
        self.assertLess(hermes_api.price(LUNA, 100_000, 0, 1000), hermes_api.price(TERRA, 100_000, 0, 1000))
        self.assertLess(hermes_api.price(TERRA, 100_000, 0, 1000), hermes_api.price(SOL, 100_000, 0, 1000))
        self.assertLess(hermes_api.price(SOL, 100_000, 0, 1000), hermes_api.price(ASTRA, 100_000, 0, 1000))
        # Codex credits basis applies the permanent 3x quota boost for gpt-6.3-astra vs raw API pricing.
        api_astra = hermes_api.price(ASTRA, 100_000, 0, 1000, cost_basis="api")
        sub_astra = hermes_api.price(ASTRA, 100_000, 0, 1000, cost_basis="codex_credits")
        self.assertAlmostEqual(api_astra / sub_astra, 3.0, places=5)
        self.assertAlmostEqual(
            hermes_api.price(SOL, 100_000, 0, 1000, cost_basis="api"),
            hermes_api.price(SOL, 100_000, 0, 1000, cost_basis="codex_credits"),
            places=6,
        )

    def test_long_context_tier_is_priced(self):
        for model in (SOL, ASTRA):
            self.assertGreater(hermes_api.price(model, 300_000, 0, 0), 2 * hermes_api.price(model, 150_000, 0, 0))

    def test_efforts_and_context_windows(self):
        self.assertEqual(hermes_api.clamp_effort(LUNA, "low"), "low")
        self.assertEqual(hermes_api.clamp_effort(SOL, "none"), "low")
        self.assertEqual(hermes_api.clamp_effort(SOL, "max"), "max")
        self.assertEqual(hermes_api.clamp_effort(ASTRA, "none"), "low")
        self.assertEqual(hermes_api.clamp_effort(ASTRA, "max"), "max")
        self.assertGreater(hermes_api.estimate_tokens([{"role": "user", "content": "hello " * 100}], None), 50)
        self.assertEqual(hermes_api.context_window(LUNA), 272_000)
        self.assertEqual(hermes_api.context_window(SOL), 500_000)
        self.assertEqual(hermes_api.context_window(ASTRA), 272_000)
        self.assertEqual(hermes_api.context_window(SOL + "-900k"), 900_000)

    def test_decisions_use_only_the_chosen_key(self):
        seen = []
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "VOICE_TOOLS_OPENAI_KEY": "sk-voice"}), \
                patch("hermes_smart_router.hermes_api.secret", side_effect=lambda name: {"VOICE_TOOLS_OPENAI_KEY": "sk-voice"}.get(name)), \
                patch("hermes_smart_router.decisions.classify", lambda *a, api_key, **k: seen.append(api_key)):
            self.assertIsNone(hermes_api.decisions_classifier("OPENAI_API_KEY")([], "hi", "s"))
            hermes_api.decisions_classifier("VOICE_TOOLS_OPENAI_KEY")([], "hi", "s")
        self.assertEqual(seen, ["sk-voice"])


@unittest.skipIf(ResponsesApiTransport is None, "Hermes runtime not available")
class RegisterTests(unittest.TestCase):
    def test_invalid_settings_leave_hermes_native(self):
        ctx = Context({"mode": "balanced"})
        with self.assertLogs("hermes_smart_router", "WARNING"):
            hermes_smart_router.register(ctx)
        self.assertEqual(ctx.hooks, {})
        self.assertIs(type(get_transport("codex_responses")), ResponsesApiTransport)

    def test_register_installs_transport_and_hooks(self):
        ctx = Context()
        hermes_smart_router.register(ctx)
        self.addCleanup(ctx.unload)
        self.assertEqual(set(ctx.hooks), {"pre_llm_call", "post_api_request", "api_request_error"})
        self.assertEqual(ctx.commands, ["smart-router"])
        self.assertIsNot(type(get_transport("codex_responses")), ResponsesApiTransport)


if __name__ == "__main__":
    unittest.main()
