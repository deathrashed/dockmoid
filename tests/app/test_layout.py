import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QRect, QSettings, QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLabel, QMessageBox, QPushButton, QScrollArea, QToolButton, QAbstractButton, QFrame, QStyleOptionViewItem, QTabWidget

from dockmoid_app.runner import CommandResult
from dockmoid_app.window import MainWindow, SettingsDialog


class LayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["layout-test"])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = QSettings(str(Path(directory.name) / "test.ini"), QSettings.Format.IniFormat)
        for name, value in (("QSettings", settings), ("MainWindow._write_autostart", None),
                            ("CommandRunner.run", None), ("QSystemTrayIcon.isSystemTrayAvailable", False)):
            stub = patch("dockmoid_app.window." + name, return_value=value)
            stub.start()
            self.addCleanup(stub.stop)
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        self.window = MainWindow(simulate=48)
        self.addCleanup(self.app.sendPostedEvents, self.window, QEvent.Type.DeferredDelete)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.poll_timer.stop)
        self.addCleanup(self.window.hide)
        self.window.resize(960, 620)
        self.window.show()
        self.window.poll_timer.stop()
        self.window.tray_timer.stop()
        self.settle()

    def settle(self):
        for _ in range(4):
            self.app.processEvents()

    def check_table(self, table):
        self.settle()
        self.assertTrue(table.isVisible())
        widths = [table.columnWidth(i) for i in range(table.model().columnCount())]
        self.assertEqual(sum(widths), table.viewport().width())
        self.assertGreater(min(widths), 0)
        self.assertEqual(table.horizontalScrollBar().maximum(), 0)
        return widths

    def choose(self, name="service-000"):
        w = self.window
        self.settle()
        row = next(item for item in w.inventory.findChildren(QAbstractButton)
                   if item.isVisible() and item.accessibleName() == name)
        w.inventory.ensureWidgetVisible(row)
        QTest.mouseClick(row, Qt.MouseButton.LeftButton)
        self.settle()
        self.assertEqual(w.current_container["Names"], name)

    def test_tray_prioritizes_problems_and_opens_exact_filtered_id(self):
        w = self.window
        rows = [dict(r, Names="same", State="running", Status="Up") for r in w.containers]
        rows[-1].update(Health="unhealthy", Service="caddy", Project="homelab")
        w._apply_container_rows(rows)
        for query in ("caddy", "homelab", rows[-1]["ID"]):
            w.search.setText(query)
            self.choose("same")
            self.assertEqual(w.current_container["ID"], rows[-1]["ID"])
        w.search.clear()
        QTest.keyClick(w, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(len(w.visible_records), 1)
        w.search.setText("missing")
        w.show_page("Activity")
        popup = w.quick_popup
        popup.list.itemActivated.emit(popup.list.item(0))
        self.settle()
        self.assertEqual(w.current_container["ID"], rows[-1]["ID"])
        self.assertTrue(w.overview.isVisible())
        self.assertFalse(popup.list.item(0).icon().isNull())

    def test_compact_inspector_keeps_clicked_row_in_view(self):
        w = self.window
        w.resize(880, 640)
        self.choose()
        row = next(b for b in w.inventory.findChildren(QAbstractButton) if b.accessibleName() == "service-000")
        self.assertFalse(row.visibleRegion().isEmpty())

    def test_responsive_inspector_keeps_explicit_position_sizes_and_tabs(self):
        w = self.window
        w.resize(880, 640)
        self.choose()
        self.assertEqual(w.split.orientation(), Qt.Orientation.Vertical)
        self.assertEqual(w.size(), QSize(880, 640))
        self.assertGreater(w.inventory.height(), 180)
        self.assertGreater(w.inspect_tabs.height(), 150)
        w.inspect_tabs.setCurrentWidget(w.log_view)
        w.resize(1500, 900)
        self.settle()
        self.assertEqual(w.split.orientation(), Qt.Orientation.Horizontal)
        self.assertGreater(w.inventory.width(), 820)
        self.assertGreater(w.inspector.width(), 500)
        self.assertTrue(w.logs_text.isVisible())
        w.split.setSizes([940, 548])
        sizes = w.split.sizes()
        w.refresh_containers()
        self.settle()
        self.assertEqual(w.split.sizes(), sizes)
        w.positions[1].trigger()
        for width in (880, 1500):
            w.resize(width, 640)
            self.settle()
            self.assertEqual(w.split.orientation(), Qt.Orientation.Vertical)
        w.positions[0].trigger()
        w.resize(880, 640)
        w.apply_preferences("dark")
        self.settle()
        self.assertEqual(w.split.orientation(), Qt.Orientation.Horizontal)
        self.assertEqual(w.size(), QSize(880, 640))
        tabs = w.inspect_tabs.tabBar()
        self.assertLess(tabs.y(), w.logs_text.mapTo(w.inspect_tabs, w.logs_text.rect().topLeft()).y())
        self.assertTrue(tabs.rect().contains(tabs.tabRect(3)))
        w.positions[2].trigger()
        w.resize(1500, 900)
        w.refresh_containers()
        self.settle()
        self.assertFalse(w.inspector.isVisible())

    def test_inspector_position_and_escape(self):
        w = self.window
        self.choose()
        self.assertTrue(w.inspector.isVisible())
        w.positions[1].trigger()
        self.settle()
        self.assertEqual(w.split.orientation(), Qt.Orientation.Vertical)
        self.assertGreater(w.inspector.width(), 900)
        w.positions[2].trigger()
        self.assertFalse(w.inspector.isVisible())
        w.positions[0].trigger()
        self.assertTrue(w.inspector.isVisible())
        QTest.keyClick(w, Qt.Key.Key_Escape)
        self.assertFalse(w.inspector.isVisible())
        self.assertIsNone(w.current_container)
        self.assertTrue(all(not value.text() for _, _, value in w.overview.fields.values()))

    def test_selected_service_name_fits_beside_state_after_resize(self):
        w = self.window
        self.choose()
        self.assertEqual(w.selected_title.text(), "service-000")
        name = "service-" * 8
        w._apply_container_rows([dict(w.current_container, Names=name)])
        self.settle()
        self.assertIn("…", w.selected_title.text())
        self.assertLess(w.selected_title.geometry().right(), w.state_pill.x())
        w.resize(1600, 940)
        self.settle()
        self.assertEqual(w.selected_title.accessibleName(), name)
        self.assertEqual(w.selected_title.toolTip(), name)
        w.split.setSizes([850, 746])
        self.settle()
        self.assertEqual(w.selected_title.text(), name)

    def test_long_selection_and_actions_fit_every_view(self):
        w = self.window
        name = "api-" * 55
        w._apply_container_rows([dict(row, Names=name) for row in w.containers])
        self.assertFalse(w.inspect_tabs.isVisible())
        self.assertGreater(w.inventory.width(), 900)
        self.choose(name)
        selected = w.current_container["ID"]
        for size in (QSize(960, 620), QSize(1600, 940), QSize(960, 620)):
            w.resize(size)
            for number in (2, 3, 4, 1):
                QTest.keyClick(w, getattr(Qt.Key, f"Key_{number}"), Qt.KeyboardModifier.ControlModifier)
                self.settle()
                self.assertEqual(w.inventory.isVisible(), number != 2)
                if number == 2:
                    widths = self.check_table(w.container_table)
                    self.assertGreater(widths[0], widths[-1])
                    self.assertTrue(w.container_table.selectionModel().hasSelection())
                self.assertEqual(w.current_container["ID"], selected)
                self.assertEqual(w.size(), size)
                self.assertEqual(w.selected_title.toolTip(), name)
                self.assertGreater(w.inspect_tabs.height(), 140)
                self.assertEqual(w.inspect_tabs.tabPosition(), QTabWidget.TabPosition.North)
                self.assertTrue(w.overview.isVisible())
                for button in w.action_buttons.values():
                    if isinstance(button, QPushButton) and button.isVisible():
                        self.assertGreaterEqual(button.width(), button.minimumSizeHint().width())
                    self.assertTrue(button.toolTip())
                    self.assertFalse(button.isEnabled())

    def test_only_displayed_actions_have_reasons_and_busy_reason_is_unique(self):
        w = self.window
        w.simulate = None
        self.choose()
        self.assertFalse(w.action_buttons["start"].isVisible())
        self.assertIn("Compose", w.action_reason.text())
        self.assertNotIn("pause", w.action_reason.text().lower())
        with patch("dockmoid_app.window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes) as ask:
            w.perform_action("stop")
        self.assertIn(w.current_container["Names"], ask.call_args.args[2])
        self.assertEqual(ask.call_args.args[-1], QMessageBox.StandardButton.No)
        self.assertEqual(w.action_reason.text().count("progress"), 1)

    def test_pages_and_tray_have_named_controls_and_portable_icons(self):
        w = self.window
        for page, button in w.nav_buttons.items():
            button.click()
            self.settle()
            self.assertTrue(button.isChecked())
            self.assertEqual(button.objectName(), "tool")
            self.assertFalse(button.icon().isNull())
            self.assertEqual(bool(w.pages.currentWidget().findChild(QLabel, "pageTitle")), page != "Containers")
            self.assertEqual(w.size(), QSize(960, 620))
        for action in w.tray.contextMenu().actions():
            if not action.isSeparator():
                self.assertFalse(action.icon().isNull())
        self.assertIn("Simulation", w.tray.toolTip())
        self.assertIn("simulation", w.resource_status.text().lower())
        self.assertTrue(w.search.accessibleName())

    def test_deploy_and_resource_columns_follow_available_space_and_selection(self):
        w = self.window
        w.simulate = None
        for size in (QSize(960, 620), QSize(1600, 940)):
            w.resize(size)
            w.show_page("Deploy")
            w._hub_results(([dict(Name="nginx", Description="Web server")], ""))
            self.settle()
            self.assertTrue(w.hub_cards.isVisible())
            card = next(b for b in w.hub_cards.findChildren(QPushButton) if b.isVisible() and b.accessibleName() == "Select nginx")
            self.assertGreaterEqual(card.width(), 320)
            self.assertTrue(card.visibleRegion().contains(card.rect().center()))
            self.assertTrue(w.hub_cards.rect().contains(card.mapTo(w.hub_cards, card.rect().bottomRight())))
            self.assertGreaterEqual(card.height(), card.layout().minimumSize().height())
            self.assertFalse(w.compose_file.isVisible())
            self.assertIsNot(w.compose_file.parentWidget(), w.hub_query.parentWidget())
            w.show_page("Resources")
            for kind in ("Images", "Volumes", "Networks"):
                w.resource_kind.setCurrentIndex(("Images", "Volumes", "Networks").index(kind))
                w._resources_received(CommandResult((), "ok", 0, b'[{"Name":"atlas","ID":"abcd"}]', b""), kind[:-1].lower())
                self.assertFalse(w.resource_remove.isEnabled())
                w.resource_table.selectRow(0)
                self.assertTrue(w.resource_remove.isEnabled())
                self.assertTrue(w.resource_details.isVisible())
                widths = self.check_table(w.resource_table)
                self.assertGreater(widths[0], widths[-1])
                self.assertEqual(w.size(), size)

    def test_simulation_cards_findings_and_footer(self):
        w = self.window
        w.show_page("Deploy")
        self.settle()
        self.assertTrue(w.hub_cards.isVisible())
        self.assertFalse(any("unavailable" in text.text() for text in w.hub_cards.findChildren(QLabel)))
        with patch("PySide6.QtCore.QThreadPool.start") as start:
            w.hub_query.setText("nginx")
            w.search_hub()
            start.assert_not_called()
        self.settle()
        button = next(b for b in w.hub_cards.findChildren(QPushButton) if b.isVisible() and b.accessibleName() == "Select nginx")
        button.click()
        self.assertTrue(w.preview.isVisible())
        self.assertIn("docker.io/nginx", w.preview.toPlainText())
        self.assertFalse(w.save_preview.isEnabled())
        w.deploy_tabs.setCurrentIndex(2)
        self.assertTrue(w.compose_file.isVisible())
        self.assertFalse(w.load_services.isEnabled())
        w.show_page("Doctor")
        self.settle()
        self.assertTrue(w.findings.isVisible())
        link = next(b for b in w.findings.findChildren(QPushButton) if b.isVisible())
        link.click()
        self.assertTrue(w.overview.isVisible())
        self.assertIn(w.current_container["Names"], link.accessibleName())
        self.assertEqual(w.meters["CPU"].value(), 480)
        self.assertEqual(w.meters["RAM"].value(), 240)
        self.assertEqual(w.indicators["Problems"].text(), "18")
        self.assertEqual(w.indicators["Running"].text(), "20")

    def test_simulated_resources_are_browsable_offline(self):
        w = self.window
        with patch.object(w.runner, "run") as run:
            w.show_page("Resources")
            for index in range(3):
                w.resource_kind.setCurrentIndex(index)
                self.settle()
                self.assertGreater(w.resource_model.rowCount(), 0)
                w.resource_table.selectRow(0)
                self.settle()
                self.assertTrue(w.resource_details.isVisible())
                self.assertFalse(w.resource_remove.isEnabled())
                self.assertTrue(any(b.isVisible() for b in w.resource_details.findChildren(QPushButton, "containerLink")))
            run.assert_not_called()

    def test_settings_scroll_independently_of_save_and_cancel(self):
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.resize(560, 420)
        dialog.show()
        self.settle()
        scroll = dialog.findChild(QScrollArea)
        self.assertIsNotNone(scroll)
        scroll.ensureWidgetVisible(dialog.import_button)
        self.assertGreater(scroll.verticalScrollBar().value(), 0)
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        buttons = dialog.findChild(QDialogButtonBox)
        self.assertTrue(buttons.isVisible())
        self.assertFalse(scroll.isAncestorOf(buttons))
        self.assertEqual(dialog.values()["poll_seconds"], 5)

    def test_long_errors_leave_inventory_and_inspector_usable(self):
        w = self.window
        w.simulate = None
        self.choose()
        error = CommandResult((), "failed", 1, b"", b"socket-" * 200)
        w._containers_received(error)
        self.settle()
        self.assertEqual(w.size(), QSize(960, 620))
        self.assertTrue(w.banner.isVisible())
        self.assertIn("socket-", w.banner.toolTip())
        self.assertIn("last known", w.tray.toolTip())
        self.assertGreater(w.inspect_tabs.height(), 100)
        w.show_page("Resources")
        w._resources_received(error, "image")
        self.settle()
        self.assertEqual(w.size(), QSize(960, 620))
        self.assertIn("socket-", w.resource_status.toolTip())

    def test_empty_and_loading_feedback_does_not_offer_an_empty_report(self):
        w = self.window
        w.show_page("Deploy")
        w._hub_results(([], ""))
        self.assertIn("No results", w.hub_status.text())
        w.show_page("Doctor")
        self.assertFalse(w.export_button.isEnabled())
        self.assertTrue(w.export_button.accessibleDescription())
        w.simulate = None
        w.run_doctor()
        self.assertFalse(w.export_button.isEnabled())
        w._doctor_engine(CommandResult((), "ok", 0, b"28", b""))
        self.assertTrue(w.export_button.isEnabled())
        w.show_page("Activity")
        self.assertTrue(w.activity_empty.isVisible())
        w._activity("Engine unavailable", "Permission denied")
        self.assertFalse(w.activity_empty.isVisible())
        self.assertIn("Permission denied", w.activity.item(0).text())

    def test_popup_tracks_empty_simulation_and_does_not_reserve_twelve_rows(self):
        w = self.window
        popup = w.quick_popup
        popup.adjustSize()
        populated = popup.height()
        self.assertIn("of 48 running", popup.summary.text())
        self.assertEqual(popup.list.count(), 12)
        w._apply_container_rows([])
        popup.adjustSize()
        self.assertLess(popup.height(), populated)
        self.assertNotIn("connected", w.empty_state.detail.text())
        self.assertIn("Simulation", popup.summary.text())
        self.assertIn("No containers", popup.list.item(0).text())

    def test_paused_selection_and_remote_compose_explain_disabled_buttons(self):
        w = self.window
        w.simulate = None
        w._apply_container_rows([dict(w.containers[0], State="paused")])
        self.choose()
        self.assertNotIn("already running", w.action_reason.text())
        self.assertIn("paused", w.action_buttons["start"].toolTip().lower())
        w.settings.setValue("engine", "podman")
        w.settings.setValue("connection", "remote")
        data = (b'[{"State":{},"Config":{"Labels":{"com.docker.compose.project":"demo",'
                b'"com.docker.compose.service":"api","com.docker.compose.project.config_files":"/demo.yaml"}}}]')
        w._inspect_result(CommandResult((), "ok", 0, data, b""), w.current_container)
        w._apply_container_rows(w.containers)
        for key in ("apply", "update"):
            self.assertFalse(w.action_buttons[key].isEnabled())
            self.assertIn("remote", w.action_buttons[key].toolTip().lower())
        self.assertIn("remote", w.action_reason.text().lower())

    def test_health_change_reloads_inspector_without_changing_running_actions(self):
        w = self.window
        w.simulate = None
        row = w.containers[0]
        self.choose()
        w.logs_text.setPlainText("old output")
        w._apply_container_rows([dict(row, Status="Up 4 hours")])
        self.assertEqual(w.logs_text.toPlainText(), "old output")
        unhealthy = dict(row, Status="Up 4 hours (unhealthy)")
        w._apply_container_rows([unhealthy])
        self.assertEqual(w.state_pill.text(), "Unhealthy")
        self.assertTrue(w.action_buttons["stop"].isEnabled())
        self.assertFalse(w.action_buttons["start"].isEnabled())
        self.assertIn("Loading", w.logs_text.toPlainText())
        w.health_text.setPlainText("stale health")
        w._apply_container_rows([dict(unhealthy, State="exited")])
        self.assertEqual(w.state_pill.text(), "Exited")
        self.assertIn("Loading", w.health_text.toPlainText())
        self.assertIn("Loading", w.events_text.toPlainText())
        self.assertEqual(w.selected_record()["ID"], row["ID"])

    def test_failed_poll_marks_retained_inventory_until_recovery(self):
        w = self.window
        w.simulate = None
        w._containers_received(CommandResult((), "failed", 1, b"", b"Permission denied"))
        self.assertIn("stale", w.banner.text().lower())
        self.assertIn("stale", w.engine_status.text().lower())
        self.assertTrue(w.inventory.isVisible())
        w._containers_received(CommandResult((), "ok", 0, b"[]", b""))
        self.assertTrue(w.banner.isHidden())
        self.assertNotIn("stale", w.engine_status.text().lower())
        self.assertNotIn("stale", w.quick_popup.summary.text().lower())

    def test_narrow_columns_and_log_lines_preserve_operational_details(self):
        w = self.window
        QTest.keyClick(w, Qt.Key.Key_2, Qt.KeyboardModifier.ControlModifier)
        widths = self.check_table(w.container_table)
        w.container_table.selectRow(0)
        w.inspect_tabs.setCurrentWidget(w.log_view)
        metrics = w.container_table.fontMetrics()
        for column, text in ((1, "postgres:16"), (2, "restarting"), (3, "Unhealthy…"), (4, "8080/tcp")):
            self.assertGreaterEqual(widths[column], metrics.horizontalAdvance(text) + 18)
        w.logs_text.setPlainText("00:59:56 WARN   Database connection refused" * 3)
        self.settle()
        self.assertGreater(w.logs_text.horizontalScrollBar().maximum(), 0)
        self.assertEqual(w.logs_text.document().firstBlock().lineCount(), 1)
        w.show_page("Deploy")
        name = "nginx/nginx-prometheus-exporter"
        w._hub_results(([dict(Name=name)], ""))
        self.settle()
        self.assertTrue(any(name == text.text() and text.isVisible() for text in w.hub_cards.findChildren(QLabel)))

    def test_tray_icons_follow_startup_and_running_palette(self):
        w = MainWindow(simulate=2, theme_override="dark")
        self.addCleanup(self.app.sendPostedEvents, w, QEvent.Type.DeferredDelete)
        self.addCleanup(w.deleteLater)
        w.poll_timer.stop()
        w.tray_timer.stop()
        w._apply_container_rows([dict(w.containers[0], Image="unknown-xyz", Service=""), w.containers[1],
                                 dict(w.containers[0], ID="abc", Names="portainer", Image="portainer/portainer-ce")])
        popup = w.quick_popup
        popup.show()
        self.addCleanup(popup.hide)
        menu = w.tray.contextMenu()
        for mode in (None, "light", "dark"):
            if mode:
                w.apply_preferences(mode)
            self.settle()
            dark = mode != "light"
            icons = {a.text(): a.icon() for a in menu.actions() if not a.isSeparator()}
            self.assertEqual(len(icons), 5)
            brand = QIcon(str(Path(__file__).resolve().parents[2] / "contents/icons/dockmoid.png"))
            for icon in (w.windowIcon(), popup.windowIcon(), w.tray.icon()):
                for size in (16, 32, 128):
                    self.assertEqual(icon.pixmap(size).toImage(), brand.pixmap(size).toImage())
            self.assertEqual(popup.mark.pixmap().toImage(), brand.pixmap(32).toImage())
            icons["Fallback"] = popup.list.item(0).icon()
            icons["Refresh"] = next(b.icon() for b in popup.findChildren(QPushButton) if b.text() == "Refresh")
            pixmaps = {title: icon.pixmap(16, 16) for title, icon in icons.items()}
            for title, pixmap in pixmaps.items():
                with self.subTest(mode=mode, title=title):
                    image = pixmap.toImage()
                    pixels = [image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height())]
                    ink = [c.lightness() for c in pixels if c.alpha() > 180]
                    self.assertGreater(len(ink), 8)
                    self.assertTrue(all((v > 128) == dark for v in ink))
            portainer = popup.list.item(2).icon().pixmap(24, 24).toImage()
            pixels = [portainer.pixelColor(x, y) for x in range(24) for y in range(24)]
            self.assertTrue(any(c.alpha() > 180 and c.lightness() < 40 for c in pixels))
            self.assertEqual(any(c.alpha() > 180 and c.lightness() > 205 for c in pixels), dark)
            logo = popup.list.item(1).icon().pixmap(20, 20).toImage()
            self.assertTrue(any(logo.pixelColor(x, y).saturation() > 100 for x in range(20) for y in range(20)))

    def test_hub_success_has_one_summary_and_next_search_restores_feedback(self):
        w = self.window
        w.simulate = None
        w.show_page("Deploy")
        w.hub_query.setText("nginx")
        records = [dict(Name=f"nginx/{i}") for i in range(8)]
        w._hub_results((records, ""))
        self.settle()
        self.assertFalse(w.hub_status.isVisible())
        self.assertTrue(any(label.isVisible() and label.text().startswith("8 images")
                            for label in w.hub_cards.findChildren(QLabel)))
        with patch("PySide6.QtCore.QThreadPool.start"):
            w.search_hub()
            self.assertTrue(w.hub_status.isVisible())
            self.assertIn("Searching", w.hub_status.text())
        w._hub_results(([], "Hub offline"))
        self.assertTrue(w.hub_status.isVisible())
        self.assertEqual(w.hub_status.text(), "Hub offline")
        w._hub_results((records, ""))
        self.assertFalse(w.hub_status.isVisible())
        self.assertFalse(w.hub_status.toolTip())
        w.hub_query.clear()
        w.search_hub()
        self.assertTrue(w.hub_status.isVisible())
        self.assertIn("Enter", w.hub_status.text())
        w._hub_results(([], ""))
        self.assertTrue(w.hub_status.isVisible())
        self.assertIn("No results", w.hub_status.text())

    def test_toolbar_icons_follow_light_and_dark_palettes(self):
        w = self.window
        toolbar = w.findChild(QFrame, "toolbar")
        buttons = toolbar.findChildren(QToolButton, "tool")
        for width in (1500, 880, 1180):
            w.resize(width, 640)
            self.settle()
            self.assertEqual(w.width(), width)
            self.assertLessEqual(toolbar.height(), 40)
            visible = [b for b in buttons if b.isVisible()]
            self.assertTrue(all(b.accessibleName() and b.toolTip() for b in visible))
            self.assertTrue(all(b.height() >= 26 and toolbar.rect().contains(b.geometry()) for b in visible))
            style = Qt.ToolButtonStyle
            self.assertTrue(all(b.toolButtonStyle() != style.ToolButtonTextUnderIcon for b in visible))
            expected = style.ToolButtonIconOnly if width == 880 else style.ToolButtonTextBesideIcon
            self.assertEqual(w.nav_buttons["Doctor"].toolButtonStyle(), expected)
            self.assertTrue(all(b.width() >= b.minimumSizeHint().width() for b in visible))
            self.assertTrue(all(b.geometry().right() < c.x() for b, c in zip(visible, visible[1:])))
            for index, button in enumerate(w.mode_buttons):
                self.assertTrue(button.isVisible())
                QTest.keyClick(button, Qt.Key.Key_Space)
                self.assertTrue(w.modes[index].isChecked())
                self.assertEqual([b.isChecked() for b in w.mode_buttons], [i == index for i in range(4)])
        for mode in ("light", "dark"):
            w.apply_preferences(mode)
            self.settle()
            for button in buttons:
                image = button.icon().pixmap(16, 16).toImage()
                pixels = [image.pixelColor(x, y) for x in range(16) for y in range(16)]
                ink = [c.lightness() for c in pixels if c.alpha() > 180]
                self.assertGreater(len(ink), 8)
                self.assertTrue(all((v > 128) == (mode == "dark") for v in ink), button.text())

    def shell_window(self, **options):
        window = MainWindow(**options)
        self.addCleanup(self.app.sendPostedEvents, window, QEvent.Type.DeferredDelete)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        window.tray_timer.stop()
        return window

    def test_invalid_saved_poll_interval_uses_safe_default(self):
        settings = self.window.settings
        for raw, expected in (("invalid", 5), (0, 5), (-3, 5), (2**50, 5), ("600", 600), ("1", 1)):
            settings.setValue("poll_seconds", raw)
            with self.subTest(raw=raw):
                self.assertEqual(self.window._poll_interval(), expected)
                self.assertEqual(SettingsDialog(settings, self.window).poll.value(), expected)
        settings.setValue("poll_seconds", "")
        window = self.shell_window(simulate=0)
        self.assertEqual(window.poll_timer.interval(), 5000)

    def test_scaled_desktop_startup_fits_available_screen(self):
        with patch.object(MainWindow, "screen") as screen:
            screen.return_value.availableGeometry.return_value = QRect(320, 50, 533, 533)
            window = self.shell_window(simulate=2)
            window.show()
            self.settle()
            self.assertLessEqual(window.frameGeometry().width(), 533)
            self.assertLessEqual(window.frameGeometry().height(), 533)
            self.assertTrue(window.settings_button.visibleRegion().contains(window.settings_button.rect().center()))
            self.assertGreater(window.connection_name.width(), 30)
            window.filters[2].trigger()
            window._focus_search()
            self.settle()
            self.assertTrue(window.search.hasFocus())
            self.assertGreaterEqual(window.search.width(), window.search.fontMetrics().horizontalAdvance(window.search.placeholderText()) + 12)
            self.assertTrue(window.toolbar.rect().contains(window.settings_button.geometry()))
            window.hide()

    def test_large_font_keeps_search_context_and_service_name_readable(self):
        self.addCleanup(self.app.setFont, self.app.font())
        font = self.app.font()
        font.setPointSize(14)
        self.app.setFont(font)
        w = self.shell_window(simulate=1, theme_override="dark")
        w.show()
        w.modes[1].trigger()
        w._apply_container_rows([dict(w.containers[0], Names="pihole", State="running")])
        w.select_id(w.containers[0]["ID"])
        w.engine_status.setText("Connected")
        for width in (1500, 1180, 880, 1500):
            w.resize(width, 760)
            self.settle()
            with self.subTest(width=width):
                self.assertEqual(w.width(), width)
                if width >= 1180:
                    self.assertTrue(w.search.isVisible())
                    self.assertGreaterEqual(w.search.width(), w.search.fontMetrics().horizontalAdvance(w.search.placeholderText()) + 12)
                self.assertEqual(w.selected_title.text(), "pihole")
                self.assertEqual(w.connection_name.text(), "Default")
                for field in (w.engine_status, w.engine_name, *w.count_labels.values(), *w.usage.values()):
                    if field.isVisible():
                        self.assertGreaterEqual(field.width(), field.fontMetrics().horizontalAdvance(field.text()), field.text())
                self.assertTrue(w.engine_status.isVisible())
                self.assertTrue(w.connection_name.isVisible())
                self.assertTrue(w.edit_icon_button.accessibleName())
                self.assertFalse(w.edit_icon_button.icon().isNull())

    def test_table_sidebar_and_stable_footer(self):
        w = self.window
        w.resize(1180, 760)
        w.modes[1].trigger()
        w.container_table.selectRow(0)
        self.settle()
        self.assertIn(w.inspector.width(), range(250, 461))
        self.assertEqual(w.container_table.mapTo(w, w.container_table.rect().topLeft()).x(), 0)
        self.assertGreater(w.container_table.width(), 730)
        footer = w.findChild(QFrame, "footer")
        self.assertLessEqual(footer.height(), 34)
        fields = [*w.indicators.values(), w.engine_name, *w.usage.values()]
        positions = [field.geometry() for field in fields]
        height = w.pages.height()
        w.statusBar().showMessage("Report saved")
        self.settle()
        self.assertEqual(w.pages.height(), height)
        self.assertTrue(any(field.text() == "Report saved" and field.isVisible() for field in w.findChildren(QLabel)))
        w.statusBar().clearMessage()
        w.search.setText("service-000")
        w._apply_container_rows([dict(w.current_container, CPU=100.01)])
        self.settle()
        self.assertEqual(positions, [field.geometry() for field in fields])
        w.inspect_tabs.setCurrentWidget(w.log_view)
        w.split.setSizes([580, 596])
        self.settle()
        self.assertGreater(w.inspector.width(), 500)

    def test_resource_layout_tracks_empty_and_filtered_kinds(self):
        w = self.window
        w.simulate = None
        w.show_page("Resources")
        for index, kind, weights in ((1, "volume", (75, 25)), (2, "network", (46, 34, 20)), (0, "image", (46, 34, 20))):
            w.resource_kind.setCurrentIndex(index)
            self.assertEqual(w.resource_model.columnCount(), len(weights))
            self.assertEqual(w.resource_table.weights, weights)
            w._resources_received(CommandResult((), "ok", 0, b"[{\"Name\":\"atlas\",\"ID\":\"abcd\"}]", b""), kind)
            w.resource_search.setText("atlas")
            widths = self.check_table(w.resource_table)
            self.assertEqual(len(widths), len(weights))
            self.assertEqual(w.resource_model.records[0]["ID"], "abcd")
            self.assertEqual(w.resource_table.width(), w.width())

    def test_doctor_service_rows_follow_current_inventory_and_open_exact_logs(self):
        w = self.window
        w.show_page("Doctor")
        rows = [dict(ID=cid, Names="web", State="running", Status="Up") for cid in ("abc", "def")]
        w._apply_container_rows(rows)
        self.settle()
        self.assertFalse(w.doctor_text.isVisible())
        self.assertEqual(len(w.findings.findChildren(QPushButton, "containerLink")), 2)
        self.assertFalse(any(b.isEnabled() for b in w.findings.findChildren(QPushButton, "diagnose")))
        logs = [b for b in w.findings.findChildren(QPushButton) if b.text() == "View logs"]
        self.assertEqual(len(logs), 2)
        QTest.keyClick(logs[1], Qt.Key.Key_Space)
        self.settle()
        self.assertEqual(w.current_container["ID"], "def")
        self.assertTrue(w.logs_text.isVisible())
        w.show_page("Doctor")
        w._apply_container_rows([dict(rows[0], Health="unhealthy"), rows[1]])
        self.settle()
        self.assertEqual(len(w.findings.findChildren(QPushButton, "containerLink")), 1)
        w._inventory_failed("offline")
        self.assertFalse(w.findings.isVisible())

    def test_connected_idle_and_report_transitions(self):
        w = self.window
        w.simulate = None
        w._containers_received(CommandResult((), "ok", 0, b"[]", b""))
        w._apply_container_rows([dict(ID="abc", Names="web", State="running", Status="Up")])
        w.show_page("Doctor")
        self.settle()
        self.assertFalse(w.doctor_text.isVisible())
        self.assertGreater(w.findings.width(), w.width() * .9)
        self.assertIn("1 running", w.doctor_summary.text())
        w.run_doctor()
        w._doctor_engine(CommandResult((), "ok", 0, b"28", b""))
        self.assertTrue(w.doctor_text.isVisible())
        self.assertIn("28", w.doctor_text.toPlainText())
        w.show_page("Activity")
        w._clear_activity()
        self.assertIn("Connected", w.activity_empty.detail.text())
        w.resize(880, 640)
        w._inventory_failed("offline")
        self.settle()
        self.assertEqual(w.width(), 880)
        self.assertLessEqual(w.findChild(QFrame, "footer").height(), 34)
        w._clear_activity()
        self.assertIn("unavailable", w.activity_empty.detail.text().lower())

    def test_settings_rows_align_and_fit_available_height(self):
        with patch.object(SettingsDialog, "screen") as screen:
            screen.return_value.availableGeometry.return_value = QRect(0, 0, 1280, 800)
            dialog = SettingsDialog(self.window.settings, self.window)
        dialog.show()
        self.addCleanup(dialog.hide)
        self.settle()
        scroll = dialog.findChild(QScrollArea)
        self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
        self.assertLessEqual(dialog.frameGeometry().height(), 800)
        choices = (dialog.engine, dialog.theme_mode, dialog.view, dialog.detail)
        numbers = (dialog.poll, dialog.cpu, dialog.memory, dialog.hold)
        checks = (dialog.read_only, dialog.keep, dialog.autostart, dialog.minimized, dialog.alerts)
        controls = (*choices, *numbers, *checks, dialog.connection)
        buddies = {item.buddy(): item for item in dialog.findChildren(QLabel) if item.buddy()}
        for width in (dialog.width(), 460, 680):
            dialog.resize(width, dialog.height())
            self.settle()
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            self.assertEqual(len({item.mapTo(dialog, item.rect().topRight()).x() for item in controls}), 1)
            self.assertEqual(len({buddies[item].mapTo(dialog, buddies[item].rect().topLeft()).x() for item in controls}), 1)
            for group in (choices, numbers):
                self.assertEqual(len({item.width() for item in group}), 1)
            self.assertLess(dialog.cpu.width(), dialog.view.width())
            self.assertLess(dialog.view.width(), dialog.connection.width())
        for item in checks:
            self.assertTrue(item.accessibleName())
            before = item.isChecked()
            QTest.mouseClick(buddies[item], Qt.MouseButton.LeftButton)
            self.assertNotEqual(item.isChecked(), before)
            QTest.keyClick(item, Qt.Key.Key_Space)
            self.assertEqual(item.isChecked(), before)

    def test_small_settings_with_large_font_scrolls_only_vertically(self):
        self.addCleanup(self.app.setFont, self.app.font())
        font = self.app.font()
        font.setPointSize(14)
        self.app.setFont(font)
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.resize(460, 460)
        dialog.show()
        self.addCleanup(dialog.hide)
        self.settle()
        scroll = dialog.findChild(QScrollArea)
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(dialog.connection.geometry().right(), dialog.engine.geometry().right())
        scroll.ensureWidgetVisible(dialog.hold)
        self.settle()
        self.assertFalse(dialog.hold.visibleRegion().isEmpty())
        self.assertTrue(dialog.findChild(QDialogButtonBox).isVisible())

    def test_settings_display_names_preserve_keys_and_widget_import(self):
        settings = self.window.settings
        settings.setValue("engine", "podman")
        settings.setValue("theme", "dark")
        settings.setValue("view_mode", "groups")
        dialog = SettingsDialog(settings, self.window)
        for field, text, key, value in ((dialog.engine, "Podman", "engine", "podman"),
                                        (dialog.theme_mode, "Dark", "theme", "dark"),
                                        (dialog.view, "Groups", "view_mode", "groups")):
            self.assertEqual(field.currentText(), text)
            self.assertEqual(dialog.values()[key], value)
        with patch("dockmoid_app.window.QFileDialog.getOpenFileName", return_value=("fixture", "")), \
                patch("dockmoid_app.window.read_widget_settings", return_value={"engine": "docker", "view_mode": "grid"}), \
                patch("dockmoid_app.window.confirm", return_value=QMessageBox.StandardButton.Yes):
            dialog.import_widget_settings()
        self.assertEqual((dialog.engine.currentText(), dialog.view.currentText()), ("Docker", "Grid"))
        dialog.theme_mode.setCurrentIndex(0)
        self.assertEqual([dialog.values()[key] for key in ("engine", "view_mode", "theme")], ["docker", "grid", "system"])

    def test_settings_named_detail_and_keyboard_categories(self):
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.show()
        self.addCleanup(dialog.hide)
        self.settle()
        self.assertEqual(dialog.detail.currentText(), "Standard")
        QTest.keyClick(dialog.detail, Qt.Key.Key_End)
        self.assertEqual(dialog.values()["detail_level"], 3)
        buddies = [item.buddy() for item in dialog.findChildren(QLabel)]
        for field in (dialog.engine, dialog.connection, dialog.poll, dialog.view, dialog.detail, dialog.theme_mode,
                      dialog.cpu, dialog.memory, dialog.hold):
            self.assertIn(field, buddies)
        headers = dialog.findChildren(QToolButton, "sectionHeader")
        self.assertGreaterEqual(len(headers), 4)
        QTest.keyClick(headers[0], Qt.Key.Key_Space)
        self.assertFalse(dialog.connection.isVisible())
        self.assertTrue(dialog.detail.isVisible())

    def test_popup_scrolls_within_small_screen_at_cursor(self):
        w = self.window
        area = QRect(120, 40, 420, 360)
        with patch("dockmoid_app.window.QApplication.screenAt") as screen:
            screen.return_value.availableGeometry.return_value = area
            w.show_quick_popup()
            self.addCleanup(w.quick_popup.hide)
            self.settle()
            self.assertTrue(area.contains(w.quick_popup.geometry()), w.quick_popup.geometry())
            self.assertGreater(w.quick_popup.list.verticalScrollBar().maximum(), 0)
            for count in (0, 12):
                w.simulate = count
                w.refresh_containers()
                self.settle()
                self.assertTrue(area.contains(w.quick_popup.geometry()))

    def test_every_mutation_names_safe_connection_and_target(self):
        w = self.window
        w.simulate = None
        w.settings.setValue("engine", "podman")
        w.settings.setValue("connection", "ssh://private@node.example:2222/secret?token=abc#hidden")
        w.apply_preferences()
        self.settle()
        footer = w.findChild(QFrame, "footer")
        labels = " ".join(item.text() for item in footer.findChildren(QLabel))
        self.assertIn("node.example:2222", labels)
        self.assertNotRegex(labels, "private|secret|token|hidden")
        self.choose()
        w.compose_path, w.compose_service, w.compose_project = "/srv/compose.yaml", "web", "demo"
        w._resources_received(CommandResult((), "ok", 0, b'[{"ID":"abcd"}]', b""), "image")
        w.resource_table.selectRow(0)
        with patch("dockmoid_app.window.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as ask:
            w.perform_action("stop")
            w.apply_compose()
            w.apply_compose(update=True)
            w._compose_validated(CommandResult((), "ok", 0, b"web", b""), "/srv/compose.yaml", "web", True)
            w.remove_resource()
        self.assertEqual(ask.call_count, 5)
        for call, target in zip(ask.call_args_list, ("service-000", "demo", "demo", "/srv/compose.yaml", "abcd")):
            detail = call.args[2]
            self.assertIn("node.example:2222", detail)
            self.assertIn("Podman", detail)
            self.assertIn(target, detail)
            self.assertNotRegex(detail, "private|secret|token|hidden")

    def test_inspection_can_supply_missing_health_until_inventory_changes(self):
        w = self.window
        w.simulate = None
        self.choose()
        row = w.current_container
        data = b'[{"State":{"Status":"running","Health":{"Status":"unhealthy"}}}]'
        w._inspect_result(CommandResult((), "ok", 0, data, b""), row)
        self.assertEqual(w.state_pill.text(), "Unhealthy")
        w._apply_container_rows([dict(row, Status="Up 5 hours")])
        self.assertEqual(w.state_pill.text(), "Unhealthy")
        w._apply_container_rows([dict(row, Status="Up 5 hours (healthy)")])
        self.assertEqual(w.state_pill.text(), "Running")
        self.assertIn("Loading", w.health_text.toPlainText())

    def test_footer_keeps_named_contexts_and_hides_private_socket_paths(self):
        w = self.window
        w.simulate = None
        for value, expected in (("", "Default"), ("prod-east", "prod-east"),
                                ("unix:///private/engine.sock?secret=x", "Local socket"),
                                ("ssh://user:password@[::1]:22/path", "[::1]:22")):
            w.settings.setValue("connection", value)
            w.apply_preferences()
            self.settle()
            self.assertEqual(w.connection_name.text(), expected)
            self.assertEqual(w.connection_name.toolTip(), expected)

    def test_stale_popup_reserves_footer_above_screen_edge(self):
        w = self.window
        w.simulate = None
        rows = w.containers[:10]
        w._apply_container_rows(rows)
        w._containers_received(CommandResult((), "failed", 1, b"", b"Permission denied"))
        popup = w.quick_popup
        self.addCleanup(popup.hide)
        with patch("dockmoid_app.window.QApplication.screenAt") as screen:
            for height in (533, 360):
                area = QRect(0, 0, 533, height)
                screen.return_value.availableGeometry.return_value = area
                w.show_quick_popup()
                self.settle()
                self.assertIn("last known", popup.summary.text())
                self.assertTrue(area.contains(popup.geometry()))
                buttons = popup.findChildren(QPushButton)
                self.assertEqual(len(buttons), 2)
                for button in buttons:
                    gap = button.y() - popup.list.geometry().bottom() - 1
                    self.assertGreaterEqual(gap, popup.layout().spacing())
                    self.assertTrue(popup.rect().contains(button.geometry()))
                if height == 360:
                    self.assertGreater(popup.list.verticalScrollBar().maximum(), 0)
                popup.hide()

    def test_toolbar_search_retains_query_and_exposes_active_filter(self):
        w = self.window
        toolbar = w.findChild(QFrame, "toolbar")
        w.resize(1500, 900)
        self.settle()
        self.assertTrue(toolbar and toolbar.isAncestorOf(w.search) and w.search.isVisible())
        self.assertFalse(w.search_button.isVisible())
        self.assertGreaterEqual(w.search.width(), 320)
        w.filters[2].trigger()
        w.search.setText("service-00")
        self.settle()
        self.assertTrue(w.clear_filter.isVisible())
        self.assertIn("Running", w.clear_filter.text())
        w.resize(880, 640)
        self.settle()
        self.assertEqual(w.size(), QSize(880, 640))
        self.assertTrue(w.search_button.isVisible())
        self.assertTrue(w.search.isVisible())
        QTest.mouseClick(w.search_button, Qt.MouseButton.LeftButton)
        self.assertFalse(w.search.isVisible())
        self.assertEqual(w.search.text(), "service-00")
        self.assertTrue(w.search_button.isChecked() or "active" in w.search_button.text().lower())
        QTest.keyClick(w, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(w.search.selectedText(), "service-00")
        w.clear_filter.click()
        self.assertFalse(w.clear_filter.isVisible())
        self.assertEqual(len(w.visible_records), 10)
        w.show_page("Activity")
        self.assertFalse(w.search.isVisible())
        w.show_page("Containers")
        w.resize(1500, 900)
        self.settle()
        QTest.keyClick(w, Qt.Key.Key_Escape)
        self.assertTrue(w.search.isVisible())
        self.assertEqual(len(w.visible_records), 48)
        w.resize(880, 640)
        self.settle()
        self.assertFalse(w.search.isVisible())
        self.assertIn("Search", w.search_button.text())

    def test_find_focuses_the_visible_search_field(self):
        w = self.window
        for page, field in (("Deploy", w.hub_query), ("Containers", w.search)):
            w.show_page(page)
            w.nav_buttons[page].setFocus()
            self.settle()
            QTest.keyClick(w, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
            self.assertTrue(field.hasFocus(), page)

    def test_find_reselects_queries_and_escape_dismisses_container_search(self):
        w = self.window
        for page, field in (("Deploy", w.hub_query), ("Resources", w.resource_search), ("Containers", w.search)):
            w.show_page(page)
            self.settle()
            QTest.keyClick(w, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
            field.setText("service-00")
            w.settings_button.setFocus()
            QTest.keyClick(w, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
            with self.subTest(page=page):
                self.assertTrue(field.hasFocus())
                self.assertEqual(field.selectedText(), "service-00")
        QTest.keyClick(w.search, Qt.Key.Key_Escape)
        self.assertTrue(w.search.isHidden())
        self.assertFalse(w.search.text())
        self.assertEqual(len(w.visible_records), len(w.containers))

    def test_connection_hint_sits_directly_under_its_field(self):
        dialog = SettingsDialog(self.window.settings, self.window)
        dialog.show()
        self.addCleanup(dialog.hide)
        self.settle()
        field = dialog.connection
        hint = next(text for text in dialog.findChildren(QLabel) if text.text() == field.accessibleDescription())
        self.assertEqual(hint.x(), field.x())
        gap = hint.y() - field.geometry().bottom() - 1
        self.assertIn(gap, range(5))
        self.assertLess(gap, dialog.poll.y() - hint.geometry().bottom() - 1)

    def test_state_heading_matches_centered_cells(self):
        w = self.window
        w.modes[1].trigger()
        model = w.container_model
        role = Qt.ItemDataRole.TextAlignmentRole
        self.assertEqual(model.headerData(2, Qt.Orientation.Horizontal, role), model.index(0, 2).data(role))
        self.assertIsNone(model.headerData(1, Qt.Orientation.Horizontal, role))

    def test_compact_ports_show_complete_mappings_and_preserve_original(self):
        w = self.window
        w.resize(880, 640)
        w.modes[1].trigger()
        table = w.container_table
        ports = "127.0.0.1:8080->80/tcp, [::]:8443->443/tcp"

        def displayed(original, width=None):
            w._apply_container_rows([dict(w.containers[0], Ports=original)])
            self.settle()
            index = w.container_model.index(0, 4)
            for role in (Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.AccessibleTextRole):
                self.assertIn(original, index.data(role))
            option = QStyleOptionViewItem()
            option.initFrom(table)
            option.rect = table.visualRect(index)
            if width is not None:
                option.rect.setWidth(width)
            table.itemDelegateForColumn(4).initStyleOption(option, index)
            return option.text

        self.assertEqual(displayed(ports), "8080→80, 8443→443")
        self.assertEqual(displayed(ports, 100), "8080→80 +1")
        self.assertEqual(displayed(ports + ", 53->53/tcp", 100), "8080→80 +2")
        self.assertEqual(displayed(ports, 50), "+2")
        self.assertEqual(displayed(ports, 500), ports)
        mixed = ports.replace("443/tcp", "443/udp")
        self.assertEqual(displayed(mixed, 220), "8080→80/tcp, 8443→443/udp")

    def test_split_table_distinguishes_ports_with_the_same_address(self):
        w = self.window
        w.modes[1].trigger()
        table = w.container_table
        table.selectRow(0)
        self.settle()
        row = w.current_container

        def port_cell(port, target=9443):
            mapping = f"192.168.100.123:{port}->{target}/tcp"
            w._apply_container_rows([dict(row, Ports=mapping)])
            self.settle()
            index = w.container_model.index(0, 4)
            self.assertIn(mapping, index.data(Qt.ItemDataRole.ToolTipRole))
            return table.viewport().grab(table.visualRect(index)).toImage()

        self.assertNotEqual(port_cell(8443), port_cell(9443))
        self.assertNotEqual(port_cell(8443, 9443), port_cell(8443, 9444))

    def test_port_mapping_fits_at_compact_window_width(self):
        w = self.window
        w.modes[1].trigger()
        table = w.container_table
        widths = self.check_table(table)
        self.assertGreaterEqual(widths[4], table.fontMetrics().horizontalAdvance("127.0.0.1:9443->9443/tcp") + 20)
        table.selectRow(0)
        widths = self.check_table(table)
        self.assertGreaterEqual(widths[4], table.fontMetrics().horizontalAdvance("8080->80/tcp") + 20)

    def test_f5_refreshes_the_visible_inventory(self):
        w = self.window
        w.simulate = None
        w.show_page("Resources")
        w.resource_kind.setCurrentIndex(2)
        for page, command in (("Resources", "network"), ("Containers", "ps")):
            w.show_page(page)
            self.settle()
            with patch.object(w.runner, "run") as run:
                QTest.keyClick(w, Qt.Key.Key_F5)
                run.assert_called_once()
                self.assertIn(command, run.call_args.args[0])
