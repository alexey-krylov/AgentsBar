import json
import re
import unittest
from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from agentsbar.runtime import core
from agentsbar.rows import ACK, FRESH, RESET, STALE, WAITING, WORKING, session_lines


class SessionRowTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(core, "CONFIG", replace(core.CONFIG, language="en")).start()
        patch.object(core, "_LANG_CACHE", None).start()
        self.provider = SimpleNamespace(name="Example", icon="◇", short_name="Ex")
        self.row = dict(key={"provider_id": "example", "store_id": "one", "native_id": "same"},
                        title="Build package", phase="working", last_activity_at=990,
                        actions=["open", "reveal_file"], client="terminal")
        self.config = {"text_badges": False, "grouping": "inline"}

    def lines(self, rank=0, mark=None, indent="", bookmarked=False, collide=False, logos=False, **values):
        row = dict(self.row, **values)
        return session_lines((rank, "KEY", row, mark or {}), indent,
                             {"example": self.provider}, self.config,
                             {row.get("cwd")} if collide else set(), 1000, bookmarked, logos)

    def test_live_row_matches_state_and_duration(self):
        line = self.lines(state_since=910, last_activity_at=998, subagents=2)[0]
        self.assertIn("🟡 " + STALE + "❯" + RESET + " Build package · 🤖×2 · " + WORKING + "1m", line)
        self.assertIn("param2=provider-open param3=KEY", line)
        self.assertIn("color=#cc7700", line)
        waiting = self.lines(phase="waiting", state_duration_sec=3723)[0]
        self.assertIn("❓ · " + WAITING + "waiting 1h 2m", waiting)
        for rank, color in [(1, FRESH), (2, ACK), (3, STALE)]:
            items = self.lines(rank=rank, phase="idle")
            self.assertIn(color + "10s", items[0])
            self.assertEqual(any("Mark as read" in entry for entry in items), rank == 1)

    def test_badge_keeps_emoji_newer_than_the_runtime_unicode_table(self):
        self.provider.icon = "🫙"
        self.assertIn(' badge="🫙"', self.lines(logos=True)[0])

    def test_provider_logo_shows_only_when_requested_and_survives_hover(self):
        def image(owner, client, extra, color=""):
            return "DOT" + color.lstrip("#") if color else "LOGO"
        with patch("agentsbar.rows.menu_image", side_effect=image):
            hidden = self.lines()
            self.assertNotIn("image=", hidden[0])
            self.assertNotIn("badge=", hidden[0])
            self.assertIn("color=#cc7700", hidden[0])
            self.assertTrue(hidden[0].startswith("🟡 "))
            self.assertTrue(any("Example · CLI" in r and "image=LOGO" in r and "sfimage" not in r for r in hidden))
            shown = self.lines(logos=True)[0]
            self.assertIn(" image=DOTffcc00 width=30 height=16", shown)
            self.assertNotIn("color=", shown)
            self.assertNotIn("🟡", shown)
            self.assertTrue(shown.startswith(STALE + "❯" + RESET + " Build package"))
            self.assertNotIn("/usr/bin/true", shown)
            inert = self.lines(logos=True, actions=[])[0]
            self.assertIn(" shell=/usr/bin/true terminal=false refresh=false", inert)
            self.assertNotIn("/usr/bin/true", self.lines(actions=[])[0])
            pinned = self.lines(logos=True, bookmarked=True, indent="--")[0]
            self.assertIn(" image=LOGO ", pinned + " ")
            self.assertNotIn("width=", pinned)
            self.config["text_badges"] = True
            self.assertIn(' badge="Ex"', self.lines(logos=True)[0])
        with patch("agentsbar.rows.menu_image", return_value=""):
            self.assertTrue(any("Example · CLI" in r and "sfimage=square.stack.3d.up" in r for r in self.lines()))

    def test_hierarchy_capabilities_and_safe_arguments(self):
        rows = self.lines(indent="--", actions=["open", "remind", "delete", "reveal_file", "inspect"],
                          action_labels={"inspect": "--Inspect| shell=bad\n---"}, title='T| shell=bad')
        self.assertIn("T¦ shell=bad", rows[0])
        self.assertTrue(rows[1].startswith("----Remind |"))
        self.assertTrue(any(r.startswith("----Session |") for r in rows))
        for label in ["Reveal in Finder", "Copy ID", "Delete…", "Inspect¦ shell=bad ---"]:
            self.assertTrue(any(r.startswith("------" + label + " |") for r in rows))
        for entry in rows:
            self.assertEqual(entry.count(" | "), 1)
            attributes = entry.split(" | ")[1]
            opts = {word.partition("=")[0] for word in attributes.split()}
            self.assertTrue({"tooltip", "length"}.isdisjoint(opts))
            self.assertNotIn("shell=bad", attributes)

    def test_bookmark_uses_pin_time_and_toggles_current_color(self):
        rows = self.lines(phase="waiting", mark={"bookmarked": 1, "bookmarked_at": 700, "tag": "blue"},
                          bookmarked=True, indent="--")
        self.assertNotIn("badge=", rows[0])
        self.assertIn(core.TAG_GLYPH["blue"], rows[0])
        self.assertIn(" · 5m | ", rows[0])
        self.assertNotIn("❓", rows[0])
        self.assertNotIn("color=", rows[0])
        pin = next(r for r in rows if r.startswith("----Bookmark |"))
        self.assertIn("param2=unpin", pin)
        self.assertIn("checked=true", pin)
        blue = next(r for r in rows if r.startswith("------" + core.TAG_GLYPH["blue"]))
        self.assertIn("param2=tag-none", blue)
        self.assertIn("checked=true", blue)

    def test_metadata_and_collision_without_hover(self):
        rows = self.lines(group="Desktop", model="local-model", executor="Pi",
                          git_branch="topic", cwd="/tmp/worktree", project_dir="/tmp/repo",
                          project="Repo", is_worktree=True, context_used=190000, context_window_tokens=200000,
                          last_tool_use="Read src/app.py", collide=True)
        self.assertIn(WAITING + "ⓦ", rows[0])
        self.assertNotIn("⎇", rows[0])
        self.assertIn(WAITING + "⚠ 95%", rows[0])
        self.assertFalse(any("Source ·" in line for line in rows))
        self.assertFalse(any("Read src/app.py" in r for r in rows))
        for label in ("Example · CLI · Pi", "local-model", "5% — 190k/200k"):
            self.assertTrue(any(label in r for r in rows), label)
        self.assertTrue(any("param2=folder-project" in r and "--Repo" in r for r in rows))
        self.assertTrue(any("param2=folder-cwd" in r and "--topic" in r and "color=#cc0000" in r for r in rows))
        self.assertIn("⎇", self.lines(cwd="/tmp", collide=True)[0])
        self.assertNotIn("⎇", self.lines(rank=3, phase="idle", cwd="/tmp", collide=True)[0])

    def test_reported_context_percentage_drives_both_labels(self):
        rows = self.lines(context_window_tokens=200000, context_used=179000, context_remaining_percent=10)
        self.assertIn("⚠ 90%", rows[0])
        self.assertTrue(any("10% — 179k/200k" in row for row in rows))
        rows = self.lines(context_window_tokens=200000, context_remaining_percent=0)
        self.assertTrue(any("0% — 200k" in row for row in rows))

    def test_disabled_reminder_and_provider_model_badge(self):
        rows = self.lines(action_labels={"remind": "Remind"}, actions=["open"],
                          model="test-model", model_badge=False)
        remind = next(r for r in rows if "speaker.wave.2.fill" in r)
        self.assertNotIn("shell=", remind)
        self.assertFalse(any("test-model" in r for r in rows))
        self.assertTrue(any("param2=provider-reveal_project" in r for r in
                            self.lines(actions=["reveal_project"], cwd="/tmp", project="Demo",
                                       project_dir="/tmp", git_branch="main")))

    def test_long_pins_and_stale_bookmarks_keep_source_status(self):
        late = dict(self.row, unavailable="Session unavailable", phase="unknown", actions=[])
        item = (3, "KEY", late, {"bookmarked": 1, "bookmarked_at": 100})
        rows = session_lines(item, "--", {}, self.config, set(), 216100, True)
        self.assertIn(" · 3d | ", rows[0])
        self.assertTrue(any("Session unavailable" in line for line in rows[1:]))
        self.assertFalse(any("provider-open" in line for line in rows))

    def test_reference_submenu_order_text_symbols_and_action_refresh(self):
        expected = json.loads((Path(__file__).parent / "fixtures/session_row.json").read_text())
        for lang_index, language in enumerate(("en", "ru")):
            with self.subTest(language=language), patch.object(core, "_LANG_CACHE", language):
                lines = self.lines(rank=1, mark={"bookmarked": 1, "tag": "orange"}, phase="idle",
                                 last_activity_at=980, title="Release", group="Releases", is_worktree=True,
                                 model="test-model", context_used=120000, context_window_tokens=1000000,
                                 project="repo", project_dir="/fixture/repo", cwd="/fixture/tree", git_branch="topic",
                                 actions=["open", "reveal_file", "reveal_folder", "reveal_project", "remind", "delete"],
                                 folder_action_target="cwd")
                actual = []
                for line in lines:
                    label, params = line.split(" | ")
                    attributes = re.findall(r"(?:^| )(sfimage|sfcolor|checked|refresh|badge)=([^ ]+)", params)
                    actual.append((label, dict(attributes)))
                self.assertEqual(actual, [(row[lang_index], row[2]) for row in expected])

    def test_normalized_collision_click_age_and_editor_display(self):
        row = dict(self.row, cwd="/fixture/sub/../checkout/", display_client="VSCodium")
        items = session_lines((0, "KEY", row, {}), "", {"example": self.provider}, self.config,
                              {"/fixture/checkout"}, 1000)
        self.assertIn("⎇", items[0])
        self.assertTrue(any("Example · VSCodium" in line for line in items))
        ack = self.lines(rank=2, phase="idle", last_activity_at=700, mark={"ack": 995})
        self.assertIn(ACK + "5s" + RESET, ack[0])
        ack = self.lines(rank=2, phase="idle", last_activity_at=700, acknowledged_at=992)
        self.assertIn(ACK + "8s" + RESET, ack[0])

    def test_plain_project_uses_one_folder_action_in_all_languages(self):
        with patch.object(core, "_LANG_CACHE", "ru"):
            rows = self.lines(actions=["open", "reveal_project", "reveal_folder"], cwd="/fixture/plain",
                              project_dir="/fixture/plain", project="plain", folder_action_target="cwd")
        folder_actions = [line for line in rows if "param2=provider-reveal_" in line or "param2=folder-" in line]
        self.assertEqual(len(folder_actions), 1)
        self.assertTrue(folder_actions[0].startswith("--/fixture/plain |"))
        self.assertIn("param2=provider-reveal_project", folder_actions[0])

    def test_unknown_and_disabled_sources(self):
        self.config.update(text_badges=True, grouping="submenu")
        rows = self.lines(rank=3, phase="unknown", group="Invisible name", title="Old chat", actions=["reveal_folder"])
        self.assertIn(' badge="Ex"', self.lines(rank=3, phase="unknown", logos=True)[0])
        self.assertIn("status unknown", rows[0])
        self.assertFalse(any("Invisible name" in r for r in rows))
        self.assertFalse(any("param2=provider-open" in r or "Remind" in r or "Delete…" in r for r in rows))
        self.assertTrue(any("param2=provider-reveal_folder" in r for r in rows))
        cached = self.lines(rank=3, phase="unknown", unavailable="Source disabled", observed=960, actions=[])
        self.assertIn("Source disabled", cached[0])
        self.assertTrue(any("Last seen · " in r for r in cached))


if __name__ == "__main__":
    unittest.main()
