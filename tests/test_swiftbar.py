"""Run all bundled providers via the same symlink layout used by SwiftBar."""

import json
import os
import re
from pathlib import Path
import subprocess
import tempfile
import time
import unittest


class SwiftBarTests(unittest.TestCase):
    def test_three_sources_in_one_menu(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            now = int(time.time())
            native = "00000000-0000-4000-8000-000000000001"
            stores = {pid: {"stores": [{"id": "profile", "root": str(folder / pid)}]}
                      for pid in ("claude", "codex", "hooch")}
            stores["kimi"] = {"root": str(folder / "kimi")}
            config = folder / "settings"
            config.mkdir()
            (config / "config.json").write_text(json.dumps({"providers": stores, "language":"en", "menubar_icon":"Agents Bar", "notify_on_wait":False, "notify_on_stop":False, "usage_monitor":"off"}))
            path = folder / "claude/projects/demo" / (native + ".jsonl")
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"type": "user", "entrypoint": "claude-vscode",
                                        "message": {"content": "Review changes"}}) + "\n")
            (folder / "claude/agent-state.tsv").write_text(f"{native}\twaiting\t{now}\tPermissionRequest\t/tmp\n")
            path = folder / "codex/sessions" / ("rollout-demo-" + native + ".jsonl")
            path.parent.mkdir(parents=True)
            events = [("session_meta", {"id": native, "source": "cli"}),
                      ("event_msg", {"type": "task_started", "turn_id": "a"}),
                      ("event_msg", {"type": "task_complete", "turn_id": "a"})]
            path.write_text("".join(json.dumps({"timestamp": now, "type": t, "payload": p}) + "\n" for t,p in events))
            path = folder / "hooch/v2/ws/_chats/sessions" / native / "meta.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"id": native, "schemaVersion": 2, "title": "Local inference",
                                        "lastActivityAt": now, "chat": {"folder": "/tmp/chat"},
                                        "activeRunStartedAt": now, "agent": {"name": "Pi", "model": "qwen3"}}))
            entry = folder / "SwiftBar Plugins/agents-bar.5s.py"
            entry.parent.mkdir()
            entry.symlink_to(Path(__file__).resolve().parents[1] / "agents-bar.5s.py")
            output = subprocess.check_output([str(entry)], cwd=folder, text=True,
                                             env=dict(os.environ, AGENTS_BAR_HOME=str(config)))
            self.assertNotRegex(output, r" (?:tooltip|length)=")
            output = re.sub(r"\033\[[0-9;]*m", "", output)
            self.assertEqual(output.splitlines()[0], "Agents Bar 🟡1 🟢1")
            for title in ("Review changes · ❓ · waiting", "Local inference · status unknown"):
                row = next(line for line in output.splitlines() if title in line)
                self.assertRegex(row, r" (image=|badge=)")
                (self.assertNotRegex if " image=" in row else self.assertRegex)(row, r"^[🟡🟢⚪] ")
            self.assertIn("Hooch Code · Pi", output)
            self.assertRegex(output, r"--qwen3 \| [^\n]*sfimage=cpu")
            self.assertNotIn("--⚠", output)
