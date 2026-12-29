import asyncio
import importlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
widget = importlib.import_module("hermes-subagent-widget.widget")
routing = importlib.import_module("hermes-subagent-widget.routing")
telegram = importlib.import_module("hermes-subagent-widget.telegram")
supervisor = importlib.import_module("hermes-subagent-supervisor.supervisor")
offline = importlib.import_module("hermes-offline-status")
ui = importlib.import_module("hermes-telegram-generative-ui")


def config(key, default):
    return default


def save(path, data, **kwargs):
    path.write_text(json.dumps(data))


class Routes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        (self.home / "logs").mkdir()
        self.other = self.home / "other"
        self.key = "agent:project:telegram:dm:42"
        self.items = []
        self.native = NS(list_async_delegations=lambda: self.items)
        self.source = NS(chat_type="dm", chat_id="42", user_id="42", thread_id=None, shared_session=False,
                         platform="telegram", profile_route_rejected=False)
        self.entry = NS(origin=self.source, transport_profile="host", session_id="parent")
        self.adapter = NS(_bot=NS(id=88, token="88:sample"), build_source=lambda **kw: self.source)
        self.runner = NS(_running=True, _draining=False, config=NS(multiplex_profiles=True),
                         session_store=NS(lookup_by_session_key=lambda key: self.entry),
                         _restored_source=lambda entry: entry.origin, _session_key_for_source=lambda src: self.key,
                         _resolve_profile_home_for_source=lambda src: self.home,
                         _is_user_authorized_for_source=lambda *a, **k: True,
                         _delivery_adapter_for=lambda src: self.adapter, _intake_adapter_for=lambda src: self.adapter)
        self.env = {"HERMES_SESSION_PLATFORM": "telegram", "HERMES_SESSION_CHAT_ID": "42"}
        self.secrets = {"TELEGRAM_HOME_CHANNEL": "42", "TELEGRAM_BOT_TOKEN": "88:sample"}
        self.bound = None

        @contextmanager
        def bind(home):
            self.bound = home
            try:
                yield
            finally:
                self.bound = None

        def scoped(name):
            self.assertEqual(self.bound, self.home)
            return self.secrets.get(name)

        modules = {"agent.subagents.background": self.native,
                   "agent.subagents": NS(background=self.native),
                   "agent.runtime_scope": NS(bind_profile_scope=bind),
                   "agent.secret_scope": NS(is_multiplex_active=lambda: True, get_secret=scoped),
                   "session_keys": NS(profile_from_session_key=lambda k: k.split(":")[1]),
                   "gateway.run": NS(_gateway_runner_ref=lambda: self.runner),
                   "gateway.config": NS(Platform=NS(TELEGRAM="telegram")),
                   "gateway.session_context": NS(bound_session_key=lambda: self.key, bound_session_env=self.env.get),
                   "gateway.restart_notice": NS(planned_restart_marker_path=lambda: self.home / "restart"),
                   "hermes_constants": NS(hermes_home_key=str, get_hermes_home=lambda: self.home,
                                          get_routing_process_hermes_home=lambda: self.home),
                   "utils.files": NS(atomic_json_write=save)}
        for p in (patch.dict(sys.modules, modules), patch.object(widget.Widget, "titles"),
                  patch.object(supervisor.Supervisor, "estimate"), patch.object(supervisor.Supervisor, "sync_heartbeat")):
            p.start()
            self.addCleanup(p.stop)
        self.cards = widget.Widget(config, self.home)
        self.sup = supervisor.Supervisor(config, lambda key: None, self.home, "project")

    def record(self, did="one", **kw):
        item = dict(profile_home=str(self.home), session_key=self.key, parent_session_id="parent",
                    delegation_id=did, status="running", goals=["sample"], dispatched_at=100)
        item.update(kw)
        self.items.append(item)
        return item

    def test_only_owner_processes_the_shared_registry(self):
        self.record()
        self.record("other", profile_home=str(self.other))
        self.record("missing", profile_home=None)
        self.record("mismatched", session_key="agent:elsewhere:telegram:dm:42")
        self.cards.tick(101)
        self.sup.tick(101)
        self.assertEqual(list(self.cards.units), ["one"])
        self.assertEqual(list(self.sup.tracks), ["one"])
        self.assertEqual(self.sup.snapshot().keys(), {"one"})
        self.assertFalse((self.other / "logs").exists())

    def test_refuse_missing_or_wrong_transport_and_route(self):
        self.assertEqual(routing.destination(self.home, self.key).bot, 88)
        self.assertIsNone(routing.destination(self.other, self.key))
        for obj, attr, value in [(self.entry, "transport_profile", None), (self.source, "chat_type", "group"),
                                 (self.source, "profile_route_rejected", True), (self.source, "user_id", "9"),
                                 (self.runner, "_is_user_authorized_for_source", lambda *a, **k: False),
                                 (self.runner, "_intake_adapter_for", lambda s: None),
                                 (self.adapter, "_bot", None), (self.runner, "_draining", True)]:
            with self.subTest(attr=attr), patch.object(obj, attr, value):
                self.assertIsNone(routing.destination(self.home, self.key))

    @patch.object(telegram.Telegram, "_call", autospec=True)
    def test_one_send_one_pin_then_edits_across_reload(self, call):
        self.record()
        call.side_effect = [{"ok": True, "result": {"chat": {"id": 42}, "message_id": 21, "from": {"id": 88}}},
                            {"ok": True}, {"ok": True}, {"ok": True}]
        self.cards.tick(101)
        self.cards.refresh(101)
        self.cards.refresh(109)
        self.cards.refresh(164)
        fresh = widget.Widget(config, self.home)
        fresh.load()
        fresh.tick(165)
        fresh.refresh(165)
        self.assertEqual([c.args[1] for c in call.call_args_list],
                         ["sendMessage", "pinChatMessage", "editMessageText", "editMessageText"])
        self.assertEqual(call.call_args_list[-1].args[2]["message_id"], 21)

    @patch.object(telegram.Telegram, "_call", autospec=True)
    def test_topic_pins_its_own_card_once(self, call):
        self.key += ":987"
        self.source.thread_id = "987"
        self.record()
        call.return_value = {"ok": True, "result": {"chat": {"id": 42}, "message_thread_id": 987,
                                                   "from": {"id": 88}, "message_id": 3}}
        self.cards.tick(101)
        self.cards.refresh(101)
        args = call.call_args_list[0].args
        self.assertEqual((args[0].target.chat, args[2]["message_thread_id"]), ("42", 987))
        self.assertEqual(call.call_args.args[1], "pinChatMessage")
        self.assertEqual(call.call_args.args[2]["message_id"], 3)
        self.adapter._bot = NS(id=89, token="89:sample")
        self.cards.refresh(180)
        self.assertEqual(call.call_count, 2)

    @patch.object(telegram.Telegram, "_call", autospec=True)
    def test_existing_card_repaired_once_across_restart(self, call):
        self.record()
        self.cards.boards["88:" + self.key] = {"mid": 7}
        call.return_value = {"ok": True}
        for cards, now in [(self.cards, 101), (widget.Widget(config, self.home), 165)]:
            cards.load()
            cards.tick(now)
            cards.refresh(now)
        self.assertEqual([c.args[1] for c in call.call_args_list],
                         ["editMessageText", "pinChatMessage", "editMessageText"])
        self.assertTrue(all(c.args[2]["message_id"] == 7 for c in call.call_args_list))

    @patch.object(telegram.Telegram, "_call", autospec=True)
    def test_ambiguous_send_is_not_replayed(self, call):
        call.return_value = {}
        self.record()
        with self.assertLogs(widget.log, level="WARNING"):
            for now in (101, 182, 203):
                cards = widget.Widget(config, self.home)
                cards.load()
                cards.tick(now)
                cards.refresh(now)
        self.assertEqual(call.call_count, 1)

    @patch.object(telegram.Telegram, "_call", autospec=True)
    def test_no_repin_on_error_or_deletion(self, call):
        self.record()
        self.cards.boards["88:" + self.key] = {"mid": 5}
        self.cards.tick(101)
        call.side_effect = [{}, {"error_code": 400, "description": "message can't be edited"},
                            {"error_code": 400, "description": "Bad Request: message to edit not found"}]
        for now in (101, 165, 226, 290):
            self.cards.refresh(now)
        self.assertEqual([c.args[1] for c in call.call_args_list], ["editMessageText"] * 3)

    @patch.object(telegram.Telegram, "_call", autospec=True)
    def test_explicit_rate_limit_honors_retry_delay(self, call):
        self.record()
        self.cards.tick(101)
        call.side_effect = [{"error_code": 429, "parameters": {"retry_after": 60}},
                            {"ok": True, "result": {"chat": {"id": 42}, "message_id": 21, "from": {"id": 88}}},
                            {"ok": True}]
        with self.assertLogs(widget.log, level="WARNING"):
            self.cards.refresh(101)
        self.cards.refresh(155)
        self.assertEqual(call.call_count, 1)
        self.cards.refresh(166)
        self.assertEqual([c.args[1] for c in call.call_args_list], ["sendMessage", "sendMessage", "pinChatMessage"])

    def test_delivery_receipt_is_scoped_to_transport_and_topic(self):
        import sqlite3
        self.key += ":456"
        self.source.thread_id = "456"
        row = {"key": self.key, "end": 100.0}
        self.cards.history["88:" + self.key] = [row]
        db = sqlite3.connect(self.home / "state.db")
        try:
            db.execute("create table delivery_obligations(session_key,state,platform,chat_id,thread_id,adapter_profile,created_at)")
            for topic, profile, when in (("100", "host", 104), ("456", "other", 106), ("456", "host", 110)):
                db.execute("insert into delivery_obligations values(?,?,?,?,?,?,?)",
                           (self.key, "delivered", "telegram", "42", topic, profile, when))
            db.commit()
        finally:
            db.close()
        self.assertTrue(self.cards.replies(130))
        self.assertEqual(row["reply"], 110)

    def test_foreign_and_legacy_files_ignored(self):
        for state in ({"boards": {"42": {"mid": 101}}, "history": {"42": ["other"]}},
                      {"version": 2, "home": str(self.other), "boards": {"42": {}}, "history": {"42": [{}]}}):
            self.cards.path.write_text(json.dumps(state))
            self.cards.load()
            self.assertFalse(self.cards.history)
            self.assertFalse(self.cards.boards)

    def test_backstop_rechecks_record_owner(self):
        item = self.record()
        track = self.sup.track_from(item, 101)
        self.native._records_lock = self.sup.lock
        self.native._records = {"one": dict(item, _home=str(self.other))}
        self.native._interrupt_records = Mock()
        with patch.object(self.sup, "notify"):
            self.sup.backstop(track, 5000, 4000)
        self.native._interrupt_records.assert_not_called()


    @patch.object(ui, "_api", return_value={"ok": True, "result": {"message_id": 1}})
    def test_ui_uses_the_receiving_bot_and_topic(self, api):
        self.key += ":987"
        self.source.thread_id = self.env["HERMES_SESSION_THREAD_ID"] = "987"
        self.secrets.clear()
        ctx = Mock()
        ui.register(ctx)
        show = ctx.register_tool.call_args.kwargs["handler"]
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "77:wrong"}):
            self.assertTrue(json.loads(show({"html": "<p>Example</p>"}))["ok"])
            self.env["HERMES_SESSION_THREAD_ID"] = "988"
            self.assertFalse(json.loads(show({}))["ok"])
            self.env.clear()
            self.assertFalse(json.loads(show({}))["ok"])
        self.assertEqual(api.call_count, 1)
        token, method, params = api.call_args.args
        self.assertEqual((token, method, params["chat_id"], params["message_thread_id"]),
                         ("88:sample", "sendWidget", "42", 987))

    @patch.object(offline, "_api")
    def test_offline_never_deletes_another_bots_status(self, api):
        state = self.home / "logs/status.json"
        for data in ({}, {"chat": "42", "bot_id": "77"}, {"chat": "41", "bot_id": "88"}):
            save(state, dict(data, mid=15))
            offline._clear(state, "88:sample", "42")
            self.assertFalse(state.exists())
        api.assert_not_called()

    @patch.object(offline, "_api")
    def test_rejected_status_deletion_is_not_retried(self, api):
        state = self.home / "logs/status.json"
        save(state, dict(chat="42", bot_id="88", mid=15))
        api.side_effect = HTTPError("", 400, "", {}, io.BytesIO(b"too old"))
        with self.assertLogs(offline.log, level="WARNING"):
            offline._clear(state, "88:sample", "42")
        offline._clear(state, "88:sample", "42")
        api.assert_called_once_with("88:sample", "deleteMessage", {"chat_id": "42", "message_id": 15})
        self.assertTrue(state.with_suffix(".rejected").exists())

    @patch.object(offline, "_api", return_value={"ok": True, "result": {"message_id": 5}})
    def test_disconnect_uses_registered_profile_once(self, api):
        ctx = NS(get_config=config, register_telegram_handler=Mock())
        offline.register(ctx)
        self.secrets.clear()
        handler = ctx.register_telegram_handler.call_args.args[0]

        async def run():
            adapter = NS(is_connected=True, disconnect=AsyncMock())
            handler(NS(bot=NS(token="77:wrong")), adapter)
            self.assertIsInstance(adapter.disconnect, AsyncMock)
            handler(NS(bot=self.adapter._bot), adapter)
            await adapter.disconnect()
            await adapter.disconnect()

        asyncio.run(run())
        self.assertEqual(api.call_count, 1)
        self.assertEqual(api.call_args.args[:2], ("88:sample", "sendMessage"))
        state = json.loads((self.home / "logs/offline-status.json").read_text())
        self.assertEqual(state, {"mid": 5, "chat": "42", "bot_id": "88"})

    @patch.object(offline, "_api", side_effect=TimeoutError)
    def test_cleanup_retries_are_bounded(self, api):
        save(self.home / "logs/offline-status.json", {"mid": 5, "chat": "42", "bot_id": "88"})
        ctx = NS(get_config=config, register_telegram_handler=Mock())
        offline.register(ctx)

        async def run():
            handler = ctx.register_telegram_handler.call_args.args[0]
            with patch.object(asyncio, "sleep", new_callable=AsyncMock):
                handler(NS(bot=self.adapter._bot), NS(is_connected=True, disconnect=AsyncMock()))
                await asyncio.wait_for(asyncio.gather(*(asyncio.all_tasks() - {asyncio.current_task()})), 2)

        with self.assertLogs(offline.log, level="WARNING"):
            asyncio.run(run())
        self.assertEqual(api.call_count, 3)


if __name__ == "__main__":
    unittest.main()
