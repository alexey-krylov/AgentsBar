"""Claude statusLine recording and forwarding use synthetic payloads only."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "providers/claude/statusline.py"
spec = importlib.util.spec_from_file_location("claude_statusline", SCRIPT)
statusline = importlib.util.module_from_spec(spec)
with patch.object(sys, "path", [str(SCRIPT.parent)] + sys.path):
    spec.loader.exec_module(statusline)


class StatusLineRecorderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.payload = {"session_id": "demo-1", "model": {"id": "claude-sonnet-test"},
                        "context_window": {"context_window_size": 200000, "remaining_percentage": 92,
                                           "total_input_tokens": 999999,
                                           "current_usage": {"input_tokens": 8500, "output_tokens": 1200,
                                                             "cache_creation_input_tokens": 5000,
                                                             "cache_read_input_tokens": 2000}}}

    def test_minimal_session_snapshot_and_model_switch(self):
        statusline.record(self.root, dict(self.payload, secret="not stored"))
        path = self.root / "agents-bar-context/demo-1.json"
        counts = dict(context_used=15500, context_window_tokens=200000, context_remaining_percent=92)
        self.assertEqual(json.loads(path.read_text()), dict(counts, model="claude-sonnet-test"))
        self.assertEqual(statusline.read_context(self.root, "demo-1", "claude-sonnet-test[1m]"), counts)
        self.assertEqual(statusline.read_context(self.root, "demo-1", "other"), {})
        self.assertEqual(statusline.read_context(self.root, "demo-2", ""), {})
        self.assertEqual(statusline.read_context(self.root, "demo-1", "", path.stat().st_mtime + 1), {})

    def test_startup_missing_percent_and_invalid_records(self):
        window = {"context_window_size": 200000, "current_usage": None, "remaining_percentage": None}
        statusline.record(self.root, dict(self.payload, context_window=window))
        self.assertEqual(statusline.read_context(self.root, "demo-1", ""),
                         {"context_window_tokens": 200000})
        window.update(context_window_size=True, remaining_percentage=float("nan"))
        statusline.record(self.root, dict(self.payload, session_id="other", context_window=window))
        self.assertEqual(statusline.read_context(self.root, "other", ""), {})
        self.assertEqual(statusline.read_context(self.root, "../other", ""), {})
        path = self.root / "agents-bar-context/demo-1.json"
        path.write_text("{")
        self.assertEqual(statusline.read_context(self.root, "demo-1", ""), {})

    def test_forward_preserves_stdin_stdout_and_exit_on_recorder_failure(self):
        blocked_root = self.root / "file"
        blocked_root.touch()
        for raw in (b'invalid\xff\n', json.dumps(self.payload).encode()):
            proc = subprocess.run([sys.executable, str(SCRIPT), "--root", str(blocked_root), "--forward",
                                   "cat; exit 23"], input=raw, capture_output=True)
            self.assertEqual((proc.stdout, proc.stderr, proc.returncode), (raw, b"", 23))

    def test_collector_is_silent_with_malformed_session_id(self):
        payload = dict(self.payload, session_id="../escape")
        proc = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root)],
                              input=json.dumps(payload).encode(), capture_output=True)
        self.assertEqual((proc.stdout, proc.stderr, proc.returncode), (b"", b"", 0))
        self.assertFalse(list(self.root.iterdir()))
