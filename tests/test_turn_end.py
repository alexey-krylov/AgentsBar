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
