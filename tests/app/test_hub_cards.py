import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QPushButton, QScrollArea

from dockmoid_app.hub_cards import HubCards


class HubCardsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["hub-cards-test"])

    def setUp(self):
        self.panel = HubCards()
        self.addCleanup(self.panel.deleteLater)
        self.addCleanup(self.panel.close)
        self.panel.resize(900, 420)
        self.panel.show()

    def buttons(self):
        self.app.processEvents()
        return {b.accessibleName(): b for b in self.panel.findChildren(QPushButton) if b.isVisible()}

    def test_keyboard_actions_are_independent(self):
        choices, searches = [], []
        self.panel.selected.connect(choices.append)
        self.panel.similar.connect(searches.append)
        self.panel.set_results([{"Name": "linuxserver/sonarr"}])
        buttons = self.buttons()
        select = buttons["Select linuxserver/sonarr"]
        select.setFocus()
        QTest.keyClick(select, Qt.Key.Key_Return)
        QTest.keyClick(select, Qt.Key.Key_Tab)
        similar = buttons["Similar to linuxserver/sonarr"]
        self.assertTrue(similar.hasFocus())
        QTest.keyClick(similar, Qt.Key.Key_Space)
        QTest.keyClick(similar, Qt.Key.Key_Tab)
        copy = buttons["Copy reference for linuxserver/sonarr"]
        self.assertTrue(copy.hasFocus())
        if self.app.platformName() == "offscreen":
            self.addCleanup(self.app.clipboard().clear)
        QTest.keyClick(copy, Qt.Key.Key_Space)
        self.assertEqual(self.app.clipboard().text(), "docker.io/linuxserver/sonarr")
        self.assertEqual(choices, ["docker.io/linuxserver/sonarr"])
        self.assertEqual(searches, ["sonarr"])

    def test_official_inset_and_aligned_actions(self):
        self.panel.set_results([{"Name": "web", "Official": True}, {"Name": "api"}])
        buttons = self.buttons()
        card = buttons["Select web"]
        badge = next(label for label in card.findChildren(QLabel) if label.text() == "Official")
        self.assertGreaterEqual(badge.width() - badge.fontMetrics().horizontalAdvance("Official"), 12)
        self.assertTrue(badge.alignment() & Qt.AlignmentFlag.AlignHCenter)
        similar = buttons["Similar to web"]
        copy = buttons["Copy reference for web"]
        self.assertEqual(copy.y(), buttons["Copy reference for api"].y())
        self.assertGreaterEqual(copy.x() - similar.geometry().right() - 1, 6)

    def test_plain_text_badges_and_counts(self):
        description = "<b>Plan & build</b>"
        self.panel.set_results([
            {"Name": "nginx", "Description": description, "Stars": "21000",
             "Pulls": "2372530000", "Official": "Official"},
            {"Name": "other", "Stars": "0", "Pulls": "None", "Official": "false"},
            {"Name": "third", "Stars": None, "Pulls": 0},
        ])
        buttons = self.buttons()
        for name, expected in [
            ("nginx", ["Official", description, "★ 21k", "↓ 2.4B"]),
            ("other", ["No description", "★ 0", "↓ unavailable"]),
            ("third", ["★ unavailable", "↓ 0"]),
        ]:
            card = buttons[f"Select {name}"]
            labels = [label for label in card.findChildren(QLabel) if label.isVisible()]
            self.assertTrue(any(not label.pixmap().isNull() for label in labels))
            texts = [label.text() for label in labels]
            for value in [name, *expected]:
                self.assertIn(value, texts)
            self.assertEqual("Official" in texts, name == "nginx")
            for label in labels:
                if label.text():
                    self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)
            self.assertFalse(buttons[f"Copy reference for {name}"].icon().isNull())

    def names(self):
        cards = [b for text, b in self.buttons().items() if text.startswith("Select ")]
        cards.sort(key=lambda b: (b.y(), b.x()))
        return [b.accessibleName()[7:] for b in cards]

    def test_local_sort_filter_and_replacement(self):
        records = [
            {"Name": "alpha", "Stars": "9", "Pulls": ""},
            {"Name": "zulu", "Stars": "100", "Pulls": "0", "Official": "Official"},
            {"Name": "bravo", "Pulls": "1000"},
        ]
        self.panel.set_results(records)
        self.assertEqual(self.names(), ["zulu", "alpha", "bravo"])
        order = self.panel.findChild(QComboBox)
        order.setCurrentText("Most downloads")
        self.assertEqual(self.names(), ["bravo", "zulu", "alpha"])
        order.setCurrentText("Name")
        self.assertEqual(self.names(), ["alpha", "bravo", "zulu"])
        official = self.panel.findChild(QCheckBox)
        QTest.keyClick(official, Qt.Key.Key_Space)
        self.assertEqual(self.names(), ["zulu"])
        self.panel.set_results([{"Name": "new"}])
        self.assertEqual(self.names(), [])
        official.click()
        self.assertEqual(self.names(), ["new"])
        self.panel.set_results([])
        self.assertEqual(self.names(), [])
        self.assertEqual(records[0]["Name"], "alpha")

    def test_reflows_without_clipping_or_losing_focus(self):
        name = "team/" + "long" * 50
        self.panel.set_results([{"Name": name, "Description": "word " * 300, "Official": "Official"}]
                               + [{"Name": str(i)} for i in range(49)])
        buttons = self.buttons()
        first, second, third = (buttons[f"Select {n}"] for n in (name, "0", "1"))
        self.assertEqual(first.y(), second.y())
        self.assertGreater(third.y(), first.y())
        self.assertEqual(first.height(), second.height())
        self.assertLess(first.height(), 150)
        first.setFocus()
        self.panel.resize(330, 340)
        self.app.processEvents()
        self.assertIs(self.panel.focusWidget(), first)
        self.assertGreater(second.y(), first.y())
        self.assertLessEqual(self.panel.width(), 330)
        scroll = self.panel.findChild(QScrollArea)
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        for child in first.findChildren(QPushButton) + first.findChildren(QLabel):
            self.assertTrue(first.rect().contains(child.geometry()), child.geometry())
        self.panel.resize(900, 340)
        self.app.processEvents()
        self.assertEqual(first.y(), second.y())

    def test_existing_cards_follow_palette_and_font_changes(self):
        from PySide6.QtGui import QColor, QPalette

        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        self.app.setStyleSheet("")
        self.panel.set_results([{"Name": "nginx", "Description": "A long paragraph " * 10}])
        card = self.buttons()["Select nginx"]
        title = next(label for label in card.findChildren(QLabel) if label.text() == "nginx")
        colors = []
        for background in ("#202020", "#ffffff"):
            palette = self.panel.palette()
            for role in (QPalette.ColorRole.Window, QPalette.ColorRole.Button):
                palette.setColor(role, QColor(background))
            self.panel.setPalette(palette)
            self.app.processEvents()
            colors.append(title.palette().windowText().color().lightness())
        self.assertGreater(colors[0], colors[1])
        font = self.panel.font()
        font.setPixelSize(24)
        self.panel.setFont(font)
        self.app.processEvents()
        self.assertGreaterEqual(title.height(), title.fontMetrics().height())
        self.assertGreaterEqual(card.height(), card.layout().minimumSize().height())

    def test_wide_grid_uses_available_columns_and_releases_them_on_resize(self):
        self.panel.resize(1500, 420)
        self.panel.set_results([dict(Name=str(i)) for i in range(12)])
        cards = [self.buttons()[f"Select {i}"] for i in range(12)]
        first_row = [card for card in cards if card.y() == cards[0].y()]
        self.assertGreaterEqual(len(first_row), 4)
        scroll = self.panel.findChild(QScrollArea)
        self.assertLess(scroll.viewport().width() - first_row[-1].geometry().right(), 12)
        cards[2].setFocus()
        self.panel.resize(350, 420)
        self.app.processEvents()
        self.assertTrue(cards[2].hasFocus())
        self.assertGreater(cards[0].width(), 300)
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)

    def test_font_change_reflows_an_existing_grid_without_a_resize(self):
        self.panel.resize(1400, 700)
        self.panel.set_results([dict(Name=str(i)) for i in range(4)])
        cards = [self.buttons()[f"Select {i}"] for i in range(4)]
        self.assertEqual(cards[0].y(), cards[-1].y())
        font = self.panel.font()
        font.setPixelSize(23)
        self.panel.setFont(font)
        self.app.processEvents()
        self.assertGreater(cards[-1].y(), cards[0].y())
        self.assertEqual(self.panel.findChild(QScrollArea).horizontalScrollBar().maximum(), 0)

    def test_shallow_grid_scrolls_before_wrapped_descriptions_clip(self):
        from dockmoid_app import theme

        self.addCleanup(self.app.setPalette, self.app.palette())
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        theme.apply(self.app, "dark")
        self.panel.resize(1340, 310)
        self.panel.set_results([dict(Name=str(i), Description="word " * 100) for i in range(8)])
        card = self.buttons()["Select 0"]
        self.app.processEvents()
        summary = next(label for label in card.findChildren(QLabel) if label.text().startswith("word"))
        self.assertGreaterEqual(summary.height(), 2 * summary.fontMetrics().height())
        self.assertGreater(self.panel.findChild(QScrollArea).verticalScrollBar().maximum(), 0)
