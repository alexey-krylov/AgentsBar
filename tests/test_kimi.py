import json
import os
from pathlib import Path
import tempfile
import unittest

from providers.kimi import kimi


class KimiTests(unittest.TestCase):
    def test_editor_ownership_lifecycle_and_saved_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            request = dict(config={"root": tmp}, now=100, since=0, op="scan")
            folder = root / "sessions/work/session_1"
            folder.mkdir(parents=True)
            state = dict(id=folder.name, title="Review", updatedAt=90000, custom={})
            path = folder / "state.json"
            path.write_text(json.dumps(state))
            self.assertEqual(kimi.scan(request)["sessions"], [])
            state["custom"]["vscode_legacy_approval"] = {"yolo": False, "afk": False}
            path.write_text(json.dumps(state))
            lock = root / "locks/sessions/session_1.lock"
            lock.parent.mkdir(parents=True)
            wire = folder / "agents/main/wire.jsonl"
            wire.parent.mkdir(parents=True)
            wire.write_text(json.dumps(dict(type="interaction.request", id="p", time=91000)))
            for owner, expected in (("kimi_code_cli", []), ("kimi_code_vscode", ["waiting"])):
                lock.write_text(json.dumps(dict(pid=os.getpid(), clientIdentity=owner)))
                self.assertEqual([r["phase"] for r in kimi.scan(request)["sessions"]], expected)
            lock.unlink()
            self.assertEqual(kimi.scan(request)["sessions"][0]["phase"], "unknown")
            wire.write_text(json.dumps(dict(type="turn.ended", reason="completed", time=99000)))
            os.utime(wire, (99, 99))
            row = kimi.scan(request)["sessions"][0]
            self.assertEqual(row["completed_at"], 99)
            request["since"] = 100
            self.assertEqual(kimi.scan(request)["sessions"], [])
            self.assertEqual(kimi.lookup(dict(request, op="lookup", keys=[row["key"]]))["results"][0]["status"], "found")


class KimiUsageTests(unittest.TestCase):
    def test_daily_tokens_include_cached_input_and_filter_event_time(self):
        from providers.kimi.usage import tokens
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wire = root / "agents/main/wire.jsonl"
            wire.parent.mkdir(parents=True)
            data = dict(type="usage.record", usage={"inputOther": 12, "inputCacheRead": 5, "inputCacheCreation": 2, "output": 4})
            wire.write_text("\n".join([json.dumps(dict(data, time=99000)), '{"usage.record":',
                                       json.dumps(dict(data, time=100000)), json.dumps(dict(data, time=201000))]))
            counts, partial = tokens({"session": ({}, root)}, 100, 200)
            self.assertTrue(partial)
            self.assertEqual(counts, {"prompt": 19, "output": 4, "cache_read": 5})

    def test_account_windows_accept_calendar_month_and_drop_expired_values(self):
        from providers.kimi.usage import windows
        from agentsbar.collect import valid_quota
        active = {"usedRatio": 0.375, "resetAt": "2026-12-01T00:00:00Z"}
        rows = windows({"usages": {"monthTotal": active, "limit5h": active,
                                   "limit7d": dict(active, resetAt="1970-01-01T00:00:00Z")}}, 100)
        self.assertEqual([r["window_minutes"] for r in rows], [300, 0])
        self.assertTrue(all(valid_quota(row, 100) and row["used_percent"] == 38 for row in rows))
