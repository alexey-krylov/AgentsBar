import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentsbar import services
from agentsbar.menu import group
from agentsbar.protocol import key_token
from agentsbar.state import State
from providers.hooch import hooch


class HoochTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "store"
        self.key = {"provider_id": "hooch", "store_id": "test", "native_id": "session-a"}
        self.request = {"config": {"stores": [{"id": "test", "root": str(self.root), "client": "vscodium"}]},
                        "now": 120, "since": 60, "keys": [self.key], "key": self.key,
                        "cache_dir": str(Path(temp.name) / "cache")}

    def write_meta(self, section, **changes):
        path = self.root / "v2/ws" / section / "sessions/session-a/meta.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"id": "session-a", "schemaVersion": 2, "title": "First chat", "lastActivityAt": "1970-01-01T00:01:30Z"}
        path.write_text(json.dumps(dict(data, **changes)))
        return path

    def live(self, **changes):
        directory = self.root / "agents-bar/v1/windows"
        directory.mkdir(parents=True, exist_ok=True)
        data = {"version": 1, "window_id": "window-one", "observed_at": 109, "expires_at": 140,
                "sessions": [{"id": "session-a", "phase": "waiting", "event_at": 70, "turn_id": "turn-1"}]}
        (directory / "window-one.json").write_text(json.dumps(dict(data, **changes)))

    def test_workspace_group_order_and_missing_layout(self):
        path = self.write_meta("project", groupId="g")
        layout = path.parents[2] / "layout.json"
        layout.write_text(json.dumps(dict(schemaVersion=2, groups=[dict(id="g", name="Design", order=3)])))
        row, = hooch.scan(self.request)["sessions"]
        self.assertEqual((row["group"], row["group_order"], row["group_id"]), ("Design", 3, "project/g"))
        layout.unlink()
        row, = hooch.scan(self.request)["sessions"]
        self.assertNotIn("group", row)

    def test_worker_brings_old_parent_and_legacy_hook_can_resolve_before_scan(self):
        path = self.write_meta("project", delegatedFrom={"by": "parent"})
        parent = path.parents[1] / "parent" / "meta.json"
        parent.parent.mkdir()
        parent.write_text(json.dumps(dict(id="parent", schemaVersion=2, lastActivityAt=1)))
        state = State(self.root.parent / "panel")
        self.addCleanup(state.db.close)
        config = {"providers": {"hooch": dict(self.request["config"], turn_end_stores=["test"])}}
        event = dict(event="TurnEnd", sessionId="session-a", lastLine="done", durationMs=45000)
        with patch.object(services, "channels", return_value={"voice"}), patch.object(services, "spawn") as spawn:
            services.hooch_turn_end(state, config, "test", event, 120)
            spawn.assert_not_called()
        rows = {r["key"]["native_id"]: r for r in hooch.scan(self.request)["sessions"]}
        self.assertEqual(rows["session-a"]["parent_native_id"], "parent")
        self.assertTrue(rows["session-a"]["is_worker"])
        self.assertFalse(rows["parent"]["is_worker"])

    def test_local_chat_follows_move_preserving_key_and_revalidating_reveal(self):
        old = self.write_meta("_chats", chat={"folder": "/tmp/local-chat"}, agent={"name": "Pi", "model": "qwen3"})
        row, = hooch.scan(self.request)["sessions"]
        self.assertEqual((row["key"], row["cwd"], row["model"], row["executor"]), (self.key, "/tmp/local-chat", "qwen3", "Pi"))
        new = self.root / "v2/ws/project/sessions/session-a"
        new.parent.mkdir(parents=True)
        shutil.move(str(old.parent), str(new))
        self.assertIsNone(hooch.lookup(self.request)["results"][0]["session"]["cwd"])
        with patch.object(hooch.subprocess, "run") as opened:
            self.assertTrue(hooch.act(dict(self.request, action="reveal_folder"))["ok"])
            self.assertEqual(opened.call_args[0][0], ["/usr/bin/open", str(new)])

    def test_disk_only_run_before_first_reply_and_stable_completion(self):
        self.write_meta("project", activeRunStartedAt=118, lastOutcome=None)
        row, = hooch.scan(self.request)["sessions"]
        self.assertEqual((row["phase"], row["state_since"]), ("working", 118))
        stale, = hooch.scan(dict(self.request, now=2000))["sessions"]
        self.assertEqual(stale["phase"], "unknown")
        path = self.write_meta("project", activeRunStartedAt=None, lastOutcome="completed", lastActivityAt=160)
        wire = path.with_name("transcript.json")
        transcript = {"sessionId": "session-a", "messages": [{"kind": "user", "id": "u"},
                      {"kind": "assistant", "id": "a1", "finish": "stop"}]}
        wire.write_text(json.dumps(transcript))
        end, = hooch.scan(dict(self.request, now=161))["sessions"]
        self.assertEqual((end["phase"], end["turn_id"], end["completed_at"]), ("idle", "a1", 160))
        self.write_meta("project", activeRunStartedAt=None, lastOutcome="completed", lastActivityAt=180)
        wire.write_text(json.dumps(transcript, indent=2))
        again, = hooch.scan(dict(self.request, now=181))["sessions"]
        self.assertEqual(again["completed_at"], 160)
        transcript["messages"].append({"kind": "user", "id": "u2"})
        wire.write_text(json.dumps(transcript))
        newer, = hooch.scan(dict(self.request, now=182))["sessions"]
        self.assertNotIn("completed_at", newer)

    def test_disk_only_completion_speaks_once_after_first_reply(self):
        state = State(self.root.parent / "panel")
        self.addCleanup(state.db.close)
        config = {"providers": {"claude": {"enabled": False}}, "notify_phrases": ["Done"],
                  "notify_threshold_sec": 30, "fresh_sec": 3600, "ack_sec": 3600}
        def tick(now):
            row, = hooch.scan(dict(self.request, now=now))["sessions"]
            rank = group(row, {}, now, config)
            services._events(state, [(rank, key_token(row["key"]), row, {})], config, now, {})
            return row["phase"]

        path = self.write_meta("project", activeRunStartedAt=100, lastOutcome=None)
        with patch.object(services, "channels", return_value={"voice"}), patch.object(services, "spawn") as spawn:
            self.assertEqual(tick(101), "working")
            spawn.assert_not_called()
            self.write_meta("project", activeRunStartedAt=None, lastOutcome="completed", lastActivityAt=131)
            path.with_name("transcript.json").write_text(json.dumps({"sessionId": "session-a", "messages": [
                {"kind": "user", "id": "u", "createdAt": "1970-01-01T00:01:40.700Z"},
                {"kind": "assistant", "id": "a", "finish": "stop", "blocks": [
                    {"type": "text", "text": "*-- Review - Checked the project*"},
                    {"type": "text", "parentCallId": "nested", "text": "*-- Worker - still running*"}]}]}))
            self.assertEqual(tick(132), "idle")
            tick(137)
            spawn.assert_called_once()
            args = spawn.call_args.args[0]
            self.assertEqual(Path(args[1]).name, "speak-notification.sh")
            self.assertEqual(args[-1], "Done. [[slnc 100]] Checked the project")

    def test_old_header_no_model_and_completed_outcome_is_not_timed(self):
        self.write_meta("_none", lastOutcome="completed", rootUri="file:///tmp/my%20folder", archived={"reason":"manual"})
        row, = hooch.scan(self.request)["sessions"]
        self.assertTrue(row["archived"])
        self.assertIsNone(row["model"])
        self.assertEqual(row["phase"], "unknown")
        self.assertEqual(row["cwd"], "/tmp/my folder")
        self.assertNotIn("completed_at", row)
        self.assertEqual(row["actions"], ["reveal_folder"])
        self.assertEqual(hooch.scan(dict(self.request, since=110))["sessions"], [])
        self.assertEqual(hooch.lookup(self.request)["results"][0]["status"], "found")

    def test_older_project_session_uses_first_workspace_folder(self):
        path = self.write_meta("project")
        workspace = path.parents[2] / "workspace.json"
        workspace.write_text(json.dumps({"schemaVersion": 1, "folders": ["/tmp/project", "/tmp/extra"]}))
        self.assertEqual(hooch.scan(self.request)["sessions"][0]["cwd"], "/tmp/project")

    def test_waiting_and_expiration_after_crash(self):
        self.write_meta("project", activeRunStartedAt="1970-01-01T00:01:00Z", worktree={"folder": "/tmp/tree"}, folders={"working": "/tmp/folder"})
        self.live()
        row, = hooch.scan(dict(self.request, since=119))["sessions"]
        self.assertEqual((row["phase"], row["cwd"]), ("waiting", "/tmp/tree"))
        self.assertEqual(row["turn_id"], "turn-1")
        self.assertTrue("open" not in row["actions"])
        expired, = hooch.scan(dict(self.request, now=140))["sessions"]
        self.assertEqual(expired["phase"], "unknown")
        self.assertFalse(hooch.act(dict(self.request, action="open", now=140))["ok"])

    def test_exact_editor_route_preserves_window_and_rechecks_lease(self):
        self.write_meta("project")
        uri = "vscodium://hooch-code.hooch-code/session/window-one?windowId=2"
        self.live(open_uri=uri)
        self.assertEqual(hooch.scan(self.request)["sessions"][0]["actions"][0], "open")
        with patch.object(hooch.subprocess, "run") as opened:
            self.assertTrue(hooch.act(dict(self.request, action="open"))["ok"])
            self.assertEqual(opened.call_args[0][0], ["/usr/bin/open", uri + "&session=session-a"])
            self.assertFalse(hooch.act(dict(self.request, now=141, action="open"))["ok"])
            self.assertEqual(opened.call_count, 1)
        self.live(open_uri="https://example.org/session/window-one")
        self.assertEqual(hooch.scan(self.request)["sessions"][0]["actions"], ["reveal_folder"])

    def test_reachable_session_with_no_live_observation_keeps_metadata_phase(self):
        self.write_meta("project", activeRunStartedAt=65)
        uri = "vscodium://hooch-code.hooch-code/session/window-one?windowId=2"
        self.live(open_uri=uri, sessions=[{"id": "session-a", "phase": None, "event_at": 60}])
        row, = hooch.scan(self.request)["sessions"]
        self.assertEqual((row["phase"], row["actions"]), ("unknown", ["open", "reveal_folder"]))

    def test_stable_completion_only_from_live_event(self):
        self.write_meta("project", lastOutcome="completed")
        self.live(sessions=[{"id": "session-a", "phase": "idle", "event_at": 102, "completed_at": 101}])
        row, = hooch.scan(dict(self.request, now=120))["sessions"]
        self.assertEqual(row["completed_at"], 101)
        self.assertEqual(hooch.scan(dict(self.request, now=125))["sessions"][0]["completed_at"], 101)

    def test_unavailable_store_and_invalid_file_distinct_from_missing(self):
        status = lambda: hooch.lookup(self.request)["results"][0]["status"]
        self.assertEqual(status(), "unavailable")
        path = self.write_meta("work")
        path.write_text('{broken')
        self.assertTrue(hooch.scan(self.request)["partial"])
        self.assertEqual(status(), "unavailable")
        path.unlink()
        self.assertEqual(status(), "unavailable")
        path.parent.rmdir()
        self.assertEqual(status(), "missing")

    def test_files_next_to_sessions_do_not_make_the_store_incomplete(self):
        self.write_meta("project")
        sessions = self.root / "v2/ws/project/sessions"
        (sessions / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
        (sessions / "notes.txt").write_text("not a session")
        result = hooch.scan(self.request)
        self.assertFalse(result["partial"])
        self.assertEqual([row["key"] for row in result["sessions"]], [self.key])
        self.assertEqual(hooch.lookup(self.request)["results"][0]["status"], "found")

    def test_cached_header_invalidated_by_atomic_replacement(self):
        path = self.write_meta("work")
        self.assertEqual(hooch.scan(self.request)["sessions"][0]["title"], "First chat")
        new = path.with_suffix(".new")
        new.write_text(path.read_text().replace("First chat", "Next title"))
        new.replace(path)
        self.assertEqual(hooch.scan(self.request)["sessions"][0]["title"], "Next title")

    def test_duplicate_identity_and_foreign_key(self):
        self.write_meta("a")
        self.write_meta("b")
        self.assertEqual(hooch.lookup(self.request)["results"][0]["status"], "unavailable")
        bad = dict(self.key, native_id="../outside")
        self.assertFalse(hooch.act(dict(self.request, key=bad, action="reveal_folder"))["ok"])


if __name__ == "__main__":
    unittest.main()
