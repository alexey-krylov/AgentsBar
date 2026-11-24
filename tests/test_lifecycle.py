"""Lifecycle CLI integration tests with temporary profiles and a stub Claude CLI."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/agents-bar"


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.app = self.home / "app"
        self.plugins = self.home / "plugins"
        self.link = self.plugins / "agents-bar.5s.py"
        self.default = self.home / ".claude"
        self.other = self.home / "other profile"
        self.app.mkdir()
        self.plugins.mkdir()
        (self.home / "Applications/SwiftBar.app").mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(self.home), AGENTS_BAR_HOME=str(self.app),
                        SWIFTBAR_PLUGINS_DIR=str(self.plugins), CODEX_HOME=str(self.home/".codex"),
                        CLAUDE_CONFIG_DIR=str(self.default), XDG_CONFIG_HOME=str(self.home/".config"))
        self.env.pop("CLAUDE_AGENTS_BAR_CONFIG", None)
        self.options = {"providers":{"claude":{"stores":[
            {"id":"default","root":str(self.default)}, {"id":"second","root":str(self.other)}]}}}
        self.configure()

    def configure(self):
        (self.app / "config.json").write_text(json.dumps(self.options))

    def cli(self, *args, expected=0):
        proc = subprocess.run([str(CLI), *args], env=self.env, text=True, capture_output=True)
        self.assertEqual(proc.returncode,expected,proc.stdout+"\n"+proc.stderr)
        return proc.stdout + proc.stderr

    def test_setup_twice_preserves_legacy_and_teardown_handles_disabled_profiles(self):
        legacy = self.default / "hooks/agent-state.sh"
        legacy.parent.mkdir(parents=True)
        legacy.write_text("#!/bin/bash\n")
        settings = self.default / "settings.json"
        original = {"other":1,"hooks":{"Stop":[{"hooks":[
            {"type":"command","command":"${HOME}/.claude/hooks/agent-state.sh idle"},
            {"type":"command","command":"external-notifier"}]}]}}
        settings.write_text(json.dumps(original))
        external_link = self.plugins / "claude-agents.5s.py"
        external_link.write_text("another application")
        self.cli("setup","--no-refresh","--notifications")
        self.assertEqual(self.link.resolve(),ROOT/"agents-bar.5s.py")
        before = settings.read_bytes()
        self.assertIn(b"notify.py",before)
        self.assertTrue((self.other/"settings.json").exists())
        self.cli("setup","--no-refresh","--notifications")
        self.assertEqual(before,settings.read_bytes())
        self.assertEqual(len(list(self.default.glob("settings.json.bak.*"))),1)
        (self.app/"state.sqlite3").write_text("preserved")
        self.options["providers"]["claude"]={"enabled":False}
        self.configure()
        self.cli("teardown","--no-refresh")
        self.cli("teardown","--no-refresh")
        self.assertEqual(json.loads(settings.read_text()),original)
        self.assertEqual(json.loads((self.other/"settings.json").read_text())["hooks"],{})
        self.assertTrue(legacy.exists())
        self.assertFalse(self.link.is_symlink())
        self.assertEqual(external_link.read_text(),"another application")
        self.assertEqual((self.app/"state.sqlite3").read_text(),"preserved")

    def test_setup_and_teardown_preserve_linked_settings(self):
        target = self.home / "dotfiles" / "claude.json"
        target.parent.mkdir()
        target.write_text('{"language":"ru","hooks":{}}')
        self.default.mkdir()
        settings = self.default / "settings.json"
        settings.symlink_to(target)
        self.cli("setup", "--no-refresh")
        self.assertTrue(settings.is_symlink())
        self.assertIn("Stop", json.loads(target.read_bytes())["hooks"])
        self.assertEqual(len(list(target.parent.glob("claude.json.bak.*"))), 1)
        self.cli("teardown", "--no-refresh")
        self.assertTrue(settings.is_symlink())
        self.assertEqual(json.loads(target.read_bytes()), {"language": "ru", "hooks": {}})

    def test_foreign_link_or_invalid_later_store_leaves_earlier_profile_intact(self):
        foreign = self.home/"foreign"
        foreign.write_text("do not replace")
        self.link.symlink_to(foreign)
        self.cli("setup","--no-refresh",expected=1)
        self.cli("teardown","--no-refresh",expected=1)
        self.assertEqual(self.link.resolve(),foreign)
        self.assertFalse(self.default.exists())
        self.link.unlink()
        self.other.mkdir()
        (self.other/"settings.json").write_text("broken")
        self.cli("setup","--no-refresh",expected=1)
        self.assertFalse(self.default.exists())
        self.assertFalse(self.link.is_symlink())

    def test_version_help_and_provider_diagnostics(self):
        self.assertIn("agents-bar",self.cli("--version"))
        self.assertIn("doctor",self.cli("help"))
        self.cli("setup","--no-refresh")
        summary = self.cli("doctor")
        for provider in ("Claude Code","Codex","Hooch Code","Claude hooks (second)"):
            self.assertIn("[ok] "+provider+":",summary)
        self.options["providers"]["codex"]={"enabled":False}
        self.configure()
        self.assertNotIn("] Codex:",self.cli("doctor"))
        self.link.unlink()
        self.assertIn("missing link",self.cli("doctor",expected=1))

    def test_usage_uses_selected_profile_and_trusted_control_request_only(self):
        self.other.mkdir()
        bindir = self.home/"bin"
        bindir.mkdir()
        cli = bindir/"claude"
        cli.write_text("""#!/usr/bin/python3
import json,os,pathlib,sys
req=json.load(sys.stdin)
assert req['request']['subtype']=='get_usage'
pathlib.Path(os.environ['CLAUDE_CONFIG_DIR'],'requested').write_text('yes')
print(json.dumps({'type':'control_response','response':{'subtype':'success','response':{
'rate_limits':{'five_hour':{'utilization':24.3,'resets_at':'2030-01-01T00:00:00Z'}}}}}))
""")
        cli.chmod(0o755)
        self.env["PATH"]=str(bindir)+":"+self.env["PATH"]
        self.assertIn("five_used",self.cli("usage","--store","second"))
        self.assertTrue((self.other/"requested").is_file())
        self.assertFalse(self.default.exists())
        self.assertEqual((self.other/"agent-state.usage").read_text().strip().split("\t")[1],"24")
        (self.other/"requested").unlink()
        self.options["providers"]["claude"]["stores"][1]["usage_monitor"]="off"
        self.configure()
        self.assertIn("disabled",self.cli("usage","--store","second",expected=1))
        self.assertFalse((self.other/"requested").exists())

    def test_doctor_checks_explicit_external_source_without_mutating_its_profile(self):
        provider = self.home/"external"
        provider.mkdir()
        manifest = {"api_version":1,"id":"fixture","name":"Custom provider","icon":"O","short_name":"CP","executable":"run"}
        (provider/"provider.json").write_text(json.dumps(manifest))
        exe = provider/"run"
        exe.write_text('#!/usr/bin/python3\nimport json,sys\nassert json.load(sys.stdin)["op"]=="scan"\n'
                       'print(json.dumps({"sessions":[],"partial":True,"error":"Profile temporarily unavailable"}))\n')
        exe.chmod(0o755)
        self.options["extra_providers"]=[str(provider)]
        self.configure()
        self.cli("setup","--no-refresh")
        self.assertIn("[error] Custom provider: Profile temporarily unavailable",self.cli("doctor",expected=1))
        self.cli("teardown","--no-refresh")
        self.assertEqual(sorted(p.name for p in provider.iterdir()),["provider.json","run"])
