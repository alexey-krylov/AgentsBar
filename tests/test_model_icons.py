import os
import tempfile
import unittest
from unittest.mock import patch

from agentsbar.app import DEFAULTS
from agentsbar.menu import render
from agentsbar.model_icons import FAMILIES, model_icon
from agentsbar.notification_icons import menu_image


class ModelIcons(unittest.TestCase):
    def test_gateway_prefix_short_model_and_unknown(self):
        for model, expected in (("openrouter/anthropic/claude-opus-5-6", "anthropic"),
                                ("kimi-code/k3.2-flash", "kimi"), ("GLM-5.3", "zai"),
                                ("gpt-6.3-astra", "openai"), ("qwen4-35b", "qwen"),
                                ("custom-gpt-proxy", None), ("gptfake", None), (None, None)):
            self.assertEqual(model_icon(model), expected)

    def test_bundled_artwork_in_both_themes(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"AGENTS_BAR_HOME": temp}):
            self.addCleanup(menu_image.cache_clear)
            for theme in ("Dark", "Light"):
                with patch.dict(os.environ, {"OS_APPEARANCE": theme}):
                    menu_image.cache_clear()
                    for vendor in FAMILIES:
                        self.assertTrue(menu_image("hooch", "", (), "#ffcc00", vendor), vendor)
                    old = menu_image("hooch", "", (), "old", "kimi")
                    unknown = menu_image("hooch", "", (), "unknown", "kimi")
                    self.assertTrue(old and unknown)
                    self.assertNotEqual(old, unknown)
                    self.assertFalse(menu_image("hooch", "", (), "old", "../x"))

    def test_hooch_only_uses_each_model_and_preserves_source_logo(self):
        def icon(owner, client, extra, dot="", vendor=None):
            return (vendor or "jar") + dot

        def row(name, model, phase):
            return dict(key=dict(provider_id="hooch", store_id="default", native_id=name),
                        title=name, phase=phase, model=model, actions=["open"], last_activity_at=1)

        rows = {"main": row("Main", "gpt-6.3-astra", "working"),
                "child": row("Worker", "kimi-code/k3.2-flash", "idle"),
                "other": row("Other", "custom", "unknown")}
        rows["child"].update(parent_native_id="main", is_worker=True)
        config = dict(DEFAULTS, providers={"claude": {"enabled": False}})
        with patch("agentsbar.rows.menu_image", side_effect=icon), patch("agentsbar.footer.footer_lines", return_value=[]):
            def menu(show):
                lines, _ = render(rows, rows, {}, {}, config, 10000, dict(grouping="submenu", show_provider=show), [], [])
                return lines
            visible = menu("1")
            self.assertIn("image=openai#ffcc00", visible[2])
            self.assertTrue(any("Worker" in line and "image=kimiold" in line for line in visible))
            self.assertTrue(any("Other" in line and "image=jarunknown" in line for line in visible))
            self.assertTrue(any("hooch" in line and "image=jar " in line + " " for line in visible))
            hidden = menu("0")
            self.assertNotIn("image=", hidden[2])
            self.assertTrue(any("○" in line and "Worker" in line for line in hidden))
            self.assertTrue(any("(?)" in line and "Other" in line for line in hidden))
