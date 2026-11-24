import json
from pathlib import Path
import tempfile
import unittest

from agentsbar.notification_icons import notification_brand


class NotificationArtworkTests(unittest.TestCase):
    def test_provider_asset_and_installed_extension_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            provider = root / "sample"
            provider.mkdir()
            config = {"extra_providers": [str(provider)]}
            manifest = {"id": "sample", "name": "Sample", "editor_extension": "sample.agent",
                        "notification_image": "../outside.png"}
            (root / "outside.png").touch()
            (provider / "provider.json").write_text(json.dumps(manifest))
            self.assertEqual(notification_brand("sample", config, home=root), ("Sample", None))
            extensions = root / ".vscode-oss/extensions"
            package = extensions / "sample.agent-1.2"
            package.mkdir(parents=True)
            installed = [{"identifier": {"id": "Sample.Agent"}, "relativeLocation": package.name}]
            (extensions / "extensions.json").write_text(json.dumps(installed))
            (package / "package.json").write_text('{"icon":"app.png"}')
            (package / "app.png").touch()
            self.assertEqual(notification_brand("sample", config, home=root)[1], package / "app.png")
            manifest["notification_image"] = "badge.png"
            (provider / "provider.json").write_text(json.dumps(manifest))
            (provider / "badge.png").touch()
            self.assertEqual(notification_brand("sample", config, home=root)[1], provider / "badge.png")
