from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agentsbar.services import _events, hooch_turn_end, notification_details
from agentsbar.state import State


class TurnEndTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = State(Path(temp.name))
        self.addCleanup(self.state.db.close)
        self.store = "vscodium-default"
        self.config = {"providers": {"hooch": {"turn_end_stores": [self.store]}}}
        self.event = dict(event="TurnEnd", sessionId="session", durationMs=41600,
                          lastLine="*-- Review - checks passed*", lastAnswer="truncated")

    @patch("agentsbar.services.notification")
    def test_queued_turns_and_poll(self, notify):
        for now in (99, 100):
            hooch_turn_end(self.state, self.config, self.store, self.event, now)
        self.assertEqual(notify.call_count, 2)
        _, token, row, kind, *_ = notify.call_args.args
        self.assertEqual(kind, "stop")
        self.assertEqual(notification_details(row, self.config), ("Review", "checks passed", 41.6))
        self.state.set("notification_tick", 99)
        row.update(phase="idle", completed_at=100)
        _events(self.state, [(1, token, row, {})], self.config, 101, {})
        self.assertEqual(notify.call_count, 2)
        row.update(phase="waiting", state_since=102)
        _events(self.state, [(0, token, row, {})], self.config, 103, {})
        self.assertEqual(notify.call_args.args[3], "wait")
        row.update(phase="idle", completed_at=104)
        _events(self.state, [(1, token, row, {})], {}, 105, {})
        self.assertEqual(notify.call_count, 4)

    @patch("agentsbar.services.notification")
    def test_disabled_and_wrong_event(self, notify):
        hooch_turn_end(self.state, self.config, "vscode-default", self.event, 100)
        with self.assertRaises(ValueError):
            hooch_turn_end(self.state, self.config, self.store, dict(self.event, event="Stop"), 100)
        notify.assert_not_called()

    @patch("agentsbar.services.spawn")
    @patch("agentsbar.services.channels", side_effect=lambda *args: {"voice"})
    def test_only_final_main_reply_is_spoken_by_default(self, channels, spawn):
        def complete(**fields):
            hooch_turn_end(self.state, self.config, self.store, dict(self.event, isWorker=False) | fields, 100)

        complete(isWorker=True, parentSessionId="parent")
        complete(isWorker=True, parentSessionId=None)
        complete(hasQueuedTurn=True)
        spawn.assert_not_called()
        complete(hasQueuedTurn=False)
        spawn.assert_called_once()
        self.assertIn("checks passed", spawn.call_args.args[0][-1])
        self.config["providers"]["hooch"].update(speak_workers=True, speak_queued_turns=True)
        complete(isWorker=True)
        complete(hasQueuedTurn=True)
        self.assertEqual(spawn.call_count, 3)

    @patch("agentsbar.services.spawn")
    @patch("agentsbar.services.channels", side_effect=lambda *args: {"voice"})
    def test_worker_still_requests_attention(self, channels, spawn):
        from agentsbar.services import notification
        row = dict(key=dict(provider_id="hooch", native_id="job"), is_worker=True)
        for kind in ("stop", "idle"):
            notification(self.state, "token", row, kind, self.config, {}, 100)
        spawn.assert_not_called()
        notification(self.state, "token", row, "wait", self.config, {}, 100)
        spawn.assert_called_once()
