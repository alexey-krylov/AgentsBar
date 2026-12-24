from pathlib import Path
import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from providers.codex import hook
from providers.codex import provider as codex


FIRST = "00000000-0000-4000-8000-000000000001"
SECOND = "00000000-0000-4000-8000-000000000002"
THIRD = "00000000-0000-4000-8000-000000000003"


def row(kind, when, **payload):
    return json.dumps(dict(type=kind, timestamp=when, payload=payload)).encode() + b"\n"


def event(name, when, turn="one"):
    return row("event_msg", when, type=name, turn_id=turn)


class CodexTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "Codex's store"
        self.folder = self.root / "sessions/2026/11/24"
        self.folder.mkdir(parents=True)
        self.store = {"id": "example", "root": str(self.root)}
        self.req = dict(now=1000, since=800, config={"stores": [self.store]},
                        cache_dir=str(self.base / "cache"))
        self.key = dict(provider_id="codex", store_id="example", native_id=FIRST)

    def file(self, native=FIRST, source="vscode", **values):
        path = self.folder / ("rollout-2026-11-24T07-30-00-" + native + ".jsonl")
        path.write_bytes(row("session_meta", 950, id=native, source=source,
                             cwd=str(self.base), **values))
        return path

    def append(self, path, *data):
        with path.open("ab") as f:
            f.writelines(data)

    def sessions(self):
        return codex.scan(self.req)["sessions"]

    def test_sources_title_merge_and_subagents(self):
        self.file()
        self.file(SECOND, source="cli")
        self.file(THIRD, source={"subagent": {"thread_spawn": {}}})
        (self.root / "session_index.jsonl").write_text(
            json.dumps(dict(id=FIRST, thread_name="Old")) + "\n"
            + json.dumps(dict(id=FIRST, thread_name="New")) + "\n")
        sessions = self.sessions()
        self.assertEqual(2, len(sessions))
        self.assertEqual({"vscode", "terminal"}, {s["client"] for s in sessions})
        self.assertEqual("New", next(s for s in sessions if s["client"] == "vscode")["title"])
        self.assertEqual({None}, {s.get("display_client") for s in sessions})
        self.store["editor_scheme"] = "vscodium"
        clients = {s["client"]: s.get("display_client") for s in self.sessions()}
        self.assertEqual({"vscode": "VSCodium", "terminal": None}, clients)

    def test_spawned_workers_roll_up_only_to_their_owning_chat(self):
        self.file()
        for native, parent in ((SECOND, FIRST), (THIRD, SECOND)):
            path = self.file(native, source={"subagent": {"thread_spawn": {
                "parent_thread_id": parent, "agent_nickname": "Reviewer"}}})
            self.append(path, event("task_started", 970))
        for _ in range(2):
            main, = self.sessions()
            self.assertEqual(main["worker_details"], [dict(title="Reviewer", phase="working")] * 2)

    def test_context_and_tool_metadata(self):
        path = self.file()
        self.append(path, event("task_started", 950),
                    row("response_item", 951, type="function_call", name="read_file", arguments="{}"),
                    row("event_msg", 952, type="token_count", info={
                        "model_context_window": 200000,
                        "total_token_usage": {"total_tokens": 2400000},
                        "last_token_usage": {"total_tokens": 42000},
                    }))
        item, = self.sessions()
        self.assertEqual((item["context_used"], item["context_window_tokens"]), (42000, 200000))
        self.assertEqual(item["state_since"], 950)
        self.assertEqual(item["last_tool_use"], "read_file")

    def test_turn_scoping_interrupt_stale_and_language(self):
        p = self.file()
        self.append(p, event("task_started", 951), event("task_complete", 952, "stale"),
                    row("turn_context", 952, model="local-model"),
                    row("event_msg", 953, type="user_message", message="Fix rendering\nsecond line"))
        s = self.sessions()[0]
        self.assertEqual(("working", "local-model", "Fix rendering"),
                         (s["phase"], s["model"], s["title"]))
        self.req["now"] = 1800
        self.assertEqual("unknown", self.sessions()[0]["phase"])
        self.append(p, event("turn_aborted", 1801))
        s = self.sessions()[0]
        self.assertEqual(("idle", None), (s["phase"], s["completed_at"]))

    def test_complete_partial_append_file_replacement_and_title_rewrite(self):
        p = self.file()
        end = event("task_complete", 997)
        self.append(p, event("task_started", 950), end[:-3])
        self.assertEqual("working", self.sessions()[0]["phase"])
        self.append(p, end[-3:])
        self.assertEqual(997, self.sessions()[0]["completed_at"])
        replacement = p.with_suffix(".new")
        replacement.write_bytes(row("session_meta", 999, id=FIRST, source="cli", cwd=str(self.base)))
        replacement.replace(p)
        self.assertEqual("unknown", self.sessions()[0]["phase"])
        (self.root / "session_index.jsonl").write_text(json.dumps(dict(id=FIRST, thread_name="A")) + "\n")
        self.assertEqual("A",self.sessions()[0]["title"])
        (self.root / "session_index.jsonl").unlink()
        self.assertEqual(FIRST[:8],self.sessions()[0]["title"])

    def test_inherited_parent_history_and_service_fork(self):
        p = self.file(forked_from_id=SECOND)
        self.append(p, row("session_meta", 700, id=SECOND, source="cli", cwd="/foreign"),
                    event("task_started", 950), event("task_complete", 990))
        child = self.file(THIRD, source={"subagent": {}}, forked_from_id=FIRST)
        self.append(child, p.read_bytes())
        s, = self.sessions()
        self.assertEqual(("unknown", None, "vscode", str(self.base)),
                         (s["phase"], s["completed_at"], s["client"], s["cwd"]))

    def test_archived_bookmark_and_missing_unavailable(self):
        p = self.file()
        archived = self.root / "archived_sessions"
        archived.mkdir()
        p.rename(archived/p.name)
        result = codex.lookup(dict(self.req, keys=[self.key]))["results"][0]
        self.assertTrue(result["session"]["archived"])
        self.assertEqual("found",result["status"])
        (archived/p.name).unlink()
        self.assertEqual("missing",codex.lookup(dict(self.req, keys=[self.key]))["results"][0]["status"])
        self.store["root"] += "-disconnected"
        self.assertEqual("unavailable",codex.lookup(dict(self.req, keys=[self.key]))["results"][0]["status"])

    def test_editor_and_terminal_actions(self):
        p = self.file()
        request = dict(self.req, key=self.key, action="open")
        with patch.object(subprocess, "run") as run:
            self.assertFalse(codex.act(request)["ok"])
            self.store["editor_scheme"] = "vscodium"
            self.assertTrue(codex.act(request)["ok"])
            self.assertEqual(["/bin/bash", str(codex.RAISE_AND_OPEN),
                              "vscodium://openai.chatgpt/local/" + FIRST,
                              str(self.base), "/Applications/VSCodium.app"], run.call_args.args[0])
            self.store["editor_open_with"] = "codex_sessions"
            self.assertTrue(codex.act(request)["ok"])
            self.assertEqual("vscodium://alexey-local.codex-session-manager/open/" + FIRST,
                             run.call_args.args[0][2])
            self.assertTrue(codex.RAISE_AND_OPEN.is_file())
            self.assertFalse(codex.act(dict(request, key=dict(self.key, native_id="../auth.json")))["ok"])
            self.file(source="cli")
            self.append(p, event("task_started", 950))
            resume = dict(request, action="resume_terminal")
            self.assertFalse(codex.act(resume)["ok"])
            self.store["codex_bin"] = "/usr/bin/true"
            self.append(p, event("task_complete", 951))
            self.assertTrue(codex.act(resume)["ok"])
            args = run.call_args.args[0]
            self.assertIn("do script (item 1 of argv)", args)
            self.assertTrue(args[-1].endswith("/usr/bin/true resume " + FIRST))
            self.assertIn("'\"'\"'", args[-1])
            self.assertFalse(codex.act(dict(request,action="raise_terminal"))["ok"])

    def test_optional_hook_ignores_auxiliary_and_out_of_order_events(self):
        path = self.file(forked_from_id=SECOND)
        folder = self.base / "observations"
        self.store["hook_dir"] = str(folder)
        payload = dict(transcript_path=str(path), session_id="distinct-runtime-id", turn_id="latest")
        hook.write_event(folder, dict(payload, hook_event_name="UserPromptSubmit"), 970)
        hook.write_event(folder, dict(payload, hook_event_name="Stop", turn_id="older"), 975)
        hook.write_event(folder, dict(payload, hook_event_name="PermissionRequest"), 980)
        hook.write_event(folder, dict(payload, hook_event_name="Stop", agent_id="child"), 985)
        self.assertEqual("working",self.sessions()[0]["phase"])
        hook.write_event(folder, dict(payload, hook_event_name="Stop"), 990)
        self.assertEqual(990,self.sessions()[0]["completed_at"])
        self.assertEqual("hook", self.sessions()[0]["evidence"])
        hook.write_event(folder, dict(payload, hook_event_name="SessionEnd"), 995)
        self.assertEqual(990, self.sessions()[0]["completed_at"])

    def test_hook_can_surface_an_old_rollout(self):
        path = self.file(forked_from_id=SECOND)
        os.utime(path, (100, 100))
        folder = self.base / "observations"
        self.store["hook_dir"] = str(folder)
        payload = dict(transcript_path=str(path), hook_event_name="UserPromptSubmit", turn_id="latest")
        hook.write_event(folder, payload, 995)
        self.assertEqual("working", self.sessions()[0]["phase"])

    def test_account_quota_uses_newest_report_per_bucket_across_sessions(self):
        a = self.file()
        b = self.file(SECOND, "cli")
        def sample(path, when, used, reset, *, bucket="codex", secondary=None):
            limits = dict(limit_id=bucket, primary=dict(used_percent=used, window_minutes=300, resets_at=reset),
                          secondary=secondary)
            self.append(path, row("event_msg", when, type="token_count", rate_limits=limits))
        weekly = dict(used_percent=20, window_minutes=10080, resets_at=5000)
        sample(a, 980, 10, 2000, secondary=weekly)
        sample(b, 980.5, 47.9, 1200)
        sample(a, 985, 22, 1500, bucket="separate-plan", secondary=weekly)
        sample(b, 990, 101, 1500)  # reject malformed reading
        quota = codex.scan(self.req)["quota"]
        self.assertEqual([("codex","primary",47),("separate-plan","primary",22),("separate-plan","secondary",20)],
                         [(q["limit_id"],q["label"],q["used_percent"]) for q in quota])
        self.assertTrue(all(q["store_id"] == "example" for q in quota))
        self.req["now"] = 1300
        # The older thread's longer-lived stale window cannot resurrect after the newest resets.
        self.assertEqual({"separate-plan"}, {q["limit_id"] for q in codex.scan(self.req)["quota"]})
        self.req["now"] = 6000
        self.assertEqual([], codex.scan(self.req)["quota"])

    def test_multi_megabyte_history_cold_budget_warm_scan_reads_no_rollout(self):
        p = self.file()
        one = row("response_item", 980, type="message", content="x"*8192)
        with p.open("ab") as f:
            for _ in range(1600):
                f.write(one)
            f.write(event("task_started", 980) + event("task_complete", 990))
        first = codex.scan(self.req)
        self.assertTrue(first["partial"])
        self.assertEqual("unknown", first["sessions"][0]["phase"])
        for _ in range(5):
            result = codex.scan(self.req)
            if not result["partial"]:
                break
        self.assertFalse(result["partial"])
        self.assertEqual(990, result["sessions"][0]["completed_at"])
        with patch.object(Path, "open", side_effect=AssertionError("warm scan reread history")):
            self.assertEqual(990,self.sessions()[0]["completed_at"])
