import threading
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt, QThreadPool
from PySide6.QtGui import QImage, QImageReader
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
)

from dockmoid_app import artwork, icon_sources, menu_ui

SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">'
    b'<circle cx="32" cy="32" r="25" fill="red"/></svg>'
)


class PickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.lookup = self.enterContext(patch.object(icon_sources, "search"))
        self.fetch = self.enterContext(patch.object(icon_sources, "fetch_icon"))

    def open_picker(self, **kwargs):
        self.dialog = menu_ui.IconPicker(None, artwork.brand_icon(), **kwargs)
        self.addCleanup(self.dispose)
        self.dialog.show()
        self.app.processEvents()
        self.source = self.dialog.findChild(QComboBox, "iconSource")
        self.submit = self.dialog.findChild(QPushButton, "searchIcons")
        self.preview = self.dialog.findChild(QLabel, "iconPreview")
        self.status = self.dialog.findChild(QLabel, "searchStatus")
        self.search = self.dialog.findChild(QLineEdit)
        self.rows = self.dialog.findChild(QListWidget)
        self.ok = self.dialog.findChild(QDialogButtonBox).button(
            QDialogButtonBox.StandardButton.Ok
        )

    def dispose(self):
        if self.dialog is None:
            return
        self.dialog.close()
        self.dialog.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_restore_automatic_replaces_pending_choice(self):
        self.open_picker(has_custom=True)
        QTest.keyClicks(self.search, "redis")
        self.rows.setFocus()
        QTest.keyClick(self.rows, Qt.Key.Key_Home)
        self.assertTrue(self.dialog.selected_path)
        restore = self.dialog.findChild(QPushButton, "restoreIcon")
        restore.setFocus()
        QTest.keyClick(restore, Qt.Key.Key_Return)
        self.assertEqual(self.dialog.result(), QDialog.DialogCode.Accepted)
        self.assertTrue(self.dialog.remove_requested)
        self.assertEqual(self.dialog.selected_path, "")
        self.assertIsNone(self.dialog.selected_remote)
        self.assertEqual(self.dialog.remote_data, b"")

    def wait_for(self, condition):
        for _ in range(200):
            if condition():
                return
            QTest.qWait(10)
        self.fail("Timed out waiting for picker")

    def visible_rows(self):
        rows = (self.rows.item(i) for i in range(self.rows.count()))
        return [row for row in rows if not row.isHidden()]

    def test_only_explicit_search_queries_providers_and_balances_results(self):
        workers = []

        def lookup(source, query, limit=60):
            workers.append(threading.current_thread())
            return [
                icon_sources.Icon(source, f"{query}{i}", "https://example.org/icon.svg")
                for i in range(2)
            ]

        self.lookup.side_effect = lookup
        self.open_picker()
        self.assertIsNone(self.dialog.findChild(QPushButton, "restoreIcon"))
        source = self.source
        self.assertIsNotNone(source)
        self.assertTrue(source.accessibleName())
        self.assertEqual(source.currentText(), "All sources")
        QTest.keyClicks(self.search, "redis")
        self.assertIn("redis", [row.text() for row in self.visible_rows()])
        self.lookup.assert_not_called()
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(self.submit.isEnabled)
        self.assertEqual(len(workers), 7)
        self.assertNotIn(threading.current_thread(), workers)
        online = [row.text() for row in self.visible_rows() if row.text() != "redis"]
        self.assertEqual(len(online), 14)
        for row, provider in zip(online[:7], icon_sources.SOURCES):
            self.assertIn(provider, row)
            self.assertIn("redis0", row)
        self.fetch.assert_not_called()
        source.setCurrentText("Bundled")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.assertEqual(self.lookup.call_count, 7)
        self.assertEqual([row.text() for row in self.visible_rows()], ["redis"])

    def click_row(self, index):
        row = self.visible_rows()[index]
        QTest.mouseClick(
            self.rows.viewport(),
            Qt.MouseButton.LeftButton,
            pos=self.rows.visualItemRect(row).center(),
        )

    def test_remote_rows_only_replace_placeholders_after_selection(self):
        self.lookup.return_value = [
            icon_sources.Icon("SVGL", name, "https://example.org/icon.svg")
            for name in ("Deemix", "Deemix alternate")
        ]
        self.fetch.return_value = SVG
        self.open_picker()
        self.source.setCurrentText("SVGL")
        QTest.keyClicks(self.search, "deemix")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(self.submit.isEnabled)
        first, second = self.visible_rows()
        self.dialog.grab()
        self.fetch.assert_not_called()
        self.assertFalse(first.icon().isNull())
        placeholder = first.icon().pixmap(28).toImage()
        self.assertIn("SVGL", first.toolTip())
        row = self.rows.viewport().grab(self.rows.visualItemRect(first)).toImage()
        badge = {
            row.pixelColor(x, y).rgba()
            for x in range(row.width() - 60, row.width() - 10)
            for y in range(8, row.height() - 8)
        }
        self.assertGreater(len(badge), 2)
        self.rows.setFocus()
        self.fetch.assert_not_called()
        QTest.keyClick(self.rows, Qt.Key.Key_Home)
        self.wait_for(self.ok.isEnabled)
        self.assertNotEqual(first.icon().pixmap(28).toImage(), placeholder)
        self.assertEqual(second.icon().pixmap(28).toImage(), placeholder)
        self.assertEqual(self.dialog.findChild(QLabel, "sectionTitle").text(), "Deemix")
        self.assertIn("License unknown", self.dialog.findChild(QLabel, "caption").text())
        QTest.keyClick(self.rows, Qt.Key.Key_Down)
        self.wait_for(self.ok.isEnabled)
        QTest.keyClick(self.rows, Qt.Key.Key_Up)
        self.assertEqual(self.dialog.selected_remote, self.lookup.return_value[0])
        self.assertEqual(self.fetch.call_count, 2)
        QTest.keyClick(self.rows, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(self.search.hasFocus())

    def test_search_and_preview_reflow_without_overflow(self):
        self.open_picker(has_custom=True)
        font = self.dialog.font()
        font.setPointSize(12)
        self.dialog.setFont(font)
        for width in (360, 600, 960, 360):
            self.dialog.resize(width, 460)
            self.app.processEvents()
            self.assertEqual(self.dialog.width(), width)
            self.assertAlmostEqual(
                self.search.geometry().center().y(),
                self.submit.geometry().center().y(), delta=1,
            )
            card = self.preview.parentWidget()
            self.assertFalse(card.geometry().intersects(self.rows.geometry()))
            if width == 360:
                self.assertGreater(self.source.y(), self.search.y())
            else:
                self.assertAlmostEqual(
                    self.source.geometry().center().y(),
                    self.search.geometry().center().y(), delta=1,
                )
            preview = self.preview.mapTo(self.dialog, self.preview.rect().center())
            if width == 960:
                title = self.dialog.findChild(QLabel, "sectionTitle")
                self.assertLess(title.y() - self.preview.geometry().bottom(), 24)
                self.assertLess(self.rows.width(), width - 200)
                self.assertGreater(preview.x(), self.rows.geometry().right())
            else:
                self.assertGreater(preview.y(), self.rows.geometry().bottom())
            self.assertEqual(self.rows.horizontalScrollBar().maximum(), 0)

    def test_preview_validates_before_acceptance_and_retries_only_selection(self):
        icon = icon_sources.Icon(
            "SVGL", "Orbit", "https://example.org/orbit.svg", "MIT"
        )
        self.lookup.return_value = [icon]
        workers = []

        def fetch(choice):
            workers.append(threading.current_thread())
            return b"invalid" if len(workers) == 1 else SVG

        self.fetch.side_effect = fetch
        self.open_picker()
        self.source.setCurrentText("SVGL")
        QTest.keyClicks(self.search, "orbit")
        QTest.mouseClick(self.submit, Qt.MouseButton.LeftButton)
        self.wait_for(self.submit.isEnabled)
        self.assertEqual(self.lookup.call_count, 1)
        self.assertEqual(self.lookup.call_args.args[:2], ("SVGL", "orbit"))
        self.click_row(0)
        self.assertIn("Loading", self.preview.accessibleName())
        retry = self.dialog.findChild(QPushButton, "retryPreview")
        self.wait_for(retry.isVisible)
        self.assertFalse(self.ok.isEnabled())
        self.assertIsNone(self.dialog.selected_remote)
        self.assertIn("failed", self.preview.accessibleName())
        QTest.mouseClick(retry, Qt.MouseButton.LeftButton)
        self.wait_for(self.ok.isEnabled)
        self.assertEqual(len(workers), 2)
        self.assertNotIn(threading.current_thread(), workers)
        self.fetch.assert_called_with(icon)
        for text in ("Orbit", "SVGL", "MIT"):
            self.assertIn(text, self.preview.accessibleName())
        before = self.preview.pixmap().toImage()
        QTest.keyClick(self.dialog.findChild(QComboBox, "iconColors"), Qt.Key.Key_Down)
        self.assertNotEqual(before, self.preview.pixmap().toImage())
        self.assertFalse(self.dialog.original)
        QTest.mouseClick(self.ok, Qt.MouseButton.LeftButton)
        self.assertEqual(self.dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(self.dialog.selected_remote, icon)
        self.assertEqual(self.dialog.remote_data, SVG)
        self.assertEqual(self.dialog.selected_path, "")
        self.assertFalse(self.dialog.remove_requested)

    def test_partial_and_failed_search_can_retry_and_distinguish_empty(self):
        def lookup(source, query, limit=60):
            if source == "SVGL":
                raise OSError("unavailable")
            return [icon_sources.Icon(source, query, "https://example.org/icon.png")]

        self.lookup.side_effect = lookup
        self.open_picker()
        QTest.keyClicks(self.search, "orbit")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(self.submit.isEnabled)
        self.assertIn("6 online", self.status.text())
        self.assertIn("SVGL", self.status.text())
        self.assertIn("failed", self.status.text())
        self.assertIn("Retry", self.submit.text())
        self.lookup.reset_mock()
        self.lookup.side_effect = None
        self.lookup.return_value = []
        QTest.mouseClick(self.submit, Qt.MouseButton.LeftButton)
        self.wait_for(self.submit.isEnabled)
        self.lookup.assert_called_once_with("SVGL", "orbit", limit=60)
        self.assertEqual(len(self.visible_rows()), 6)
        self.lookup.side_effect = lookup
        self.source.setCurrentText("SVGL")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(self.submit.isEnabled)
        self.assertIn("failed", self.status.text())
        self.assertNotIn("No matches", self.status.text())
        self.lookup.side_effect = None
        self.lookup.return_value = []
        QTest.mouseClick(self.submit, Qt.MouseButton.LeftButton)
        self.wait_for(self.submit.isEnabled)
        self.assertIn("No matches", self.status.text())
        self.assertNotIn("failed", self.status.text())
        self.assertFalse(self.ok.isEnabled())

    def delayed(self, result):
        release = threading.Event()
        started = threading.Event()
        self.addCleanup(release.set)

        def work(*args, **kwargs):
            started.set()
            release.wait(3)
            return result

        def finish():
            release.set()
            self.assertTrue(QThreadPool.globalInstance().waitForDone(2000))
            self.assertTrue(menu_ui.catalogue_pool().waitForDone(2000))
            self.assertTrue(menu_ui.preview_pool().waitForDone(2000))
            self.app.processEvents()

        return work, started.is_set, finish

    def test_closed_picker_ignores_late_search(self):
        icon = icon_sources.Icon("SVGL", "Orbit", "https://example.org/orbit.svg")
        self.lookup.side_effect, started, finish = self.delayed([icon])
        self.open_picker()
        self.source.setCurrentText("SVGL")
        QTest.keyClicks(self.search, "orbit")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(started)
        self.assertIn("Searching", self.status.text())
        QTest.keyClick(self.search, Qt.Key.Key_Escape)
        self.assertFalse(self.dialog.isVisible())
        finish()
        self.assertEqual(self.visible_rows(), [])

    def test_changed_query_and_bundled_selection_ignore_late_responses(self):
        icon = icon_sources.Icon("SVGL", "Orbit", "https://example.org/orbit.svg")
        self.lookup.side_effect, started, finish = self.delayed([icon])
        self.open_picker()
        self.source.setCurrentText("SVGL")
        QTest.keyClicks(self.search, "orb")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(started)
        QTest.keyClicks(self.search, "it")
        finish()
        self.assertEqual(self.visible_rows(), [])
        self.lookup.side_effect = None
        self.lookup.return_value = [icon]
        self.fetch.side_effect, started, finish = self.delayed(b"invalid")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(self.submit.isEnabled)
        self.click_row(0)
        self.wait_for(started)
        self.source.setCurrentText("Bundled")
        self.search.selectAll()
        QTest.keyClicks(self.search, "redis")
        self.click_row(0)
        finish()
        self.assertEqual(self.dialog.selected_path, str(artwork._SERVICES["redis"]))
        self.assertTrue(self.ok.isEnabled())
        self.assertIsNone(self.dialog.selected_remote)

    def test_enter_on_selected_row_applies_without_searching(self):
        self.open_picker()
        QTest.keyClicks(self.search, "redis")
        self.rows.setFocus()
        QTest.keyClick(self.rows, Qt.Key.Key_Home)
        QTest.keyClick(self.rows, Qt.Key.Key_Return)
        self.assertEqual(self.dialog.result(), QDialog.DialogCode.Accepted)
        self.lookup.assert_not_called()

    def test_long_metadata_keeps_retry_and_actions_in_compact_and_wide_layouts(self):
        name = "long-name" * 15
        icon = icon_sources.Icon(
            "SVGL", name, "https://example.org/icon.svg", "CC BY 4.0"
        )
        self.lookup.return_value = [icon]
        self.fetch.side_effect = OSError("unavailable")
        self.open_picker(has_custom=True)
        self.source.setCurrentText("SVGL")
        QTest.keyClicks(self.search, "long")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(self.submit.isEnabled)
        self.click_row(0)
        retry = self.dialog.findChild(QPushButton, "retryPreview")
        self.wait_for(retry.isVisible)
        self.assertIn(name, self.preview.accessibleName())
        for width in (360, 900):
            self.dialog.resize(width, 460)
            self.app.processEvents()
            self.assertEqual(self.dialog.grab().deviceIndependentSize().width(), width)
            self.assertGreaterEqual(self.rows.viewport().height(), 4 * 44)
            for button in (retry, self.ok, self.submit):
                self.assertTrue(button.isVisible())
                self.assertGreaterEqual(button.height(), 24)

    def test_cancel_discards_pending_download_even_if_it_succeeds(self):
        icon = icon_sources.Icon("SVGL", "Orbit", "https://example.org/orbit.svg")
        self.lookup.return_value = [icon]
        self.fetch.side_effect, started, finish = self.delayed(SVG)
        self.open_picker()
        self.source.setCurrentText("SVGL")
        QTest.keyClicks(self.search, "orbit")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(self.submit.isEnabled)
        self.click_row(0)
        self.wait_for(started)
        self.dialog.close()
        finish()
        self.assertEqual(self.dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual(self.dialog.remote_data, b"")
        self.assertIsNone(self.dialog.selected_remote)
        self.assertFalse(self.ok.isEnabled())

    def test_multiline_provider_fields_cannot_expand_dialog_or_hide_source(self):
        name = "Orbit\tLogo\r\n" * 100
        license = "MIT\u2028License\n" * 100
        icon = icon_sources.Icon(
            "Detain SVG Logos", name, "https://example.org/a.svg", license
        )
        self.lookup.return_value = [icon]
        self.fetch.side_effect = OSError("unavailable")
        self.open_picker(has_custom=True)
        font = self.dialog.font()
        font.setPointSize(12)
        self.dialog.setFont(font)
        self.dialog.resize(360, 460)
        self.source.setCurrentText(icon.source)
        QTest.keyClicks(self.search, "orbit")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(self.submit.isEnabled)
        self.rows.setCurrentItem(self.visible_rows()[0])
        retry = self.dialog.findChild(QPushButton, "retryPreview")
        self.wait_for(retry.isVisible)
        self.app.processEvents()
        self.assertEqual(retry.accessibleName(), "Retry preview")
        self.assertEqual(self.dialog.size().toTuple(), (360, 460))
        row = self.visible_rows()[0]
        self.assertIn("Orbit Logo", row.text())
        self.assertIn(icon.source, row.text())
        self.assertLess(len(row.text()), 200)
        self.assertEqual(len(row.text().splitlines()), 1)
        self.assertLessEqual(self.rows.visualItemRect(row).height(), 50)
        details = self.preview.accessibleName()
        self.assertLess(len(details), 360)
        self.assertLessEqual(len(details.splitlines()), 2)
        for field in ("Preview failed", "Orbit Logo", icon.source, "MIT License"):
            self.assertIn(field, details)
        for button in (retry, self.dialog.findChild(QPushButton, "restoreIcon")):
            self.assertTrue(button.isVisible())
            self.assertGreaterEqual(button.width(), button.minimumSizeHint().width())
        self.assertGreaterEqual(self.rows.viewport().height(), 176)

    def test_loading_remains_interactive_during_decode_and_discards_stale_success(self):
        icon = icon_sources.Icon("SVGL", "Orbit", "https://example.org/orbit.svg")
        self.lookup.return_value = [icon]
        self.fetch.return_value = SVG
        self.open_picker()
        self.source.setCurrentText("SVGL")
        QTest.keyClicks(self.search, "orbit")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(self.submit.isEnabled)
        wait, started, finish = self.delayed(None)
        read = QImageReader.read
        workers = []

        def slow_read(reader):
            workers.append(threading.current_thread())
            if workers[-1] is not threading.main_thread():
                wait()
            return read(reader)

        with patch.object(QImageReader, "read", slow_read):
            self.click_row(0)
            self.wait_for(lambda: bool(workers))
            self.assertNotIn(threading.main_thread(), workers)
            self.wait_for(started)
            self.assertIn("Loading", self.preview.accessibleName())
            self.assertFalse(self.ok.isEnabled())
            self.assertIsNone(self.dialog.prepared_icon)
            QTest.keyClicks(self.search, "s")
            self.assertEqual(self.search.text(), "orbits")
            finish()
        self.assertFalse(self.ok.isEnabled())
        self.assertIsNone(self.dialog.prepared_icon)
        self.assertIsNone(self.dialog.selected_remote)
        self.assertEqual(self.dialog.remote_data, b"")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(self.submit.isEnabled)
        self.click_row(0)
        self.wait_for(self.ok.isEnabled)
        self.assertIsInstance(self.dialog.prepared_icon.preview, QImage)
        self.assertEqual(self.dialog.prepared_icon.icon, icon)

    def test_picker_can_be_destroyed_while_downloading(self):
        icon = icon_sources.Icon("SVGL", "Orbit", "https://example.org/orbit.svg")
        self.lookup.return_value = [icon]
        self.fetch.side_effect, started, finish = self.delayed(SVG)
        self.open_picker()
        destroyed = threading.Event()
        self.dialog.destroyed.connect(destroyed.set)
        self.source.setCurrentText("SVGL")
        QTest.keyClicks(self.search, "orbit")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(self.submit.isEnabled)
        self.click_row(0)
        self.wait_for(started)
        self.dispose()
        self.dialog = None
        self.assertTrue(destroyed.is_set())
        finish()

    @contextmanager
    def occupied_pool(self, pool):
        capacity = pool.maxThreadCount()
        pool.setMaxThreadCount(1)
        blocked, started, finish = self.delayed(None)
        try:
            pool.start(blocked)
            self.wait_for(started)
            yield
        finally:
            pool.setMaxThreadCount(capacity)
            finish()

    def test_queued_search_is_cancelled_on_query_source_close_or_destruction(self):
        for action in ("query", "source", "close", "delete"):
            with self.subTest(action=action):
                self.open_picker()
                self.lookup.return_value = []
                with self.occupied_pool(menu_ui.catalogue_pool()):
                    QTest.keyClicks(self.search, "orbit")
                    QTest.keyClick(self.search, Qt.Key.Key_Return)
                    self.assertIn("Searching", self.status.text())
                    if action == "query":
                        QTest.keyClicks(self.search, "s")
                    elif action == "source":
                        self.source.setCurrentText("SVGL")
                    elif action == "close":
                        self.dialog.close()
                    else:
                        self.dialog.deleteLater()
                        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                        self.dialog = None
                self.lookup.assert_not_called()
                self.dispose()
                self.dialog = None

    def test_queued_previews_only_fetch_the_current_selection(self):
        icons = [
            icon_sources.Icon("SVGL", name, "https://example.org/icon.svg")
            for name in ("Orbit", "Orbit 2", "Orbit 3")
        ]
        self.lookup.return_value = icons
        self.fetch.return_value = SVG
        self.open_picker()
        self.source.setCurrentText("SVGL")
        QTest.keyClicks(self.search, "orbit")
        QTest.keyClick(self.search, Qt.Key.Key_Return)
        self.wait_for(self.submit.isEnabled)
        with self.occupied_pool(menu_ui.preview_pool()):
            self.click_row(0)
            self.assertIn("Loading", self.preview.accessibleName())
            self.click_row(1)
        self.wait_for(self.ok.isEnabled)
        self.fetch.assert_called_once_with(icons[1])
        self.assertEqual(self.dialog.selected_remote, icons[1])
        with self.occupied_pool(menu_ui.preview_pool()):
            self.click_row(2)
            self.assertIn("Loading", self.preview.accessibleName())
            self.dialog.close()
        self.fetch.assert_called_once_with(icons[1])

    def test_stalled_catalogues_and_busy_hub_do_not_starve_previews(self):
        icon = icon_sources.Icon("theSVG", "Orbit", "https://example.org/orbit.svg")
        hub = QThreadPool.globalInstance()
        self.addCleanup(hub.setMaxThreadCount, hub.maxThreadCount())
        hub.setMaxThreadCount(1)
        blocked, started, finish = self.delayed([])
        hub.start(blocked)
        self.wait_for(started)
        stalled = threading.Event()

        def lookup(source, query, limit=60):
            if source == icon.source:
                return [icon]
            stalled.set()
            return blocked()

        self.lookup.side_effect = lookup
        self.fetch.return_value = SVG
        self.open_picker()
        try:
            QTest.keyClicks(self.search, "orbit")
            QTest.keyClick(self.search, Qt.Key.Key_Return)
            self.wait_for(lambda: stalled.is_set() and self.visible_rows())
            self.assertFalse(self.submit.isEnabled())
            self.click_row(0)
            self.wait_for(self.ok.isEnabled)
            self.assertEqual(self.dialog.selected_remote, icon)
            self.assertFalse(self.submit.isEnabled())
            self.dialog.close()
        finally:
            finish()
