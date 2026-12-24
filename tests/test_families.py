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
    def menu(self, *sessions, compact=False, **options):
        config = dict(DEFAULTS, compact=compact, providers={"hooch": options})
        rows = dict(sessions)
        with patch("agentsbar.footer.footer_lines", return_value=[]), patch("agentsbar.rows.menu_image", return_value=""):
            lines, items = render(rows, set(rows), {}, {}, config, 100, {}, [], [])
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
        self.assertTrue(lines[1].startswith("--└─ "))
        _, lines = self.menu(*parts)
        self.assertTrue(lines[1].startswith("└─ "))
