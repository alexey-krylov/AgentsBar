"""Provider contract regression tests using only synthetic Claude Code inputs."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest

PROVIDER = Path(__file__).resolve().parents[1] / "providers/claude"
NOW = 1700000000


class ClaudeProviderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.store = self.directory / "Claude profile"
        self.project = self.store / "projects/test"
        self.project.mkdir(parents=True)
        self.config = {"stores": [{"id": "default", "root": str(self.store),
                                   "editor_state_db": str(self.store / "sidebar.db")}]}
        self.cache = self.directory / "cache"

    def wire(self, op="scan", **params):
        request = dict(op=op, config=self.config, now=NOW, since=NOW - 300,
                       cache_dir=str(self.cache), **params)
        proc = subprocess.run([str(PROVIDER / "main.py")], input=json.dumps(request), text=True,
                              capture_output=True, check=True)
        return json.loads(proc.stdout)

    def key(self, sid="a"):
        return {"provider_id": "claude", "store_id": "default", "native_id": sid}

    def transcript(self, sid="a", entry="claude-vscode", events=()):
        path = self.project / (sid + ".jsonl")
        records = [{"type": "user", "cwd": str(self.store), "entrypoint": entry, "message": {"content": "First"}},
                   *events]
        path.write_text("".join(json.dumps(x) + "\n" for x in records))
        os.utime(str(path), (NOW - 60, NOW - 60))
        return path

    def state(self, *rows):
        (self.store / "agent-state.tsv").write_text("".join("\t".join(map(str, row)) + "\n" for row in rows))

    def test_stop_requires_a_real_hook_and_interactive_transcript(self):
        self.transcript("a", events=[{"type":"ai-title","aiTitle":"Generated"}])
        self.transcript("untouched")
        self.transcript("sdk", entry="sdk-cli")
        self.transcript("permission")
        self.state(("a","idle", NOW - 4,"Stop", str(self.store)),
                   ("sdk","idle", NOW - 5,"Stop",""), ("permission","waiting",NOW,"PermissionRequest",""))
        sessions = {s["key"]["native_id"]: s for s in self.wire()["sessions"]}
        self.assertEqual(set(sessions), {"a", "permission"})
        self.assertEqual(sessions["a"]["completed_at"], NOW - 4)
        self.assertEqual(sessions["a"]["title"], "Generated")
        self.assertIn("open", sessions["a"]["actions"])
        self.assertEqual(sessions["permission"]["phase"], "waiting")
        self.assertNotIn("completed_at", sessions["permission"])

    def test_title_priority_append_partial_replacement_and_groups(self):
        db_path = self.store / "sidebar.db"
        conn = sqlite3.connect(str(db_path))
        with conn:
            conn.execute("create table ItemTable(key, value)")
            conn.execute("insert into ItemTable values (?,?)", ("Anthropic.claude-code", json.dumps({
                "sessionGroups:ws": [{"id":"group","name":"Backend","sessionIds":["a"]}], "hiddenSessionIds":["a"]})))
        conn.close()
        path = self.transcript(events=[
            {"type":"ai-title", "aiTitle":"Generated"}, {"type":"custom-title","customTitle":"Manual"},
            {"type":"assistant","message":{"model":"m","content":[{"type":"text","text":"*-- Topic - Done*"}]}}])
        self.state(("a","idle",NOW,"Stop",""))
        initial = self.wire()["sessions"][0]
        self.assertEqual((initial["title"],initial["group"],initial["archived"]), ("Manual","Backend",True))
        self.config["use_session_titles_for_menubar"] = True
        self.assertEqual(self.wire()["sessions"][0]["title"], "Topic")
        self.config["use_session_titles_for_menubar"] = False
        with path.open("a") as log:
            log.write('{"type":"custom-title","customTitle":"')
        self.assertEqual(self.wire()["sessions"][0]["title"], "Manual")
        with path.open("a") as log:
            log.write('Updated"}\n')
        self.assertEqual(self.wire()["sessions"][0]["title"], "Updated")
        self.transcript(events=[{"type":"ai-title","aiTitle":"Replacement"}])
        self.assertEqual(self.wire()["sessions"][0]["title"], "Replacement")

    def test_cli_idle_and_child_rollup_and_stale_work(self):
        self.transcript(entry="cli")
        self.state(("a","idle",NOW-10,"Stop",""))
        row = self.wire()["sessions"][0]
        self.assertIn("resume_terminal", row["actions"])
        self.assertNotIn("open", row["actions"])
        (self.store / "agent-state.subagents.tsv").write_text(f"a\tb\tExplore\tworking\t{NOW-5}\t{NOW-1}\n")
        row = self.wire()["sessions"][0]
        self.assertEqual((row["phase"],row["subagents"]), ("working",1))
        self.assertEqual(row["worker_details"], [dict(title="Explore · b", phase="working")])
        self.assertNotIn("completed_at", row)
        self.assertNotIn("resume_terminal", row["actions"])
        (self.store / "agent-state.subagents.tsv").unlink()
        self.state(("a","working",NOW-120,"PreToolUse",""))
        path = self.project / "a.jsonl"
        os.utime(str(path), (NOW-120,NOW-120))
        self.assertEqual(self.wire()["sessions"][0]["phase"], "unknown")
        self.transcript("a", entry="cli", events=[
            {"type":"assistant","message":{"content":[{"type":"tool_use","id":"tool1"}]}}])
        os.utime(str(path), (NOW-120,NOW-120))
        self.assertEqual(self.wire()["sessions"][0]["phase"], "working")

    def test_expired_bookmark_missing_and_unavailable_store(self):
        self.transcript()
        self.state(("a","idle",NOW-600,"Stop",""))
        self.assertEqual(self.wire()["sessions"], [])
        keys = [self.key(), self.key("absent"), dict(self.key(), store_id="other")]
        self.assertEqual([x["status"] for x in self.wire("lookup",keys=keys)["results"]],
                         ["found","missing","unavailable"])
        self.assertFalse(self.wire("act",key=self.key(),action="erase")["ok"])
        self.project.rename(self.project.with_name("renamed"))
        (self.store / "projects").rename(self.store / "offline")
        self.assertEqual(self.wire("lookup",keys=[self.key()])["results"][0]["status"],"unavailable")

    def test_standalone_hook_merges_once_and_records_children(self):
        settings = self.store / "settings.json"
        settings.write_text('{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"custom-hook"}]}]},"other":1}')
        command = ["/usr/bin/python3", str(PROVIDER / "setup_hook.py"), "--root", str(self.store)]
        subprocess.run(command, check=True, capture_output=True)
        subprocess.run(command, check=True, capture_output=True)
        config = json.loads(settings.read_text())
        self.assertEqual(config["other"], 1)
        self.assertEqual(len(config["hooks"]["Stop"]), 2)
        self.assertNotIn("SessionStart", config["hooks"])
        self.assertEqual(len(list(self.store.glob("settings.json.bak.*"))), 1)
        for kind, extras in (("UserPromptSubmit",{}),("PreToolUse",{"agent_id":"b"}),("Stop",{})):
            subprocess.run(["/usr/bin/python3", str(PROVIDER / "hook.py"), "--root", str(self.store)],
                           input=json.dumps(dict(session_id="a", hook_event_name=kind, cwd=str(self.store), **extras)),
                           check=True, text=True)
        self.assertIn("a\tidle\t", (self.store / "agent-state.tsv").read_text())
        self.assertIn("a\tb\t\tworking", (self.store / "agent-state.subagents.tsv").read_text())

        subprocess.run(command + ["--remove"], check=True, capture_output=True)
        self.assertEqual(json.loads(settings.read_text()), {
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "custom-hook"}]}]}, "other": 1})
        self.assertTrue((self.store / "agent-state.tsv").exists())

    def test_cached_quota_expires_with_its_window(self):
        (self.store / "agent-state.usage").write_text(f"{NOW-60}\t20\t{NOW+60}\t70\t{NOW-5}\n")
        self.assertEqual(len(self.wire()["info"]), 1)
        self.assertIn("5-hour usage 20%", self.wire()["info"][0])

    def test_rich_row_keeps_live_repo_and_hook_transition_time(self):
        repo = self.directory / "owning-repository"
        tree = self.directory / "topic-checkout"
        tree.mkdir()
        gitdir = repo / ".git/worktrees/topic"
        gitdir.mkdir(parents=True)
        (gitdir / "HEAD").write_text("ref: refs/heads/topic\n")
        (tree / ".git").write_text("gitdir: " + str(gitdir) + "\n")
        self.transcript(events=[
            {"type":"assistant","gitBranch":"fallback","message":{"model":"claude-model",
             "usage":{"input_tokens":31,"cache_creation_input_tokens":27,"cache_read_input_tokens":20},
             "content":[{"type":"tool_use","name":"Read","id":"call1","input":{"file_path":"config.py"}}]}}])
        self.state(("a","waiting",NOW-1,"PermissionRequest",str(tree), NOW-10))
        self.config.update(context_window_tokens=100, context_warning_threshold=75)
        row = self.wire()["sessions"][0]
        self.assertEqual((row["project"], row["project_dir"], row["git_branch"], row["is_worktree"]),
                         (repo.name, str(repo), "topic", True))
        self.assertEqual((row["context_used"], row["context_window_tokens"], row["context_warning_threshold"]),
                         (78,100,75))
        self.assertEqual((row["state_duration_sec"], row["state_since"], row["last_tool_use"]),
                         (10,NOW-10,"Read: config.py"))
        self.assertEqual((row["event_kind"], row["notification_owner"], row["folder_action_target"]),
                         ("PermissionRequest","agentsbar","cwd"))
        self.assertTrue({"remind","delete","reveal_project"}.issubset(row["actions"]))
        self.config["notify_summary_marker"] = None
        self.assertNotIn("remind", self.wire()["sessions"][0]["actions"])

    def test_status_line_overrides_store_context_for_its_session_and_model(self):
        self.transcript(events=[{"type": "assistant", "message": {
            "model": "claude-sonnet", "usage": {"input_tokens": 12000}}}])
        self.state(("a", "idle", NOW, "Stop", ""))
        self.config["context_window_tokens"] = 1000000
        payload = {"session_id": "a", "model": {"id": "claude-sonnet"}, "context_window": {
            "context_window_size": 200000, "remaining_percentage": 91,
            "current_usage": {"input_tokens": 18000, "cache_creation_input_tokens": 0,
                              "cache_read_input_tokens": 0}}}
        subprocess.run(["/usr/bin/python3", str(PROVIDER / "statusline.py"), "--root", str(self.store)],
                       input=json.dumps(payload), text=True, check=True)
        row, = self.wire()["sessions"]
        self.assertEqual((row["context_used"], row["context_window_tokens"], row["context_remaining_percent"]),
                         (18000, 200000, 91))
        self.transcript(events=[{"type": "assistant", "message": {
            "model": "claude-opus", "usage": {"input_tokens": 31000}}}])
        row, = self.wire()["sessions"]
        self.assertEqual((row["context_used"], row["context_window_tokens"]), (31000, 1000000))
        self.assertNotIn("context_remaining_percent", row)

    def test_opt_in_native_notifications_install_and_release_ownership(self):
        path = self.store / "settings.json"
        original = {"hooks":{"Stop":[{"hooks":[{"type":"command","command":"my-custom-hook"}]}]}}
        path.write_text(json.dumps(original))
        args = ["/usr/bin/python3", str(PROVIDER / "setup_hook.py"), "--root", str(self.store), "--notifications"]
        for _ in range(2):
            subprocess.run(args, check=True, capture_output=True)
        self.transcript()
        for state,event in (("idle","Stop"),("waiting","PermissionRequest")):
            self.state(("a",state,NOW,event,""))
            self.assertEqual(self.wire()["sessions"][0]["notification_owner"], "legacy")
            count = sum("notify.py" in h["command"] for g in json.loads(path.read_text())["hooks"][event] for h in g["hooks"])
            self.assertEqual(count, 1)
        subprocess.run(args + ["--remove"], check=True, capture_output=True)
        self.assertEqual(json.loads(path.read_text()), original)
        self.assertEqual(self.wire()["sessions"][0]["notification_owner"], "agentsbar")

    def test_remind_speaks_opening_latest_and_localized_hint(self):
        import time
        from unittest.mock import patch
        fake_bin = self.directory / "bin"
        fake_bin.mkdir()
        log = self.directory / "utterances"
        say = fake_bin / "say"
        say.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$TEST_SAY_LOG"\n')
        say.chmod(0o755)
        records = [{"type":"assistant","message":{"content":[{"type":"text","text":"*-- Topic - " + msg + "*"}]}}
                   for msg in ("Opening","Latest")]
        self.transcript(events=records)
        self.state(("a","idle",NOW,"Stop",""))
        self.config.update(remind_recap_after_min=0, language="de", notify_voice="off", notify_say_gap_sec=0)
        with patch.dict(os.environ, PATH=str(fake_bin) + ":" + os.environ["PATH"], TEST_SAY_LOG=str(log)):
            self.assertTrue(self.wire("act",key=self.key(),action="remind")["ok"])
            for _ in range(100):
                if log.exists() and "Latest" in log.read_text():
                    break
                time.sleep(0.02)
            self.assertEqual(log.read_text().splitlines(), ["Opening", "Latest"])
            self.transcript()
            self.assertTrue(self.wire("act",key=self.key(),action="remind")["ok"])
            for _ in range(100):
                if len(log.read_text().splitlines()) >= 3:
                    break
                time.sleep(0.02)
            strings = json.loads((PROVIDER.parents[1] / "agentsbar/locales/de.json").read_text())
            self.assertEqual(log.read_text().splitlines()[-1], strings["remind.no_marker"])

    def test_delete_confirmation_keeps_other_store_and_defaults_to_cancel(self):
        import shutil
        # Run an isolated copy of the dialog script. Replace its native
        # binaries only in this temp fixture; a real dialog is never presented.
        src = PROVIDER / "actions/delete-session.sh"
        action = self.directory / "delete-session.sh"
        prompt = self.directory / "prompt"
        args_log = self.directory / "prompt-arguments"
        prompt.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$TEST_PROMPT_LOG"\nexit "$TEST_DIALOG_STATUS"\n')
        prompt.chmod(0o755)
        action.write_text(src.read_text().replace("/usr/bin/osascript", str(prompt)).replace("/usr/bin/open", "/usr/bin/true"))
        path = self.transcript()
        art = path.with_suffix("")
        art.mkdir()
        (art / "artifact").write_text("fixture")
        self.state(("a","idle",NOW,"Stop",""), ("other","idle",NOW,"Stop",""))
        bm = self.store / "agent-state.bookmarks"
        bm.write_text("a\t1\nother\t1\n")
        foreign = self.directory / "foreign/projects/project/a.jsonl"
        foreign.parent.mkdir(parents=True)
        shutil.copy2(path, foreign)
        env = dict(os.environ, AGENTS_BAR_CLAUDE_ROOT=str(self.store), AGENTS_BAR_TRANSCRIPT=str(path),
                   AGENTS_BAR_SESSION_TITLE="Exact title", TEST_PROMPT_LOG=str(args_log), TEST_DIALOG_STATUS="1")
        subprocess.run(["/bin/bash",str(action),"a"],env=env,capture_output=True,check=True)
        self.assertTrue(path.exists())
        self.assertIn("default button theCancel",args_log.read_text())
        self.assertIn("Exact title",args_log.read_text())
        self.assertIn(str(art),args_log.read_text())
        env["TEST_DIALOG_STATUS"] = "0"
        result = subprocess.run(["/bin/bash",str(action),"a"],env=env,capture_output=True,check=True,text=True)
        self.assertEqual(result.stdout.strip(),"deleted")
        self.assertFalse(path.exists())
        self.assertFalse(art.exists())
        self.assertTrue(foreign.exists())
        self.assertEqual(bm.read_text(),"other\t1\n")
        self.assertTrue((self.store/"agent-state.tsv").read_text().startswith("other\t"))
        env["AGENTS_BAR_TRANSCRIPT"] = str(foreign)
        self.assertNotEqual(subprocess.run(["/bin/bash",str(action),"a"],env=env,capture_output=True).returncode,0)
        self.assertTrue(foreign.exists())

    def test_existing_legacy_native_hook_owns_one_event_and_other_store_is_independent(self):
        home = self.directory / "home"
        root = home / ".claude"
        hooks = root / "hooks"
        hooks.mkdir(parents=True)
        (hooks / "notify-stop.sh").write_text("#!/bin/bash\n")
        stop = {"hooks":[{"type":"command","command":"${HOME}/.claude/hooks/notify-stop.sh"}]}
        (root / "settings.json").write_text(json.dumps({"hooks":{"Stop":[stop]}}))
        env = dict(os.environ, HOME=str(home), AGENTS_BAR_HOME=str(self.directory/"prefs"))
        args = ["/usr/bin/python3", str(PROVIDER / "setup_hook.py"), "--root", str(root),"--notifications"]
        subprocess.run(args, env=env,capture_output=True,check=True)
        settings = json.loads((root/"settings.json").read_text())["hooks"]
        self.assertIn(stop, settings["Stop"])
        self.assertFalse(any("notify.py" in h["command"] for g in settings["Stop"] for h in g["hooks"]))
        self.assertTrue(any("notify.py" in h["command"] for g in settings["PermissionRequest"] for h in g["hooks"]))
        # Directly exercise the wrapper only for an already-owned event: it
        # must not run a chime, GUI or notification helper.
        subprocess.run(["/usr/bin/python3",str(PROVIDER/"notify.py"),"--root",str(root),"--event","Stop"],
                       env=env,input="{}",text=True,check=True,capture_output=True)
        self.assertFalse((self.directory/"prefs/cache").exists())
        subprocess.run(args + ["--remove"],env=env,capture_output=True,check=True)
        self.assertEqual(json.loads((root/"settings.json").read_text()),{"hooks":{"Stop":[stop]}})

    def test_legacy_banner_click_and_batch_acknowledgement(self):
        self.transcript("a")
        self.transcript("b")
        self.transcript("busy")
        self.state(("a","idle",NOW-30,"Stop",""), ("b","idle",NOW-20,"Stop",""),
                   ("busy","working",NOW,"PreToolUse",""))
        clickfile = self.store/"agent-state.clicks"
        clickfile.write_text(f"a\t{NOW-25}\nb\t{NOW-40}\nuntouched\t10\n")
        rows = {s["key"]["native_id"]:s for s in self.wire()["sessions"]}
        self.assertEqual(rows["a"]["acknowledged_at"], NOW-25)
        self.assertNotIn("acknowledged_at", rows["b"])
        self.assertNotIn("acknowledge", rows["b"]["actions"])
        keys = [self.key("b"),self.key("busy"),self.key("no"),dict(self.key("a"),store_id="wrong")]
        response = self.wire("act",action="acknowledge",keys=keys)
        self.assertEqual(response,{"ok":True,"acknowledged":1})
        self.assertEqual(set(clickfile.read_text().splitlines()), {f"b\t{NOW}",f"a\t{NOW-25}","untouched\t10"})
        self.assertEqual(self.wire("lookup",keys=[self.key("b")])["results"][0]["session"]["acknowledged_at"],NOW)

    def test_successful_navigation_records_click_in_selected_store(self):
        # Run the real act handler, intercepting only the final macOS GUI launch.
        self.transcript()
        self.state(("a","idle",NOW-5,"Stop",""))
        self.config.update(editor_scheme="vscodium",multi_workspace=False)
        self.assertEqual(self.wire()["sessions"][0]["display_client"],"VSCodium")
        req = dict(op="act",config=self.config,now=NOW,since=NOW-300,cache_dir=str(self.cache),
                   key=self.key(),action="open")
        driver = """
import json, runpy, subprocess, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(sys.argv[1]).parent))
main = runpy.run_path(sys.argv[1])
with patch('subprocess.run', return_value=subprocess.CompletedProcess([],0)) as launch:
    response = main['act'](json.load(sys.stdin))
    print(json.dumps([response,launch.call_args.args[0]]))
"""
        result = subprocess.run(["/usr/bin/python3","-c",driver,str(PROVIDER/"main.py")],
                                input=json.dumps(req),text=True,capture_output=True,check=True)
        response,command=json.loads(result.stdout)
        self.assertTrue(response["ok"])
        self.assertEqual(command,["/usr/bin/open","vscodium://anthropic.claude-code/open?session=a"])
        self.assertEqual((self.store/"agent-state.clicks").read_text(),f"a\t{NOW}\n")
