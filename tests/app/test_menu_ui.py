import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dockmoid_app import artwork, menu_ui
from dockmoid_app.engine import Engine
from dockmoid_app.service_icons import ServiceIcons
from PySide6.QtCore import QEvent, QSettings, Qt, QThreadPool
from PySide6.QtGui import QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QPushButton,
)
from shiboken6 import isValid


class MenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def browse(self, picker):
        picker.findChild(QPushButton, "browseIcon").click()
        self.assertTrue(QThreadPool.globalInstance().waitForDone(2000))
        self.app.processEvents()

    def dispose(self, widget):
        destroyed = []
        widget.destroyed.connect(lambda: destroyed.append(True))
        widget.close()
        widget.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertTrue(destroyed)

    def test_decorates_in_place_including_submenus_and_data_keys(self):
        menu = QMenu()
        self.addCleanup(self.dispose, menu)
        calls = []
        start = menu.addAction("&Start", lambda: calls.append("start"))
        stop = menu.addAction("Stop")
        stop.setDisabled(True)
        stop.setToolTip("Already stopped")
        stop.setIcon(artwork.brand_icon())
        icon_key = stop.icon().cacheKey()
        separator = menu.addSeparator()
        copy = menu.addMenu("Copy")
        for field in ("Name", "ID", "Image", "Project", "Service", "Ports"):
            copy.addAction(field)
            menu.addAction(f"Copy {field}")
        menu.addAction("Continue").setData("unpause")
        for title in (
            "Restart",
            "Pause",
            "Resume",
            "Update",
            "Apply Compose",
            "Diagnose container",
            "Overview",
            "Logs",
            "Health",
            "Events",
            "Refresh inspector",
            "Customize Service Icon",
            "Choose Icon…",
            "Use Automatic Icon",
        ):
            menu.addAction(title)
        before = menu.actions()
        menu_ui.decorate(menu)
        menu_ui.decorate(menu)
        self.assertEqual(menu.actions(), before)
        self.assertTrue(separator.icon().isNull())
        self.assertFalse(stop.isEnabled())
        self.assertEqual(stop.icon().cacheKey(), icon_key)
        self.assertEqual(stop.toolTip(), "Already stopped")
        for popup in (menu, copy):
            self.assertTrue(popup.toolTipsVisible())
            for action in popup.actions():
                if not action.isSeparator():
                    self.assertFalse(action.icon().isNull(), action.text())
                    self.assertNotEqual(
                        action.toolTip(), action.iconText(), action.text()
                    )
        start.trigger()
        self.assertEqual(calls, ["start"])

    def test_picker_actions_have_glyphs_and_menu_reserves_icon_space(self):
        picker = menu_ui.IconPicker(None, artwork.brand_icon(), has_custom=True)
        self.addCleanup(self.dispose, picker)
        for name in ("searchIcons", "browseIcon", "retryPreview", "restoreIcon"):
            button = picker.findChild(QPushButton, name)
            self.assertFalse(button.icon().isNull(), name)
            self.assertTrue(button.toolTip(), name)
        buttons = picker.findChild(QDialogButtonBox)
        self.assertEqual(
            buttons.buttonRole(picker.findChild(QPushButton, "restoreIcon")),
            QDialogButtonBox.ButtonRole.ResetRole,
        )
        for button in buttons.buttons():
            self.assertFalse(button.icon().isNull(), button.text())
        menu = QMenu()
        self.addCleanup(self.dispose, menu)
        start = menu.addAction("Start")
        start.setIconVisibleInMenu(False)
        submenu = menu.addMenu("Copy")
        menu_ui.decorate(menu)
        self.assertTrue(start.isIconVisibleInMenu())
        self.assertEqual(
            menu.actionGeometry(start).height(),
            menu.actionGeometry(submenu.menuAction()).height(),
        )

    def test_picker_destruction_invalidates_retained_icon_row(self):
        picker = menu_ui.IconPicker(None, artwork.brand_icon())
        icons = picker.findChild(QListWidget)
        icons.setCurrentRow(0)
        row = icons.selectedItems()[0]
        self.dispose(picker)
        self.assertFalse(isValid(row))

    def test_search_preview_and_accept_bundled_icon(self):
        picker = menu_ui.IconPicker(None, artwork.brand_icon())
        self.addCleanup(self.dispose, picker)
        search = picker.findChild(QLineEdit)
        icons = picker.findChild(QListWidget)
        mode = picker.findChild(QComboBox)
        preview = picker.findChild(QLabel, "iconPreview")
        buttons = picker.findChild(QDialogButtonBox)
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        for widget in (search, icons, mode, preview):
            self.assertTrue(widget.accessibleName())
        self.assertFalse(preview.pixmap().isNull())
        self.assertFalse(ok.isEnabled())
        self.assertEqual(picker.selected_path, "")
        self.assertTrue(picker.original)
        search.setText("PostgreSQL")
        matches = [
            icons.item(i) for i in range(icons.count()) if not icons.item(i).isHidden()
        ]
        self.assertEqual([item.text() for item in matches], ["postgresql"])
        icons.setCurrentItem(matches[0])
        original = preview.pixmap().toImage()
        mode.setCurrentIndex(1)
        self.assertNotEqual(preview.pixmap().toImage(), original)
        self.assertFalse(picker.original)
        search.setText("no match here")
        self.assertFalse(ok.isEnabled())
        search.clear()
        icons.setCurrentItem(matches[0])
        self.assertEqual(picker.result(), QDialog.DialogCode.Rejected)
        ok.click()
        self.assertEqual(picker.result(), QDialog.DialogCode.Accepted)
        path = Path(picker.selected_path)
        self.assertTrue(path.is_absolute() and path.is_file())
        self.assertEqual(path.parts[-3:], ("assets", "library", "postgresql.svg"))

    def test_browse_validates_local_images_and_cancel_discards_selection(self):
        picker = menu_ui.IconPicker(None, QIcon())
        self.addCleanup(self.dispose, picker)
        browse = picker.findChild(QPushButton, "browseIcon")
        self.assertIsNotNone(browse)
        buttons = picker.findChild(QDialogButtonBox)
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        with (
            TemporaryDirectory() as directory,
            patch("PySide6.QtWidgets.QFileDialog.getOpenFileName") as choose,
        ):
            image = QPixmap(25, 40)
            image.fill()
            for suffix in ("png", "webp"):
                path = str(Path(directory, f"local.{suffix}"))
                self.assertTrue(image.save(path))
                choose.return_value = (path, "")
                self.browse(picker)
                self.assertEqual(picker.selected_path, path)
                self.assertTrue(ok.isEnabled())
            choose.return_value = ("", "")
            self.browse(picker)
            self.assertEqual(picker.selected_path, path)
            bad = Path(directory, "bad.png")
            bad.write_bytes(b"invalid")
            for invalid in (
                str(bad),
                "https://invalid.example/icon.svg",
                str(bad.with_suffix(".jpg")),
            ):
                choose.return_value = (invalid, "")
                self.browse(picker)
                self.assertFalse(ok.isEnabled())
                self.assertEqual(picker.selected_path, "")
            svg = str(artwork.BRAND_PATH.parents[1] / "assets/library/redis.svg")
            choose.return_value = (svg, "")
            self.browse(picker)
            self.assertEqual(picker.selected_path, svg)
            buttons.button(QDialogButtonBox.StandardButton.Cancel).click()
            self.assertEqual(picker.result(), QDialog.DialogCode.Rejected)
            self.assertEqual(picker.selected_path, "")

    def test_tab_into_library_does_not_choose_an_icon(self):
        picker = menu_ui.IconPicker(None, artwork.brand_icon())
        self.addCleanup(self.dispose, picker)
        picker.show()
        self.app.processEvents()
        icons = picker.findChild(QListWidget)
        icons.setFocus()
        self.app.processEvents()
        self.assertTrue(icons.hasFocus())
        self.assertEqual(picker.selected_path, "")
        picker.accept()
        self.assertTrue(picker.isVisible())

    def test_highlighted_menu_glyph_contrasts_with_link_background(self):
        menu = QMenu()
        self.addCleanup(self.dispose, menu)
        action = menu.addAction("Start")
        menu_ui.decorate(menu)
        icon = action.icon()
        self.assertNotEqual(
            icon.pixmap(16, 16).toImage(),
            icon.pixmap(16, 16, QIcon.Mode.Active).toImage(),
        )

    def test_browse_rejects_unsafe_images_before_decoding(self):
        picker = menu_ui.IconPicker(None, artwork.brand_icon())
        self.addCleanup(self.dispose, picker)
        with (
            TemporaryDirectory() as directory,
            patch("PySide6.QtWidgets.QFileDialog.getOpenFileName") as choose,
        ):
            root = Path(directory)
            blocked = root / "embedded.svg"
            blocked.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><filter id="f"/></svg>'
            )
            link = root / "link.svg"
            link.symlink_to(artwork._SERVICES["redis"])
            wide = root / "wide.png"
            image = QPixmap(4097, 16)
            image.fill()
            self.assertTrue(image.save(str(wide)))
            huge = root / "huge.png"
            huge.write_bytes(wide.read_bytes() + bytes(5 * 1024 * 1024))
            for path in (blocked, link, wide, huge):
                with self.subTest(path=path.name):
                    choose.return_value = (str(path), "")
                    with patch(
                        "PySide6.QtGui.QImageReader.read", return_value=QImage()
                    ) as decode:
                        self.browse(picker)
                        decode.assert_not_called()
                    self.assertEqual(picker.selected_path, "")

    def test_tinted_preview_matches_restored_icon_and_explains_color(self):
        picker = menu_ui.IconPicker(None, artwork.brand_icon())
        self.addCleanup(self.dispose, picker)
        mode = picker.findChild(QComboBox)
        preview = picker.findChild(QLabel, "iconPreview")
        with (
            TemporaryDirectory() as directory,
            patch.dict(os.environ, XDG_DATA_HOME=directory),
            patch("PySide6.QtWidgets.QFileDialog.getOpenFileName") as choose,
        ):
            path = str(Path(directory, "local.png"))
            image = QPixmap(100, 100)
            image.fill(QColor("red"))
            self.assertTrue(image.save(path))
            choose.return_value = (path, "")
            self.browse(picker)
            mode.setCurrentIndex(1)
            settings = QSettings(
                str(Path(directory, "desktop.ini")), QSettings.Format.IniFormat
            )
            icons = ServiceIcons(settings, Engine())
            record = {"Names": "sample"}
            icons.choose(record, picker.selected_path, picker.original)
            self.assertEqual(
                preview.pixmap().toImage(),
                icons.resolve(record).pixmap(64, 64).toImage(),
            )
            self.assertIn("text", mode.toolTip().lower())

    def test_filter_removes_stale_local_and_hidden_selections(self):
        picker = menu_ui.IconPicker(None, artwork.brand_icon())
        self.addCleanup(self.dispose, picker)
        search = picker.findChild(QLineEdit)
        icons = picker.findChild(QListWidget)
        with patch(
            "PySide6.QtWidgets.QFileDialog.getOpenFileName",
            return_value=(str(artwork.BRAND_PATH), ""),
        ):
            self.browse(picker)
        self.assertTrue(picker.selected_path)
        search.setText("redis")
        self.assertFalse(picker.selected_path)
        search.clear()
        icons.item(0).setSelected(True)
        self.assertTrue(picker.selected_path)
        search.setText("no such icon")
        search.clear()
        self.assertFalse(icons.selectedItems())
        self.assertFalse(picker.selected_path)
        picker.accept()
        self.assertEqual(picker.result(), QDialog.DialogCode.Rejected)

    def test_redecorate_refreshes_owned_glyphs_only_when_palette_changes(self):
        menu = QMenu()
        self.addCleanup(self.dispose, menu)
        owned = menu.addAction("Start")
        external = menu.addAction("Stop")
        external.setIcon(artwork.brand_icon())
        replaced = menu.addAction("Restart")
        menu_ui.decorate(menu)
        replaced.setIcon(artwork.brand_icon())
        keys = [action.icon().cacheKey() for action in menu.actions()]
        menu_ui.decorate(menu)
        self.assertEqual([action.icon().cacheKey() for action in menu.actions()], keys)
        palette = menu.palette()
        palette.setColor(palette.ColorRole.Link, QColor("#f48142"))
        palette.setColor(palette.ColorRole.Window, QColor("#114422"))
        menu.setPalette(palette)
        menu_ui.decorate(menu)
        self.assertEqual(
            owned.icon().pixmap(16, 16).toImage(),
            artwork.glyph("play", QColor("#f48142")).pixmap(16, 16).toImage(),
        )
        self.assertEqual(
            owned.icon().pixmap(16, 16, QIcon.Mode.Active).toImage(),
            artwork.glyph("play", QColor("#114422")).pixmap(16, 16).toImage(),
        )
        self.assertEqual(
            [external.icon().cacheKey(), replaced.icon().cacheKey()], keys[1:]
        )

    def test_dark_picker_rows_center_original_logos_on_contrasting_backing(self):
        picker = menu_ui.IconPicker(None, artwork.brand_icon())
        self.addCleanup(self.dispose, picker)
        palette = picker.palette()
        for role in (palette.ColorRole.Window, palette.ColorRole.Base):
            palette.setColor(role, QColor("#202020"))
        picker.setPalette(palette)
        picker.show()
        icons = picker.findChild(QListWidget)
        picker.findChild(QLineEdit).setText("heimdall")
        item = icons.findItems("heimdall", Qt.MatchFlag.MatchExactly)[0]
        icons.setCurrentItem(item)
        self.app.processEvents()
        row = icons.visualItemRect(item)
        self.assertGreaterEqual(row.height(), 40)
        self.assertEqual(icons.iconSize().height(), 28)
        rendered = icons.viewport().grab(row).toImage()
        light = [
            (x, y)
            for x in range(55)
            for y in range(row.height())
            if rendered.pixelColor(x, y).lightness() > 180
        ]
        self.assertTrue(light)
        self.assertAlmostEqual(
            sum(y for _, y in light) / len(light), row.center().y(), delta=3
        )
        preview = picker.findChild(QLabel, "iconPreview")
        self.assertGreater(preview.grab().toImage().pixelColor(5, 36).lightness(), 180)
        self.assertTrue(picker.original)
        self.assertLess(preview.pixmap().toImage().pixelColor(32, 32).lightness(), 100)
