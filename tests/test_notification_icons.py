import base64
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from agentsbar.notification_icons import menu_image, menu_sources, notification_brand


def png(size):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\0" + b"\xff\x80\x00\xff" * size for _ in range(size))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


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

    def test_menu_logo_is_resized_once_and_replaced_when_the_source_changes(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"AGENTS_BAR_HOME": temp}):
            provider = Path(temp) / "sample"
            provider.mkdir()
            (provider / "provider.json").write_text(json.dumps(
                {"id": "sample", "name": "Sample", "notification_image": "logo.png"}))
            (provider / "logo.png").write_bytes(png(128))
            menu_image.cache_clear()
            data = base64.b64decode(menu_image("sample", "", (str(provider),)))
            self.assertEqual(struct.unpack(">II", data[16:24]), (32, 32))
            cached = list((Path(temp) / "icons").glob("sample-*.png"))
            self.assertEqual(len(cached), 1)
            (provider / "logo.png").write_bytes(png(64))
            os.utime(provider / "logo.png", (1, 1))
            menu_image.cache_clear()
            self.assertTrue(menu_image("sample", "", (str(provider),)))
            self.assertNotEqual(list((Path(temp) / "icons").glob("sample-*.png")), cached)
            menu_image.cache_clear()
            self.assertEqual(menu_image("missing", "", ()), "")
            dotted = base64.b64decode(menu_image("sample", "", (str(provider),), "#34c759"))
            self.assertEqual(struct.unpack(">II", dotted[16:24]), (60, 32))
            self.assertEqual(len(list((Path(temp) / "icons").glob("sample-*.png"))), 2)

    def test_menu_logo_pair_follows_the_theme(self):
        pair = [Path("/x/black.svg"), Path("/x/white.svg")]
        with patch("agentsbar.notification_icons.menu_sources", return_value=(pair, False)), \
                patch("agentsbar.notification_icons._drawn", side_effect=lambda o, v, src, c, tint="": v + ":" + src.name):
            for theme, expected in (("Dark", "-dark:white.svg"), ("Light", "-light:black.svg")):
                with patch.dict(os.environ, {"OS_APPEARANCE": theme}):
                    menu_image.cache_clear()
                    self.assertEqual(menu_image("sample"), expected)
        menu_image.cache_clear()

    def test_menu_logo_pair_comes_from_the_extension(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            provider = root / "sample"
            provider.mkdir()
            config = {"extra_providers": [str(provider)]}
            manifest = {"id": "sample", "name": "Sample", "editor_extension": "sample.agent",
                        "menu_images": ["res/black.svg", "res/white.svg"]}
            (provider / "provider.json").write_text(json.dumps(manifest))
            extensions = root / ".vscode-oss/extensions"
            package = extensions / "sample.agent-1.2"
            (package / "res").mkdir(parents=True)
            (extensions / "extensions.json").write_text(json.dumps(
                [{"identifier": {"id": "sample.agent"}, "relativeLocation": package.name}]))
            (package / "package.json").write_text('{"icon":"app.png"}')
            (package / "app.png").touch()
            (package / "res/black.svg").touch()
            self.assertEqual(menu_sources("sample", config, home=root), ([package / "app.png"], False))
            (package / "res/white.svg").touch()
            self.assertEqual(menu_sources("sample", config, home=root),
                             ([package / "res/black.svg", package / "res/white.svg"], False))
            manifest["menu_template"] = "res/mono.svg"
            (provider / "provider.json").write_text(json.dumps(manifest))
            (package / "res/mono.svg").touch()
            self.assertEqual(menu_sources("sample", config, home=root), ([package / "res/mono.svg"], True))

    def test_template_logo_is_tinted_for_the_theme(self):
        with patch("agentsbar.notification_icons.menu_sources", return_value=([Path("/x/mono.svg")], True)), \
                patch("agentsbar.notification_icons._drawn", side_effect=lambda o, v, src, c, tint="": v + tint):
            for theme, expected in (("Dark", "-dark#ffffff"), ("Light", "-light#000000")):
                with patch.dict(os.environ, {"OS_APPEARANCE": theme}):
                    menu_image.cache_clear()
                    self.assertEqual(menu_image("sample"), expected)
        menu_image.cache_clear()
