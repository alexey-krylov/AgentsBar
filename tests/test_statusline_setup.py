import json
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest


PROVIDER = Path(__file__).resolve().parents[1] / "providers" / "claude"


class StatusLineSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / "user's profile"
        self.root.mkdir()
        self.path = self.root / "settings.json"
        self.command = ["/usr/bin/python3", str(PROVIDER / "setup_hook.py"),
                        "--root", str(self.root), "--statusline-only"]
        self.base = ["/usr/bin/python3", str(PROVIDER / "statusline.py"), "--root", str(self.root)]

    def run_setup(self, *args):
        subprocess.run(self.command + list(args), check=True, capture_output=True)
        return json.loads(self.path.read_text())

    def test_restore_custom_command_and_preserve_other_settings(self):
        original_command = "my-script \"$HOME\" | sed 's/x/y/'\n# custom"
        original = {"statusLine": {"type": "command", "command": original_command, "padding": 2},
                    "model": "sonnet"}
        self.path.write_text(json.dumps(original))
        installed = self.run_setup()
        self.assertEqual(shlex.split(installed["statusLine"]["command"]), self.base + ["--forward", original_command])
        self.assertEqual(installed["statusLine"]["padding"], 2)
        self.assertNotIn("hooks", installed)
        self.assertEqual(self.run_setup(), installed)
        self.assertEqual(len(list(self.root.glob("settings.json.bak.*"))), 1)
        self.assertEqual(self.run_setup("--remove"), original)

    def test_install_without_original_and_keep_replacement_on_removal(self):
        self.path.write_text('{"model":"haiku"}')
        self.assertEqual(shlex.split(self.run_setup()["statusLine"]["command"]), self.base)
        self.assertEqual(self.run_setup("--remove"), {"model": "haiku"})
        config = self.run_setup()
        config["statusLine"]["command"] = "my-new-status"
        self.path.write_text(json.dumps(config))
        self.assertEqual(self.run_setup("--remove"), config)
