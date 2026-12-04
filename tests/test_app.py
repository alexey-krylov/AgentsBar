import json
import os
import re
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import unittest

from agentsbar.app import DEFAULTS
from agentsbar.menu import group
from agentsbar.protocol import key_token


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = """#!/usr/bin/python3
import json, sys, time
from pathlib import Path
r = json.load(sys.stdin)
c = r["config"]
key = {"provider_id": c["owner"], "store_id": "default", "native_id": "same"}
row = {"key":key, "title":c["title"], "phase":"waiting", "last_activity_at":r["now"], "actions":["open"]}
row.update(c.get("extra", {}))
op = r["op"]
if op == "scan":
    time.sleep(c.get("delay", 0))
    out = {"sessions":[] if c.get("old") else [row]}
elif op == "lookup":
    out = {"results":[{"key":key,"status":"found","session":row}]}
elif op == "act":
    out = {"ok": r["key"] == key and r["action"] == "open"}
    Path(r["cache_dir"], "clicked").write_text(str(out["ok"]))
print(json.dumps(out))
"""


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.config = dict(language="en", menubar_icon="Agents Bar", notify_on_wait=False, notify_on_stop=False, providers={p: {"enabled": False} for p in ("claude", "codex", "hooch", "kimi")},
                           extra_providers=[])
        for owner, title in (("one", "Build"), ("two", "Review\n---\nInjected | shell=/tmp/bad")):
            folder = self.home / owner
            folder.mkdir()
            exe = folder / "read"
            exe.write_text(FIXTURE)
            exe.chmod(0o755)
            (folder / "provider.json").write_text(json.dumps(dict(api_version=1, id=owner, name=owner.title(),
                                                                 icon=owner[0], short_name=owner, executable="read")))
            self.config["providers"][owner] = dict(owner=owner, title=title)
            self.config["extra_providers"].append(str(folder))
        self.env = dict(os.environ, AGENTS_BAR_HOME=str(self.home))
        self.token = key_token({"provider_id":"one", "store_id":"default", "native_id":"same"})

    def invoke(self, *args, ok=True):
        (self.home / "config.json").write_text(json.dumps(self.config))
        result = subprocess.run([str(ROOT / "agents-bar.5s.py"), *args], env=self.env,
                                capture_output=True, text=True, timeout=7)
        self.assertEqual(result.returncode, 0 if ok else 1, result.stderr)
        return re.sub(r"\033\[[0-9;]*m", "", result.stdout)

    def test_keys_actions_and_swiftbar_escaping(self):
        output = self.invoke()
        self.assertEqual(output.splitlines()[0], "Agents Bar 🟡2")
        self.assertNotIn("\nInjected", output)
        self.assertNotIn("| shell=/tmp/bad", output)
        self.invoke("act", "tag-green", self.token)
        self.invoke("act", "provider-open", self.token)
        self.assertEqual(sum("ⓖ" in line and "Build" in line for line in self.invoke().splitlines()), 1)
        self.assertTrue((self.home / "cache/one/clicked").is_file())
        self.assertFalse((self.home / "cache/two/clicked").exists())
        self.invoke("act", "provider-delete", self.token, ok=False)
        self.assertIn("Last action", self.invoke())

    def test_stale_sources_bookmark_and_restore(self):
        self.invoke()
        self.invoke("act", "pin", self.token)
        self.config["providers"]["one"]["old"] = True
        menu = self.invoke()
        self.assertEqual(menu.splitlines()[0], "Agents Bar 🟡1")
        self.assertIn("Bookmarks |", menu)
        self.assertRegex(menu, r"--Build [^\n]* badge=\"o\"")
        self.config["providers"]["one"]["delay"] = 2
        self.config["provider_timeout"] = 0.4
        menu = self.invoke()
        self.assertEqual(menu.splitlines()[0], "Agents Bar 🟡1")
        self.assertIn("Source unavailable", menu)
        self.config["providers"]["one"]["enabled"] = False
        self.assertIn("Source disabled", self.invoke())
        self.config["providers"]["one"].update(enabled=True, delay=0)
        self.assertRegex(self.invoke(), r"--Build [^\n]* badge=\"o\"")
        self.invoke("act", "show_provider")
        menu = self.invoke()
        self.assertNotIn("badge=", menu)
        self.assertRegex(menu, r"Show provider \| [^\n]*checked=false")
        self.invoke("act", "show_provider")
        self.assertRegex(self.invoke(), r"--Build [^\n]* badge=\"o\"")

    def test_malformed_snapshot_does_not_break_other_sources(self):
        self.config["providers"]["one"]["extra"] = {"cwd": ["invalid"]}
        output = self.invoke()
        self.assertEqual(output.splitlines()[0], "Agents Bar 🟡1")
        self.assertIn("Invalid session record", output)

    def test_explicit_backend_ownership_and_bulk_actions(self):
        self.config["providers"]["one"]["extra"] = {
            "group": "Build tools", "backend_keys": [{"provider_id":"two", "store_id":"default", "native_id":"same"}]
        }
        self.assertEqual(self.invoke().splitlines()[0], "Agents Bar 🟡1")
        self.invoke("act", "ack-all")
        with sqlite3.connect(self.home / "state.sqlite3") as db:
            self.assertEqual(db.execute("SELECT token FROM marks WHERE ack>0").fetchall(), [])
        self.config["providers"]["one"]["extra"].update(phase="idle", completed_at=int(time.time()))
        self.assertIn("🟢1", self.invoke().splitlines()[0])
        self.invoke("act", "ack-all")
        self.assertIn("🔵1", self.invoke().splitlines()[0])
        self.invoke("act", "grouping-submenu")
        self.assertIn("· Build tools |", self.invoke())

    def test_import_is_idempotent(self):
        path = self.home / "legacy"
        path.mkdir()
        (path / "agent-state.tags").write_text("same\tpurple\n")
        (path / "agent-state.dismiss").write_text("12345\n")
        args = ("import-claude", "--root", str(path))
        self.invoke(*args)
        token = key_token(dict(provider_id="claude", store_id="default", native_id="same"))
        self.invoke("act", "tag-green", token)
        self.invoke(*args)
        with sqlite3.connect(self.home / "state.sqlite3") as db:
            self.assertEqual(db.execute("SELECT tag FROM marks WHERE token=?", (token,)).fetchone()[0], "green")
            self.assertEqual(db.execute("SELECT value FROM preferences WHERE name='dismiss.claude.default'").fetchone()[0], "12345")

    def test_completed_turn_and_click_windows(self):
        row = {"phase":"idle", "completed_at":100, "last_activity_at":100}
        config = dict(DEFAULTS, fresh_sec=20, ack_sec=10)
        self.assertEqual(group(row, {}, 119, config), 1)
        self.assertEqual(group(row, {}, 120, config), 2)
        self.assertEqual(group(row, {"ack":119}, 129, config), 3)
        self.assertEqual(group(row, {"ack":100, "ack_event":"no-completion"}, 105, config), 1)
        self.assertEqual(group(row, {"ack":100, "ack_event":"[100,null]"}, 105, config), 2)
        self.assertEqual(group(dict(row, phase="unknown"), {}, 105, config), 3)
        self.assertEqual(group(dict(row, completed_at=None), {}, 105, config), 2)
