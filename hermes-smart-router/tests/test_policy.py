import unittest

from support import ASTRA, LUNA, SOL, fake_price
from hermes_smart_router.policy import CacheMark, Stats, choose

NOW = 10_000.0
TTL = 300.0
TIER_MODELS = {"light": LUNA, "standard": SOL, "heavy": ASTRA}


def decide(prompt_tokens, candidates=(LUNA, SOL, ASTRA), cache=None, **stats):
    return choose(TIER_MODELS, candidates, prompt_tokens=prompt_tokens, now=NOW, cache=cache or {},
                  stats=Stats(**stats), ttl=TTL, price=fake_price)


class PolicyTests(unittest.TestCase):
    def test_cold_start_prefers_cheapest_capable_tier(self):
        light_choice = decide(5_000, (LUNA, SOL, ASTRA))
        self.assertEqual(light_choice.model, LUNA)
        self.assertLess(light_choice.costs[LUNA], light_choice.costs[SOL])
        self.assertLess(light_choice.costs[SOL], light_choice.costs[ASTRA])

        std_choice = decide(5_000, (SOL, ASTRA))
        self.assertEqual(std_choice.model, SOL)
        self.assertLess(std_choice.costs[SOL], std_choice.costs[ASTRA])

    def test_responsive_user_can_leave_warm_heavy_cache(self):
        # Astra's cache will still be warm when a heavy turn comes back, so leaving it is free.
        choice = decide(150_000, (LUNA, SOL, ASTRA), {ASTRA: CacheMark(150_000, NOW - 30)},
                        gap_s=60, turn_s=20, p_light=0.2, p_standard=0.3, p_heavy=0.5)
        self.assertEqual(choice.model, LUNA)

    def test_stays_on_astra_when_leaving_would_let_a_large_cache_expire(self):
        choice = decide(150_000, (LUNA, SOL, ASTRA), {ASTRA: CacheMark(150_000, NOW - 250)},
                        gap_s=60, turn_s=20, p_light=0.2, p_standard=0.3, p_heavy=0.5)
        self.assertEqual(choice.model, ASTRA)
        self.assertIn("cache warm", choice.reason)

    def test_stays_on_sol_when_standard_cache_would_expire_in_standard_session(self):
        choice = decide(150_000, (LUNA, SOL, ASTRA), {SOL: CacheMark(150_000, NOW - 250)},
                        gap_s=60, turn_s=20, p_light=0.2, p_standard=0.75, p_heavy=0.05)
        self.assertEqual(choice.model, SOL)
        self.assertIn("cache warm", choice.reason)

    def test_small_context_never_worth_protecting(self):
        choice = decide(3_000, (LUNA, SOL, ASTRA), {ASTRA: CacheMark(3_000, NOW - 250)},
                        gap_s=60, turn_s=20, p_light=0.05, p_standard=0.05, p_heavy=0.9)
        self.assertEqual(choice.model, LUNA)

    def test_cache_that_expires_anyway_is_not_protected(self):
        choice = decide(150_000, (LUNA, SOL, ASTRA), {ASTRA: CacheMark(150_000, NOW - 250)},
                        gap_s=900, turn_s=20, p_light=0.2, p_standard=0.3, p_heavy=0.5)
        self.assertEqual(choice.model, LUNA)

    def test_rarely_heavy_session_leaves_heavy_model(self):
        choice = decide(150_000, (LUNA, SOL, ASTRA), {ASTRA: CacheMark(150_000, NOW - 250)},
                        gap_s=60, turn_s=20, p_light=0.95, p_standard=0.04, p_heavy=0.01)
        self.assertEqual(choice.model, LUNA)

    def test_expired_mark_is_cold(self):
        stay = decide(150_000, (LUNA, SOL, ASTRA), {ASTRA: CacheMark(150_000, NOW - 400)},
                      gap_s=60, turn_s=20, p_light=0.2, p_standard=0.3, p_heavy=0.5)
        self.assertEqual(stay.model, LUNA)

    def test_unknown_pricing_falls_back_to_smallest_candidate(self):
        choice = choose({"light": LUNA, "standard": "unpriced", "heavy": "unpriced"}, (LUNA, "unpriced"),
                        prompt_tokens=1000, now=NOW, cache={}, stats=Stats(), ttl=TTL, price=fake_price)
        self.assertEqual((choice.model, choice.reason), (LUNA, "pricing unavailable"))

    def test_tool_loops_multiply_the_per_call_price_gap(self):
        one = decide(150_000, (LUNA, SOL, ASTRA), {ASTRA: CacheMark(150_000, NOW - 250)},
                     gap_s=60, turn_s=20, p_light=0.2, p_standard=0.3, p_heavy=0.5)
        many = decide(150_000, (LUNA, SOL, ASTRA), {ASTRA: CacheMark(150_000, NOW - 250)},
                      gap_s=60, turn_s=20, p_light=0.2, p_standard=0.3, p_heavy=0.5, calls_per_turn=30)
        self.assertEqual(one.model, ASTRA)
        self.assertEqual(many.model, LUNA)

    def test_token_efficient_model_prices_with_measured_output(self):
        # If Astra's measured output is dramatically lower than Sol's on small context, Astra can win on cost.
        choice = decide(1_000, (SOL, ASTRA), output_tokens={SOL: 8000.0, ASTRA: 500.0},
                        p_light=0.0, p_standard=1.0, p_heavy=0.0)
        self.assertEqual(choice.model, ASTRA)


class StatsTests(unittest.TestCase):
    def test_moving_averages(self):
        stats = Stats()
        stats.observe_tier("heavy")
        self.assertAlmostEqual(stats.p_heavy, 0.6 * 0.20 + 0.4 * 1.0)
        self.assertAlmostEqual(sum(stats.tier_probs().values()), 1.0)
        stats.close_turn(turn_s=10, gap_s=-5, calls=3)
        self.assertAlmostEqual(stats.turn_s, 16)
        self.assertAlmostEqual(stats.gap_s, 36)
        self.assertAlmostEqual(stats.calls_per_turn, 1.8)
        stats.close_turn(turn_s=10, gap_s=0, calls=0)
        self.assertAlmostEqual(stats.calls_per_turn, 1.8)
        stats.observe_output(LUNA, 500)
        self.assertEqual(stats.expected_output(LUNA), 1100)
        self.assertEqual(stats.expected_output(SOL), 1500)


if __name__ == "__main__":
    unittest.main()
