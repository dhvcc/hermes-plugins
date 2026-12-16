import unittest

from support import ASTRA, LUNA, SOL, TERRA, Clock, fake_classify, fake_context_window, fake_price
from hermes_smart_router import router as router_module
from hermes_smart_router.router import Router
from hermes_smart_router.settings import Settings

HELLO = [{"role": "user", "content": "hi"}]
MID = TERRA


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.models = frozenset({LUNA, MID, SOL, ASTRA, LUNA + "-900k", MID + "-900k", SOL + "-900k", ASTRA + "-900k"})
        self.tokens = 1_000
        self.router = self.make()

    def make(self, classify=fake_classify, **settings):
        return Router(
            Settings(**settings), classify=classify, price=fake_price, catalog=lambda: self.models,
            estimate_tokens=lambda messages, tools: self.tokens,
            clamp_effort=lambda model, effort: effort,
            context_window=fake_context_window, clock=self.clock,
        )

    def turn(self, prompt="What is 2+2?", turn_id="t1", sid="s", model=MID, **extra):
        self.router.on_turn(session_id=sid, turn_id=turn_id, user_message=prompt, model=model, platform="cli",
                            **extra)

    def plan(self, model=MID, messages=HELLO, sid="s", effort="xhigh", **params):
        base = dict(provider="openai-codex", is_codex_backend=True, session_id=sid,
                    reasoning_config={"effort": effort, "enabled": True})
        return self.router.plan(model, messages, None, dict(base, **params))

    def succeed(self, model, prompt_tokens, sid="s", turn_id="t1", output=500):
        self.router.on_api_success(session_id=sid, turn_id=turn_id, model=MID, response_model=model,
                                   usage={"prompt_tokens": prompt_tokens, "output_tokens": output})

    def test_three_tier_routing_from_mid_base(self):
        self.turn("What is 2+2?", turn_id="t1")
        self.assertEqual(self.plan(), (LUNA, {"effort": "high", "enabled": True}))

        self.turn("Explain why the sky is blue", turn_id="t2")
        self.assertEqual(self.plan(), (MID, {"effort": "high", "enabled": True}))

        self.turn("Refactor the billing module", turn_id="t3")
        self.assertEqual(self.plan(), (ASTRA, {"effort": "low", "enabled": True}))

    def test_heavy_effort_inherit_uses_user_effort(self):
        self.router = self.make(heavy_effort="inherit")
        self.turn("Refactor the billing module", model=MID)
        self.assertEqual(self.plan(model=MID, effort="max"), (ASTRA, {"effort": "max", "enabled": True}))

    def test_heavy_turn_on_astra_base_with_same_effort_is_native(self):
        self.turn("Refactor the billing module", model=ASTRA)
        self.assertIsNone(self.plan(model=ASTRA, effort="low"))
        self.assertEqual(self.plan(model=ASTRA, effort="xhigh"), (ASTRA, {"effort": "low", "enabled": True}))

    def test_standard_effort_capped_by_user_effort(self):
        self.router = self.make(standard_effort="high")
        self.turn("Explain why grass is green", model=ASTRA, turn_id="t1")
        self.assertEqual(self.plan(model=ASTRA, effort="low"), (MID, {"effort": "low", "enabled": True}))
        # When native request already matches (MID, low), router leaves it native (None).
        self.turn("Explain why grass is green", model=MID, turn_id="t2")
        self.assertIsNone(self.plan(model=MID, effort="low"))

    def test_decision_is_pinned_for_the_whole_turn(self):
        self.turn()
        first = self.plan()
        self.tokens = 500_000
        self.assertEqual(self.plan(messages=HELLO * 50), first)
        self.turn("Refactor the billing module", turn_id="t2")
        # 500k tokens exceeds Astra's 272k context window, so heavy stays on 500k Terra at user effort (native).
        self.assertIsNone(self.plan())

    def test_context_window_guard_prevents_overflow_to_smaller_model(self):
        self.tokens = 300_000
        self.turn("What is 2+2?", model=MID)
        # 300k > 0.9 * 272k for Luna and Astra, so Terra (500k) handles it at light effort.
        self.assertEqual(self.plan(model=MID), (MID, {"effort": "high", "enabled": True}))

    def test_multimodal_images_stay_routable_while_audio_stays_native(self):
        self.turn("Check the portal screenshot")
        img_history = [{"role": "user", "content": [
            {"type": "text", "text": "Look"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
        ]}]
        self.assertEqual(self.plan(messages=img_history), (MID, {"effort": "high", "enabled": True}))
        audio_history = [{"role": "user", "content": [{"type": "input_audio", "data": "abc"}]}]
        self.assertIsNone(self.plan(messages=audio_history))

    def test_repeated_pre_llm_call_for_same_turn_is_ignored(self):
        self.turn()
        self.plan()
        self.turn("Refactor everything")
        self.assertEqual(self.plan()[0], LUNA)

    def test_shadow_mode_never_changes_requests(self):
        self.router = self.make(mode="shadow")
        self.turn()
        with self.assertLogs("hermes_smart_router", "INFO") as logs:
            self.assertIsNone(self.plan())
        self.assertIn("[shadow]", logs.output[0])
        self.assertIsNone(self.plan())

    def test_untracked_sessions_stay_native(self):
        self.assertIsNone(self.plan())
        self.router.on_turn(session_id="s", turn_id="t1", user_message="hi", model=SOL, platform="cron")
        self.assertIsNone(self.plan())
        self.router.on_turn(session_id="s", turn_id="t1", user_message="hi", model=SOL, platform="cli",
                            parent_session_id="parent")
        self.assertIsNone(self.plan())
        self.router.on_turn(session_id="s", turn_id="t1", user_message="hi", model="gpt-5.4", platform="cli")
        self.assertIsNone(self.plan())

    def test_ineligible_requests_stay_native(self):
        self.turn()
        cases = [dict(provider="openai"), dict(is_codex_backend=False), dict(request_overrides={"x": 1}),
                 dict(context_management=[{"type": "custom_state"}]),
                 dict(reasoning_config={"effort": "xhigh", "enabled": False})]
        for params in cases:
            with self.subTest(params=params):
                self.assertIsNone(self.plan(**params))
        # Automatic compaction threshold is routable as long as no compaction item exists in history.
        self.assertEqual(
            self.plan(context_management=[{"type": "compaction", "compact_threshold": 366808}]),
            (LUNA, {"effort": "high", "enabled": True}),
        )
        messages = [
            [{"role": "assistant", "content": "x", "codex_reasoning_items": [{"type": "compaction"}]}],
            ["not a dict"],
        ]
        for history in messages:
            with self.subTest(history=history):
                self.assertIsNone(self.plan(messages=history))
        self.assertIsNone(self.plan(model="gpt-5.4"))

    def test_error_on_routed_call_returns_rest_of_turn_to_hermes(self):
        self.turn()
        self.assertEqual(self.plan()[0], LUNA)
        self.router.on_api_error(session_id="s", model=MID, status_code=500, error={"message": "boom"},
                                 request={"model": LUNA})
        self.assertIsNone(self.plan())
        self.turn(turn_id="t2")
        self.assertEqual(self.plan()[0], LUNA)

    def test_unavailable_astra_degrades_heavy_to_mid_at_user_effort(self):
        self.models = frozenset({LUNA, MID})
        self.turn("Refactor the billing module", model=MID)
        # Degrades to Terra at user's xhigh effort -> matches native Terra/xhigh -> returns None!
        self.assertIsNone(self.plan(model=MID, effort="xhigh"))
        # From Luna base, escalates to Terra at user's effort.
        self.turn("Refactor the billing module", model=LUNA, turn_id="t2")
        self.assertEqual(self.plan(model=LUNA, effort="high"), (MID, {"effort": "high", "enabled": True}))

    def test_unavailable_model_is_parked_then_retried(self):
        self.turn()
        self.plan()
        with self.assertLogs("hermes_smart_router", "WARNING"):
            self.router.on_api_error(session_id="s", model=MID, status_code=404,
                                     error={"message": "model not found"})
        self.turn(turn_id="t2")
        self.assertEqual(self.plan(), (MID, {"effort": "high", "enabled": True}))
        self.clock.now += router_module.UNAVAILABLE_BLOCK_S + 1
        self.turn(turn_id="t3")
        self.assertEqual(self.plan()[0], LUNA)

    def test_exhausted_model_is_parked(self):
        self.turn("Refactor the billing module")
        self.assertEqual(self.plan()[0], ASTRA)
        with self.assertLogs("hermes_smart_router", "WARNING"):
            self.router.on_api_error(session_id="s", model=MID, status_code=429,
                                     error={"message": "model exhausted"})
        self.turn("Refactor again", turn_id="t2")
        # Astra parked -> degrades to Terra at user effort (native).
        self.assertIsNone(self.plan())
        self.clock.now += router_module.EXHAUSTED_BLOCK_S + 1
        self.turn("Refactor third", turn_id="t3")
        self.assertEqual(self.plan()[0], ASTRA)

    def test_native_and_fallback_errors_do_not_park_models(self):
        self.turn("Refactor the billing module", model=ASTRA)
        self.plan(model=ASTRA, effort="low")
        self.router.on_api_error(session_id="s", model=ASTRA, status_code=404, error={"message": "model not found"})
        self.turn(turn_id="t2")
        self.plan()
        self.router.on_api_error(session_id="s", model=MID, status_code=404, error={"message": "gone"},
                                 request={"model": "deepseek/deepseek-v4.1-flash"})
        self.assertEqual(self.plan()[0], LUNA)
        self.turn(turn_id="t3")
        self.assertEqual(self.plan()[0], LUNA)

    def test_success_records_cache_under_served_model(self):
        self.turn()
        self.plan()
        self.succeed("gpt-6-luna-2026-09-22", 12_000)
        self.succeed("deepseek-v4.1-flash", 99_000)
        session = self.router._sessions["s"]
        self.assertEqual(session.cache[LUNA].prefix_tokens, 12_000)
        self.assertNotIn(MID, session.cache)
        self.assertEqual(session.calls, 1)

    def test_shadow_attributes_cache_to_the_native_model(self):
        self.router = self.make(mode="shadow")
        self.turn()
        self.plan()
        self.router.on_api_success(session_id="s", turn_id="t1", model=MID, response_model=None,
                                   usage={"prompt_tokens": 7_000})
        self.assertEqual(self.router._sessions["s"].cache[MID].prefix_tokens, 7_000)

    def test_turn_statistics_feed_the_next_decision(self):
        self.turn()
        self.plan()
        self.clock.now += 30
        self.succeed(LUNA, 2_000)
        self.clock.now += 100
        self.turn(turn_id="t2")
        stats = self.router._sessions["s"].stats
        self.assertAlmostEqual(stats.turn_s, 0.6 * 20 + 0.4 * 30)
        self.assertAlmostEqual(stats.gap_s, 0.6 * 60 + 0.4 * 100)

    def test_large_warm_heavy_cache_is_protected(self):
        self.tokens = 150_000
        for i in range(4):
            self.turn("Refactor the billing module", turn_id=f"h{i}")
            self.assertEqual(self.plan()[0], ASTRA)
            self.succeed(ASTRA, 150_000, turn_id=f"h{i}")
            self.clock.now += 20
        self.clock.now += 230
        self.turn("Thanks!", turn_id="light")
        self.assertEqual(self.plan(), (ASTRA, {"effort": "high", "enabled": True}))

    def test_hooks_never_raise(self):
        self.turn()
        self.plan()
        self.assertIsNone(self.router.on_api_success(session_id="s", turn_id="t1", response_model=LUNA,
                                                     usage={"prompt_tokens": "lots"}))
        self.assertIsNone(self.router.on_turn(session_id="s", turn_id="t9", user_message=object(), model=SOL,
                                              platform="cli"))
        self.assertIsNone(self.router.on_api_error(session_id="s", status_code=404, error="not a dict"))

    def test_state_survives_turns_and_is_evicted_by_capacity_and_idleness(self):
        self.turn()
        self.plan()
        self.succeed(LUNA, 5_000)
        self.turn(turn_id="t2")
        self.assertIn(LUNA, self.router._sessions["s"].cache)
        for i in range(router_module.MAX_SESSIONS + 5):
            self.turn(sid=f"s{i}")
        self.assertEqual(len(self.router._sessions), router_module.MAX_SESSIONS)
        self.assertNotIn("s0", self.router._sessions)
        self.turn(sid="s5")
        self.clock.now += router_module.SESSION_IDLE_S + 1
        self.turn(sid="fresh")
        self.assertEqual(list(self.router._sessions), ["fresh"])

    def test_classifier_gets_history_message_and_session(self):
        seen = []
        self.router = self.make(classify=lambda *args: seen.append(args) or ("light", 0.0))
        self.router.on_turn(session_id="s", turn_id="t1", user_message="ok", model=MID, platform="cli",
                            conversation_history=[{"role": "user", "content": "plan"}])
        self.assertEqual(seen, [([{"role": "user", "content": "plan"}], "ok", "s")])

    def test_turn_without_classification_stays_native(self):
        for answer in (None, ("expert", 0.9)):
            self.router = self.make(classify=lambda *args, answer=answer: answer)
            self.turn()
            self.assertIsNone(self.plan())

    def test_classifier_failure_keeps_hermes_native_for_a_while(self):
        calls = []

        def classify(*args):
            calls.append(1)
            raise TimeoutError

        self.router = self.make(classify=classify)
        with self.assertLogs("hermes_smart_router", "WARNING"):
            self.turn()
        self.assertIsNone(self.plan())
        self.turn(turn_id="t2")
        self.assertEqual(len(calls), 1)
        self.router._classify = fake_classify
        self.turn(turn_id="t3")
        self.assertIsNone(self.plan())
        self.clock.now += router_module.CLASSIFIER_COOLDOWN_S + 1
        self.turn(turn_id="t4")
        self.assertEqual(self.plan()[0], LUNA)

    def test_rejected_key_turns_routing_off_until_restart(self):
        class Rejected(Exception):
            code = 401

        def classify(*args):
            raise Rejected

        self.router = self.make(classify=classify)
        with self.assertLogs("hermes_smart_router", "WARNING"):
            self.turn()
        self.assertIsNone(self.router._classify)
        self.clock.now += router_module.CLASSIFIER_COOLDOWN_S + 1
        self.turn(turn_id="t2")
        self.assertIsNone(self.plan())

    def test_long_context_variant_routes_within_its_own_group(self):
        self.turn(model=MID + "-900k")
        self.assertEqual(self.plan(model=MID + "-900k")[0], LUNA + "-900k")
        self.assertIsNone(self.plan(model=MID))
        self.router.on_api_success(session_id="s", turn_id="t1", model=MID + "-900k", response_model=LUNA,
                                   usage={"prompt_tokens": 400_000})
        self.assertEqual(self.router._sessions["s"].cache[LUNA + "-900k"].prefix_tokens, 400_000)
        self.router.on_api_error(session_id="s", model=MID + "-900k", status_code=500, error={}, request={"model": LUNA})
        self.assertIsNone(self.plan(model=MID + "-900k"))

    def test_abandon_turn(self):
        self.turn()
        self.plan()
        self.router.abandon_turn("s")
        self.assertIsNone(self.plan())


if __name__ == "__main__":
    unittest.main()
