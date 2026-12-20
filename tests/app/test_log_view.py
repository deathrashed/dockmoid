import os
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QAbstractButton, QLabel, QLineEdit, QPlainTextEdit

from dockmoid_app.log_view import LogView
from dockmoid_app.theme import TIGHT


Key = Qt.Key
Mod = Qt.KeyboardModifier
STAMP = "2026-12-19T20:00:00.413829116Z"


class LogViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication(["log-view-test"])

    def setUp(self):
        self.view = LogView()
        self.addCleanup(self.view.close)
        self.editor = self.view.editor
        self.search = self.view.findChild(QLineEdit)
        self.view.resize(300, 340)
        self.view.show()
        self.app.processEvents()

    def button(self, name):
        return next(b for b in self.view.findChildren(QAbstractButton) if b.accessibleName() == name)

    def press(self, name):
        button = self.button(name)
        button.setFocus()
        QTest.keyClick(button, Key.Key_Space)

    def test_plain_display_and_reversible_time(self):
        raw = (f"{STAMP} \x1b[32mINFO\x1b[0m \x1b]8;;https://example.invalid\x1b\\<open>\x1b]8;;\x07\r\n"
               f"2026-12-19T22:00:01+02:00 \x9b31mWARN\x9b0m\n  payload {STAMP}\tλ\x00")
        self.view.set_logs(raw)
        short = f"20:00:00 INFO <open>\n22:00:01 WARN\n  payload {STAMP}\tλ"
        self.assertEqual(self.editor.objectName(), "viewer")
        self.assertTrue(self.editor.isReadOnly())
        self.editor.setFocus()
        QTest.keyClicks(self.editor, "oops")
        self.assertEqual(self.editor.toPlainText(), short)
        self.press("Full timestamps")
        self.assertEqual(self.editor.toPlainText(), short.replace("20:00:00", STAMP, 1).replace(
            "22:00:01", "2026-12-19T22:00:01+02:00"))
        self.press("Full timestamps")
        self.assertEqual(self.editor.toPlainText(), short)

    def test_keyboard_find_wraps_both_ways_and_stays_local(self):
        outside = []
        QShortcut(QKeySequence("Ctrl+F"), self.view, activated=lambda: outside.append(True))
        self.view.set_logs("First hit\nother\nlast HIT")
        self.editor.setFocus()
        QTest.keyClick(self.editor, Key.Key_F, Mod.ControlModifier)
        self.assertTrue(self.search.hasFocus())
        self.assertFalse(outside)
        QTest.keyClicks(self.search, "hit")
        for modifiers, expected in ((Mod.NoModifier, "hit"), (Mod.NoModifier, "HIT"),
                                    (Mod.NoModifier, "hit"), (Mod.ShiftModifier, "HIT")):
            QTest.keyClick(self.search, Key.Key_Return, modifiers)
            self.assertEqual(self.editor.textCursor().selectedText(), expected)
        QTest.keyClicks(self.search, "missing")
        QTest.keyClick(self.search, Key.Key_Return)
        self.assertFalse(self.editor.textCursor().hasSelection())
        self.assertIn("No match", self.view.counts.text())
        QTest.keyClick(self.search, Key.Key_Escape)
        self.assertTrue(self.editor.hasFocus())
        self.assertEqual(self.search.text(), "")

    def test_severity_navigation_and_reset(self):
        self.view.set_logs("notice error\n\x1b[31mFATAL bad\nwarning\ntrace\ncritical stop\nterror")
        counts = self.view.findChild(QLabel, "caption")
        self.assertIs(counts, self.view.counts)
        self.assertEqual(counts.text(), "Err 2 · Warn 1 · Info 1 · Debug 1")
        for action, line in (("Next error", 1), ("Next error", 4), ("Next error", 1), ("Previous error", 4)):
            self.press(action)
            self.assertEqual(self.editor.textCursor().blockNumber(), line)
            self.assertEqual(self.editor.textCursor().selectedText(), "FATAL bad" if line == 1 else "critical stop")
        self.press("Wrap lines")
        self.press("Full timestamps")
        self.assertEqual(self.editor.textCursor().blockNumber(), 4)
        QTest.keyClicks(self.search, "stop")
        self.view.clear()
        self.assertEqual(self.search.text(), "")
        self.assertEqual(self.editor.toPlainText(), "")
        self.assertFalse(self.button("Next error").isEnabled())
        self.view.set_logs(f"{STAMP} info ok")
        self.assertTrue(self.editor.toPlainText().startswith(STAMP))
        self.assertEqual(self.editor.lineWrapMode(), QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.assertEqual(counts.text(), "Err 0 · Warn 0 · Info 1 · Debug 0")

    def test_toggle_keeps_scrolled_line_and_replacement_forgets_old_results(self):
        self.view.set_logs("\n".join(f"{STAMP} ERROR message {i}" for i in range(100)))
        self.editor.verticalScrollBar().setValue(42)
        self.press("Full timestamps")
        self.assertEqual(self.editor.firstVisibleBlock().blockNumber(), 42)
        QTest.keyClicks(self.search, "message")
        self.press("Next match")
        self.assertEqual(self.editor.textCursor().selectedText(), "message")
        self.view.set_logs("info replacement")
        self.assertFalse(self.button("Next match").isEnabled())
        self.assertFalse(self.button("Previous error").isEnabled())

    def test_gutter_digits_match_editor_after_runtime_font_changes(self):
        editor = self.editor
        self.view.set_logs("\n".join(map(str, range(1, 151))))
        gutter = editor.gutter
        large = self.view.font()
        large.setPointSize(20)
        gutter.setFont(large)
        for size in (10, 19, 11):
            with self.subTest(size=size):
                font = editor.font()
                font.setPointSize(size)
                editor.setFont(font)
                editor.verticalScrollBar().setValue(118)
                self.app.processEvents()
                self.assertEqual(editor.firstVisibleBlock().blockNumber(), 118)
                self.assertAlmostEqual(gutter.width(), editor.fontMetrics().horizontalAdvance("119") + 2 * TIGHT, delta=2)
                self.assertEqual(gutter.width(), editor.viewportMargins().left())
                height = editor.cursorRect(QTextCursor(editor.firstVisibleBlock().next())).top()

                def ink(widget):
                    image = widget.grab().toImage()
                    background = image.pixel(0, 0)
                    points = [(x, y) for y in range(round(height * image.devicePixelRatio()))
                              for x in range(image.width()) if image.pixel(x, y) != background]
                    self.assertTrue(points)
                    xs, ys = zip(*points)
                    self.assertGreater(min(xs), 0)
                    return max(xs) - min(xs), min(ys), max(ys)

                for actual, expected in zip(ink(gutter), ink(editor.viewport())):
                    self.assertAlmostEqual(actual, expected, delta=2)

    def test_scrolling_into_wrapped_block_numbers_only_next_start(self):
        self.view.set_logs("x" * 150 + "\n" + "next\n" * 30)
        self.press("Wrap lines")
        self.editor.verticalScrollBar().setValue(1)
        self.app.processEvents()
        block = self.editor.firstVisibleBlock()
        self.assertEqual(block.blockNumber(), 0)
        self.assertLess(self.editor.cursorRect(QTextCursor(block)).top(), 0)
        image = self.editor.gutter.grab().toImage()
        start = self.editor.cursorRect(QTextCursor(block.next()))
        top = round(start.top() * image.devicePixelRatio())
        bottom = round((start.bottom() + 1) * image.devicePixelRatio())
        self.assertTrue(0 < top < bottom <= image.height())
        rows = [y for y in range(bottom) if any(image.pixel(x, y) != image.pixel(0, 0) for x in range(image.width()))]
        self.assertTrue(rows)
        self.assertGreaterEqual(min(rows), top)
    def test_compact_and_wide_gutter_and_controls(self):
        text = "\n".join(["ERROR " + "x" * 130] * 150)
        self.view.set_logs(text)
        gutter = self.editor.gutter
        self.press("Wrap lines")
        for width in (300, 850, 300):
            self.view.resize(width, 340)
            self.app.processEvents()
            self.assertEqual(self.view.width(), width)
            self.assertGreaterEqual(self.search.width(), 100)
            self.assertEqual(self.editor.blockCount(), 150)
            self.assertEqual(self.editor.toPlainText(), text)
            self.assertGreater(self.editor.viewportMargins().left(), self.editor.fontMetrics().horizontalAdvance("150"))
            self.assertGreater(self.editor.viewport().height(), 140)
            self.assertEqual(self.editor.horizontalScrollBar().maximum(), 0)
            for b in self.view.findChildren(QAbstractButton):
                if b.isVisible():
                    self.assertTrue(b.accessibleName())
                    self.assertGreaterEqual(min(b.width(), b.height()), 24)
                    self.assertTrue(self.view.rect().contains(b.geometry()))
            self.assertEqual(gutter.geometry().right() + 1, self.editor.viewport().x())
            self.assertEqual(gutter.height(), self.editor.viewport().height())
            self.assertEqual(self.search.y() < self.button("Wrap lines").y() - 10, width == 300)
