import importlib
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
plugin = importlib.import_module("telegram-cron-topics")


@dataclass
class Config:
    platforms: dict


class CronTopics(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent
        self.home = root
        self.worker = root / "profiles" / "project"
        self.target = dict(platform="telegram", chat_id="42", thread_id="987")
        self.route = NS(enabled=True, name="alerts", profile="project", bot_profile="team", **self.target)
        self.adapter = NS(_bot=object(), build_source=lambda **kw: NS(
            profile_route_rejected=False, shared_session=False, **kw))
        self.runner = NS(
            _running=True, _draining=False, config=NS(multiplex_profiles=True, profile_routes=[self.route]),
            _profile_adapters={"team": {"telegram": self.adapter}},
            _resolve_profile_home_for_source=lambda src: self.worker,
            _is_user_authorized_for_source=Mock(return_value=True))
        self.match = Mock(return_value=self.route)
        self.delivery = NS(
            _prepare_target_delivery=Mock(side_effect=lambda job, target, **kw: NS(
                runtime_adapter=kw["adapters"]["telegram"], thread_id=target["thread_id"],
                notify_delivery=True, job=job, run_session_id=None)),
            _live_route_metadata=Mock(), _deliver_standalone=Mock(),
            _note_target_error=lambda job, error, errors: errors.append(error))
        self.originals = vars(self.delivery).copy()
        modules = {
            "cron": NS(scheduler_delivery=self.delivery),
            "gateway.config": NS(Platform=NS(TELEGRAM="telegram"), PlatformConfig=NS),
            "gateway.run": NS(_gateway_runner_ref=lambda: self.runner),
            "gateway.profile_routing": NS(match_profile_route=self.match),
            "hermes_constants": NS(get_hermes_home=lambda: self.home),
        }
        scope = patch.dict(sys.modules, modules)
        scope.start()
        self.addCleanup(scope.stop)
        self.errors = []
        with patch.object(sys, "argv", ["test"]):
            plugin.register(NS(get_config=lambda key, default: {"project": "alerts"},
                               on_unload=self.addCleanup))
        self.home = self.worker

    def prepare(self, **changes):
        return self.delivery._prepare_target_delivery(
            {"id": "job"}, dict(self.target, **changes), adapters={"telegram": "worker-bot"},
            config=Config({}), delivery_errors=self.errors)

    def test_text_and_media_use_the_same_private_topic(self):
        result = self.prepare()
        self.assertIs(result.runtime_adapter, self.adapter)
        self.match.assert_called_once_with([self.route], "telegram", chat_id="42", thread_id="987",
                                           user_id="42", adapter_profile="team")
        topic, text, media = self.delivery._live_route_metadata(result)
        self.assertEqual(topic, "987")
        for fields in (text, media):
            self.assertEqual(fields["thread_id"], topic)
            self.assertTrue(fields["telegram_dm_topic_created_for_send"])
        self.assertFalse(self.delivery._deliver_standalone(result, "", [], [], self.errors))
        self.assertTrue(self.errors)
        self.originals["_deliver_standalone"].assert_not_called()

    def test_wrong_or_missing_destination(self):
        for change in (dict(chat_id="43"), dict(thread_id="123"), dict(thread_id=None)):
            with self.subTest(change=change):
                self.assertIsNone(self.prepare(**change))
        self.originals["_prepare_target_delivery"].assert_not_called()

    def test_unavailable_or_unauthorized_route(self):
        for obj, attr, value in (
            (self.runner, "_draining", True), (self.runner, "_profile_adapters", {}),
            (self.runner.config, "profile_routes", [self.route, self.route]),
            (self.match, "return_value", None),
            (self.runner._is_user_authorized_for_source, "return_value", False),
            (self.runner, "_resolve_profile_home_for_source", lambda src: self.worker.parent),
        ):
            with self.subTest(attr=attr), patch.object(obj, attr, value):
                self.assertIsNone(self.prepare())
        self.originals["_prepare_target_delivery"].assert_not_called()

    def test_unmapped_deliveries_and_unload(self):
        self.assertEqual(self.prepare(platform="other").runtime_adapter, "worker-bot")
        self.home = self.worker.parent / "other"
        result = self.prepare()
        self.assertEqual(result.runtime_adapter, "worker-bot")
        self.delivery._live_route_metadata(result)
        self.originals["_live_route_metadata"].assert_called_once_with(result)
        self.doCleanups()
        self.assertEqual(vars(self.delivery), self.originals)


if __name__ == "__main__":
    unittest.main()
