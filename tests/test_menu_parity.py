"""Verify the presentation contract separately from individual source formats."""

import string
import unittest

from agentsbar.runtime import core


class LocaleTests(unittest.TestCase):
    def test_every_locale_has_the_same_keys_and_placeholders(self):
        locales = core.STRINGS
        self.assertEqual(set(locales), {"en", "ru", "de", "fr", "it", "vi", "zh", "zh-tw"})
        for language, table in locales.items():
            for key, value in locales["en"].items():
                with self.subTest(language=language, key=key):
                    self.assertIn(key, table)
                    self.assertEqual(self.fields(value), self.fields(table[key]))

    @staticmethod
    def fields(template):
        return sorted(name for _, name, _, _ in string.Formatter().parse(template) if name)

    def test_russian_uses_the_original_menu_vocabulary(self):
        labels = {"menu.bookmarks": "Закладки", "menu.remind_session": "Напомнить", "menu.session": "Сессия",
                  "menu.tags": "Теги", "menu.refresh": "Обновить", "menu.tools": "Инструменты",
                  "menu.stats": "Статистика", "menu.notifications": "Уведомления"}
        for key, label in labels.items():
            self.assertEqual(core._t_for(key, "ru"), label)
