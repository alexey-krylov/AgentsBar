import unittest
from unittest.mock import patch

from agentsbar.app import DEFAULTS
from agentsbar.menu import render
from agentsbar.protocol import key_token, snapshot


def session(name, parent=None, phase="working", store="default"):
    key = dict(provider_id="hooch", store_id=store, native_id=name)
    row = dict(key=key, title=name, phase=phase, actions=["open"], last_activity_at=90,
               executor="Worker", parent_native_id=parent, is_worker=parent is not None)
    return key_token(key), snapshot(row, "hooch")


class FamilyTest(unittest.TestCase):
    def menu(self, *sessions, compact=False, mode="inline", now=100, **options):
        config = dict(DEFAULTS, compact=compact, providers={"hooch": options, "claude": {"enabled": False}})
        rows = dict(sessions)
        with patch("agentsbar.footer.footer_lines", return_value=[]), patch("agentsbar.rows.menu_image", return_value=""):
            lines, items = render(rows, set(rows), {}, {}, config, now, {"grouping": mode}, [], [])
        self.assertEqual(len(items), len(rows))
        return lines[0], [line for line in lines if "param2=provider-open " in line and "font=Menlo" in line]

    def test_waiting_grandchild_promotes_whole_tree_and_keeps_actions(self):
        parts = [session("Parent", phase="idle"), session("Child", "Parent"),
                 session("Grandchild", "Child", "waiting"), session("Another")]
        title, lines = self.menu(*parts, collapse_finished=True)
        self.assertIn("↳2", title)
        self.assertEqual(len(lines), 4)
        for (token, _), line in zip(parts, lines):
            self.assertIn("param3=" + token, line)
        self.assertTrue(lines[1].startswith("└─ "))
        self.assertTrue(lines[2].startswith("   └─ "))
        self.assertIn("❓", lines[2])

    def test_compact_worker_only_and_combined_counters(self):
        child = session("Child", "Missing")
        title, lines = self.menu(child, compact=True)
        self.assertIn("↳1", title)
        self.assertIn("↳", lines[0])
        title, _ = self.menu(child, compact=True, separate_worker_count=False)
        self.assertNotIn("↳", title)
        self.assertIn("●", title)

    def test_missing_parent_other_profile_and_cycle_keep_each_action_once(self):
        _, lines = self.menu(session("Root"), session("Other", "Root", store="other"),
                             session("A", "B"), session("B", "A"))
        self.assertEqual(len(lines), 4)
        self.assertEqual(sum("└─ " in line for line in lines), 1)

    def test_fold_finished_workers_into_parent_submenu(self):
        parts = [session("Parent", phase="idle"), session("Child", "Parent", "idle")]
        _, lines = self.menu(*parts, collapse_finished=True)
        self.assertTrue(lines[1].startswith("--"))
        _, lines = self.menu(*parts)
        self.assertTrue(lines[1].startswith("└─ "))

    def test_submenu_groups_workers_under_parent_inside_named_group(self):
        root = session("Main")
        root[1]["group"] = "Project"
        failed = session("Failed", "Main", "idle")
        failed[1]["failed"] = True
        parts = [root, failed, session("Busy", "Main"), session("Waiting", "Main", "waiting")]
        _, lines = self.menu(*parts, mode="submenu")
        self.assertIn("↳2/3 ❓1 ⚠1", lines[0])
        self.assertTrue(lines[0].startswith("--"))
        self.assertTrue(all(line.startswith("----") for line in lines[1:]))
        self.assertIn("Waiting", lines[1])
        _, flat = self.menu(*parts, mode="flat")
        self.assertEqual(len(flat), 4)
        self.assertFalse(any(line.startswith("--") or "└─" in line for line in flat))

    def test_active_family_takes_one_top_level_line(self):
        parts = [session("Main")] + [session(str(i), "Main") for i in range(9)]
        _, lines = self.menu(*parts, mode="submenu")
        self.assertEqual(sum(not line.startswith("--") for line in lines), 1)
        self.assertIn("↳9/9", lines[0])

    def test_native_workers_are_details_without_fake_actions(self):
        for provider in ("codex", "claude"):
            key = dict(provider_id=provider, store_id="default", native_id="root")
            row = snapshot(dict(key=key, title="Main", actions=["open"], phase="working",
                                last_activity_at=90, worker_details=[dict(title="Explore", phase="working"),
                                                                    dict(title="Review", phase="idle")]), provider)
            token = key_token(key)
            with patch("agentsbar.footer.footer_lines", return_value=[]), patch("agentsbar.rows.menu_image", return_value=""):
                lines, items = render({token: row}, {token}, {}, {}, DEFAULTS, 100, {}, [], [])
            self.assertEqual(len(items), 1)
            self.assertIn("↳1/2", lines[2])
            for title in ("Explore", "Review"):
                detail, = [line for line in lines if title in line]
                self.assertTrue(detail.startswith("--"))
                self.assertNotIn("shell=", detail)

    def test_streaming_activity_cannot_reorder_turns_in_any_mode(self):
        older = session("GLM")
        newer = session("3725")
        older[1].update(state_since=640, last_activity_at=999)
        newer[1].update(state_since=995, last_activity_at=995)
        for mode in ("flat", "inline", "submenu"):
            for tick in (990, 999, 1000):
                older[1]["last_activity_at"] = tick
                _, lines = self.menu(older, newer, mode=mode, now=1000)
                self.assertIn("3725", lines[0])

    def test_newest_completion_precedes_later_metadata_writes(self):
        older = session("Old", phase="idle")
        newer = session("New", phase="idle")
        older[1].update(completed_at=40, last_activity_at=99)
        newer[1].update(completed_at=95, last_activity_at=95)
        _, lines = self.menu(older, newer)
        self.assertIn("New", lines[0])
        from agentsbar.rows import status_age
        self.assertEqual(status_age(older[1], {}, 100), 60)

    def test_busy_child_does_not_move_an_already_active_parent(self):
        older, newer, child = session("Old"), session("New"), session("Child", "Old")
        older[1].update(state_since=40, last_activity_at=40)
        newer[1].update(state_since=95, last_activity_at=95)
        child[1].update(state_since=99, last_activity_at=99)
        _, lines = self.menu(older, newer, child, mode="submenu")
        self.assertIn("New", lines[0])
