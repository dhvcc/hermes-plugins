import unittest

import support  # noqa: F401
from hermes_smart_router.settings import Settings


def load(**values):
    return Settings.load(lambda key, default: values.get(key, default))


class SettingsTests(unittest.TestCase):
    def test_defaults(self):
        settings = load()
        self.assertEqual(settings, Settings())
        self.assertEqual(settings.cost_basis, "codex_credits")
        self.assertEqual(settings.models, ("gpt-6-luna", "gpt-6.1-terra", "gpt-6.3-astra"))
        self.assertEqual((settings.light_effort, settings.standard_effort, settings.heavy_effort), ("high", "high", "low"))

    def test_overrides(self):
        settings = load(
            mode="shadow", cost_basis="api", api_key_env="LITELLM_MASTER_KEY",
            decisions_url="http://127.0.0.1:4000/openai_passthrough/v1/decisions",
            standard_model="gpt-6.2-sol", heavy_effort="inherit",
            skip_platforms=["cron", "telegram"], cache_ttl_seconds=600, light_effort="medium",
        )
        self.assertEqual(
            (settings.mode, settings.cost_basis, settings.api_key_env, settings.standard_model, settings.heavy_effort,
             settings.skip_platforms, settings.cache_ttl_seconds, settings.light_effort),
            ("shadow", "api", "LITELLM_MASTER_KEY", "gpt-6.2-sol", "inherit", ("cron", "telegram"), 600.0, "medium"),
        )

    def test_two_model_collapse_is_allowed(self):
        settings = load(light_model="gpt-6-luna", standard_model="gpt-6.2-sol", heavy_model="gpt-6.2-sol")
        self.assertEqual(settings.models, ("gpt-6-luna", "gpt-6.2-sol", "gpt-6.2-sol"))

    def test_invalid_values_raise(self):
        cases = [
            dict(mode="balanced"),
            dict(cost_basis="tokens"),
            dict(api_key_env="bad key!"),
            dict(decisions_url="ftp://example.com/decisions"),
            dict(light_effort="ultra"),
            dict(standard_effort="inherit"),
            dict(heavy_effort="ultra"),
            dict(skip_platforms="cron"),
            dict(skip_platforms=[1]),
            dict(cache_ttl_seconds=True),
            dict(cache_ttl_seconds=-1),
            dict(heavy_model=""),
            dict(light_model="gpt-6.2-sol", standard_model="gpt-6.2-sol", heavy_model="gpt-6.2-sol"),
        ]
        for values in cases:
            with self.subTest(values=values), self.assertRaises(ValueError):
                load(**values)


if __name__ == "__main__":
    unittest.main()
