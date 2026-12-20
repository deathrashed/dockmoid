import os
import tempfile
import unittest
from unittest.mock import patch

from dockmoid_app.inventory import InventoryView
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)


def service(name, state="running", status="Up 5 hours", project="home"):
    return {"ID": name + "-id", "Names": name, "State": state, "Status": status,
            "Project": project, "Service": name, "Image": "example/" + name,
            "Ports": "80/tcp", "CPU": 2.4, "Memory": None}


class InventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = tempfile.TemporaryDirectory()
        cls.addClassCleanup(config.cleanup)
        environment = patch.dict(os.environ, XDG_CONFIG_HOME=config.name, XDG_CONFIG_DIRS=config.name,
                                 QT_QPA_PLATFORM="offscreen")
        environment.start()
        cls.addClassCleanup(environment.stop)
        cls.app = QApplication.instance() or QApplication(["inventory-test"])

    def setUp(self):
        self.view = InventoryView()
        self.addCleanup(self.view.deleteLater)
        self.addCleanup(self.view.close)
        self.view.resize(800, 600)
        self.view.show()
        self.app.processEvents()

    def button(self, name):
        self.app.processEvents()
        matches = [b for b in self.view.findChildren(QAbstractButton)
                   if b.isVisible() and b.accessibleName() == name]
        self.assertEqual(len(matches), 1, name)
        return matches[0]

    def set_colors(self, dark):
        from PySide6.QtGui import QColor, QPalette

        palette = self.view.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#1e1e1e" if dark else "#eff0f1"))
        palette.setColor(QPalette.ColorRole.WindowText, QColor("#ebebeb" if dark else "#232629"))
        palette.setColor(QPalette.ColorRole.Link, QColor("#a6cdff" if dark else "#104ba9"))
        palette.setColor(QPalette.ColorRole.Highlight, QColor("#223451" if dark else "#dce9ff"))
        self.view.setPalette(palette)

    def test_failure_text_stands_out_from_stopped_text_even_on_selection(self):
        def luminance(color):
            channels = (color.redF(), color.greenF(), color.blueF())
            return sum(weight * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055)**2.4)
                       for weight, v in zip((0.2126, 0.7152, 0.0722), channels))

        self.view.resize(550, 600)
        self.view.set_records([service("job", "exited", "Exited (1)"),
                               service("db", status="Up 1 hour (unhealthy)"),
                               service("old", "exited", "Exited (0)")])
        for mode in ("list", "grid"):
            self.view.set_mode(mode)
            for dark in (True, False):
                self.set_colors(dark)
                for name in ("job", "db", "old"):
                    row = self.button(name)
                    for selected in (False, True):
                        self.view.select_id(name + "-id" if selected else None)
                        image = row.grab().toImage()
                        x, y = (82, 29) if mode == "grid" else (271, row.height() // 2)
                        pixels = [image.pixelColor(i, j) for i in range(x, x+95)
                                  for j in range(y if mode == "grid" else y-9, y+17)]
                        text = (max if dark else min)(pixels, key=luminance)
                        self.assertEqual(text.red() - text.green() > 40, name != "old")
                        bg = image.pixelColor(x+150, y)
                        low, high = sorted((luminance(text), luminance(bg)))
                        self.assertGreaterEqual((high+0.05)/(low+0.05), 4.5)

    @patch("dockmoid_app.artwork.service_icon")
    def test_only_near_black_artwork_gets_extra_backing_on_dark_surfaces(self, service_icon):
        from PySide6.QtGui import QColor, QIcon, QPixmap

        def solid_icon(record):
            pixmap = QPixmap(32, 32)
            pixmap.fill(QColor(record["Names"]))
            return QIcon(pixmap)

        service_icon.side_effect = solid_icon
        QTest.mouseMove(self.view.viewport(), QPoint(500, 400))
        self.view.set_records([service("#202020"), service("red")])
        for mode in ("list", "grid"):
            self.view.set_mode(mode)
            for dark in (True, False):
                self.set_colors(dark)
                backing = []
                for name in ("#202020", "red"):
                    row = self.button(name)
                    x, y = (13, 29) if mode == "grid" else (9, row.height() // 2)
                    backing.append(row.grab().toImage().pixelColor(x, y).lightness())
                if dark:
                    self.assertGreater(backing[0], backing[1]+50)
                    self.assertLess(backing[1], 110)
                else:
                    self.assertEqual(*backing)

    def test_list_shows_context_below_name_and_age_only_with_state(self):
        self.view.resize(550, 400)
        for mode in ("list", "groups"):
            self.view.set_mode(mode)
            for record, field in ((service("web"), "Image"),
                                  (dict(service("web"), Service="frontend"), "Service"),
                                  (dict(service("web"), Image=""), "Project")):
                with self.subTest(mode=mode, field=field):
                    self.view.set_records([record])
                    row = self.button("web")
                    before = row.grab().toImage()
                    self.view.set_records([dict(record, Status="Up 7 hours")])
                    later = row.grab().toImage()
                    self.assertEqual(before.copy(0, 0, 210, row.height()), later.copy(0, 0, 210, row.height()))
                    self.assertNotEqual(before, later)
                    self.view.set_records([{**record, field: "other"}])
                    self.assertNotEqual(before, self.button("web").grab().toImage())

    def test_expanded_list_gives_long_image_tags_the_full_detail_line(self):
        self.view.resize(550, 400)
        self.view.set_detail(2)
        record = dict(service("web"), Image="registry.example.com/services/frontend:1")
        self.view.set_records([record])
        row = self.button("web")
        before = row.grab().toImage()
        self.view.set_records([dict(record, Image="registry.example.com/services/frontend:2")])
        self.assertNotEqual(before, row.grab().toImage())

    def test_created_state_is_announced_once_and_group_count_updates_while_folded(self):
        self.view.set_mode("groups")
        new = service("new", "created", "Created")
        self.view.set_records([new])
        self.assertEqual(self.button("new").accessibleDescription().splitlines().count("Created"), 1)
        self.button("home (1)").click()
        self.view.set_records([new, service("web")])
        self.assertFalse(self.button("home (2)").isChecked())

    def test_selected_focus_is_distinct_and_actions_have_separate_targets(self):
        self.view.set_records([service("web")])
        self.view.select_id("web-id")
        for mode in ("list", "grid", "groups"):
            self.view.set_mode(mode)
            row = self.button("web")
            self.view.setFocus()
            selected = row.grab().toImage()
            row.setFocus()
            self.assertNotEqual(selected, row.grab().toImage())
            stop = self.button("Stop web").geometry()
            more = self.button("More actions for web").geometry()
            self.assertFalse(stop.intersects(more))
            for target in (stop, more):
                self.assertTrue(row.rect().contains(target))
                self.assertGreaterEqual(min(target.width(), target.height()), 36)

    def test_state_sections_fold_independently_of_project_sections_on_refresh(self):
        records = [service("web"), service("db", status="Up 5 hours (unhealthy)"),
                   service("job", "exited", "Exited (1) 2 days ago"),
                   service("old", "exited", "Exited (143) 1 day ago", "")]
        self.view.set_records(records)
        warning = self.button("Needs Attention (2)")
        self.assertLess(warning.y(), self.button("Running (1)").y())
        self.assertLess(self.button("Running (1)").y(), self.button("Stopped (1)").y())
        job = self.button("job")
        self.assertIn("Failed", job.accessibleDescription())
        QTest.keyClick(warning, Qt.Key.Key_Space)
        self.assertFalse(job.isVisible())
        self.view.set_records(records)
        self.assertFalse(job.isVisible())
        self.view.set_mode("groups")
        self.button("home (3)").click()
        self.button("Standalone (1)")
        self.button("old")
        self.view.set_mode("list")
        self.button("web")
        self.button("Needs Attention (2)").click()
        self.button("job")

    def test_selection_and_action_requests_are_distinct_and_read_only_blocks_changes(self):
        selected, actions = [], []
        self.view.selected.connect(selected.append)
        self.view.action.connect(lambda *pair: actions.append(pair))
        self.view.set_records([service("web"), service("old", "exited", "Exited (0)")])
        self.view.select_id("web-id")
        self.assertTrue(self.button("web").isChecked())
        self.assertEqual(selected, [])
        QTest.mouseClick(self.button("old"), Qt.MouseButton.LeftButton)
        self.assertFalse(self.button("web").isChecked())
        QTest.keyClick(self.button("web"), Qt.Key.Key_Return)
        self.assertEqual(selected, ["old-id", "web-id"])
        stop = self.button("Stop web")
        self.assertIn("Stop web", stop.toolTip())
        stop.click()
        start = self.button("Start old")
        start.click()
        self.view.set_read_only(True)
        self.assertFalse(stop.isEnabled())
        start.click()
        self.button("More actions for old").click()
        self.assertEqual(actions, [("web-id", "stop"), ("old-id", "start"), ("old-id", "more")])
        self.view.set_records([service("web", "created", "Created")])
        self.assertFalse(self.button("Start web").isEnabled())
        self.assertTrue(self.button("web").isChecked())
        self.view.set_read_only(False)
        self.assertTrue(self.button("Start web").isEnabled())

    def test_native_right_click_targets_only_services_and_their_controls(self):
        requests, actions, selected = [], [], []
        self.view.context_requested.connect(lambda *args: requests.append(args))
        self.view.action.connect(lambda *args: actions.append(args))
        self.view.selected.connect(selected.append)
        self.view.set_records([service("web"), service("db")])
        self.view.select_id("web-id")
        pos = QPoint(9, 12)

        def right_click(target):
            QTest.mouseClick(self.view.windowHandle(), Qt.MouseButton.RightButton,
                             Qt.KeyboardModifier.NoModifier, target.mapTo(self.view, pos))
            self.app.processEvents()

        for mode, title in (("list", "Running (2)"), ("groups", "home (2)"), ("grid", None)):
            self.view.set_mode(mode)
            for name in ("db", "More actions for db", "Stop db"):
                with self.subTest(mode=mode, name=name):
                    target = self.button(name)
                    right_click(target)
                    self.assertEqual(requests, [("db-id", target.mapToGlobal(pos))])
                    requests.clear()
            self.view.set_read_only(True)
            stop = self.button("Stop db")
            right_click(stop)
            self.assertEqual(requests, [("db-id", stop.mapToGlobal(pos))])
            requests.clear()
            self.view.set_read_only(False)
            if title:
                header = self.button(title)
                right_click(header)
                header.setFocus()
                QTest.keyClick(header, Qt.Key.Key_Menu)
                self.assertTrue(header.isChecked())
            QTest.mouseClick(self.view.windowHandle(), Qt.MouseButton.RightButton,
                             Qt.KeyboardModifier.NoModifier, QPoint(500, 500))
            self.assertEqual(requests, [])
            self.assertTrue(self.button("web").isChecked())
        self.assertEqual((selected, actions), ([], []))
        QTest.mouseClick(self.button("More actions for db"), Qt.MouseButton.LeftButton)
        self.assertEqual(actions, [("db-id", "more")])
        self.assertEqual(requests, [])

    def test_keyboard_context_uses_focus_and_coalesces_native_and_key_events(self):
        requests, actions = [], []
        self.view.context_requested.connect(lambda *args: requests.append(args))
        self.view.action.connect(lambda *args: actions.append(args))
        self.view.set_records([service("web"), service("db")])
        self.view.select_id("web-id")
        for mode in ("list", "groups", "grid"):
            self.view.set_mode(mode)
            row = self.button("db")
            for name in ("db", "More actions for db", "Stop db"):
                with self.subTest(mode=mode, name=name):
                    target = self.button(name)
                    target.setFocus()
                    QTest.keyClick(target, Qt.Key.Key_Menu)
                    self.assertEqual(len(requests), 1)
                    native = QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, QPoint(), QPoint())
                    self.app.sendEvent(target, native)
                    self.assertEqual(len(requests), 1)
                    QTest.keyClick(target, Qt.Key.Key_F10, Qt.KeyboardModifier.ShiftModifier)
                    self.assertEqual(len(requests), 2)
                    for identifier, point in requests:
                        self.assertEqual(identifier, "db-id")
                        self.assertTrue(row.rect().contains(row.mapFromGlobal(point)))
                    self.assertTrue(target.hasFocus())
                    self.assertTrue(self.button("web").isChecked())
                    requests.clear()
        self.assertEqual(actions, [])

    def test_native_keyboard_context_alone_anchors_to_service(self):
        self.view.set_records([service("web")])
        row = self.button("web")
        row.setFocus()
        requests = []
        self.view.context_requested.connect(lambda *args: requests.append(args))
        native = QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, QPoint(), QPoint())
        self.app.sendEvent(row, native)
        self.assertEqual(requests, [("web-id", row.mapToGlobal(row.rect().center()))])
        QTest.keyClick(row, Qt.Key.Key_Menu)
        self.assertEqual(len(requests), 1)

    def test_responsive_grid_navigation_and_detail_levels(self):
        records = [service(name) for name in ("web", "db", "app", "cache")]
        records[0].update(CPU=132.5, Memory=0.0)
        self.view.set_records(records)
        self.view.set_mode("grid")
        web = self.button("web")
        db = self.button("db")
        self.assertEqual(web.y(), db.y())
        self.assertGreater(db.x(), web.x())
        self.assertIn("CPU 132.50%", web.toolTip())
        self.assertIn("RAM 0.00%", web.accessibleDescription())
        self.assertIn("Up 5 hours", db.toolTip())
        self.assertIn("RAM unavailable", db.accessibleDescription())
        web.setFocus()
        QTest.keyClick(web, Qt.Key.Key_Right)
        self.assertTrue(db.isChecked())
        self.view.resize(340, 400)
        self.app.processEvents()
        self.assertGreater(db.y(), web.y())
        self.assertEqual(db.x(), web.x())
        QTest.keyClick(db, Qt.Key.Key_Down)
        self.assertTrue(self.button("app").isChecked())
        for mode in ("grid", "list", "groups"):
            self.view.set_mode(mode)
            heights = []
            for level in range(4):
                self.view.set_detail(level)
                heights.append(self.button("web").height())
                self.assertEqual(self.view.horizontalScrollBar().maximum(), 0)
                self.assertTrue(self.button("app").isChecked())
            self.assertEqual(heights, sorted(set(heights)))

    @patch("dockmoid_app.artwork.service_icon")
    def test_refresh_icons_repaints_in_place_with_current_records(self, service_icon):
        from PySide6.QtGui import QColor, QIcon, QPixmap

        def solid(color):
            pixels = QPixmap(32, 32)
            pixels.fill(QColor(color))
            return QIcon(pixels)

        self.view.resize(500, 240)
        records = [service(f"web{i}") for i in range(12)]
        service_icon.return_value = solid("red")
        self.view.set_records(records)
        self.view.select_id("web6-id")
        for mode in ("list", "groups", "grid"):
            self.view.set_mode(mode)
            row = self.button("web6")
            more = self.button("More actions for web6")
            more.setFocus()
            bar = self.view.verticalScrollBar()
            bar.setValue(row.y()-20)
            scroll = bar.value()
            self.assertGreater(scroll, 0)
            x, y = (32, 29) if mode == "grid" else (22, row.height()//2)
            self.assertEqual(row.grab().toImage().pixelColor(x, y), QColor("red"))
            service_icon.reset_mock()
            service_icon.return_value = solid("blue")
            self.view.refresh_icons()
            self.app.processEvents()
            self.assertEqual([call.args[0] for call in service_icon.call_args_list], records)
            self.assertEqual(row.grab().toImage().pixelColor(x, y), QColor("blue"))
            self.assertTrue(row.isChecked())
            self.assertTrue(more.hasFocus())
            self.assertEqual(bar.value(), scroll)
            service_icon.return_value = solid("red")

    def test_refresh_preserves_keyboard_focus_and_uses_current_theme_for_actions(self):
        from PySide6.QtGui import QColor, QPalette

        self.view.set_records([service("web"), service("db")])
        self.button("db").setFocus()
        self.view.set_records([service("web"), dict(service("db"), CPU=50)])
        self.assertTrue(self.button("db").hasFocus())
        palette = self.view.palette()
        palette.setColor(QPalette.ColorRole.WindowText, QColor("#ee3311"))
        self.view.setPalette(palette)
        image = self.button("Stop db").icon().pixmap(16, 16).toImage()
        self.assertTrue(any(image.pixelColor(x, y).name() == "#ee3311"
                            for y in range(image.height()) for x in range(image.width())))

    def test_keyboard_navigation_resumes_at_silent_selection_and_skips_folded_services(self):
        self.view.set_records([service("a"), service("b"), service("c", "created", "Created")])
        self.button("Created (1)").click()
        self.view.select_id("b-id")
        self.view.setFocus()
        QTest.keyClick(self.view, Qt.Key.Key_Down)
        self.assertTrue(self.button("b").isChecked())
        QTest.keyClick(self.button("b"), Qt.Key.Key_Up)
        self.assertTrue(self.button("a").isChecked())
        self.view.set_records([])
        self.assertFalse(any(b.isVisible() for b in self.view.findChildren(QAbstractButton)))

    def test_cpu_resort_keeps_focused_service_at_same_viewport_position(self):
        window = QWidget()
        self.addCleanup(window.close)
        search = QLineEdit(window)
        layout = QVBoxLayout(window)
        layout.addWidget(search)
        layout.addWidget(self.view)
        self.addCleanup(self.view.setParent, None)
        window.resize(800, 380)
        window.show()
        records = [dict(service(f"web{i}"), CPU=60-i) for i in range(60)]
        self.view.set_records(records)
        self.view.select_id("web39-id")
        row = self.button("web39")
        row.setFocus()
        bar = self.view.verticalScrollBar()
        bar.setValue(row.y()-100)
        self.assertTrue(row.hasFocus())
        selected = []
        self.view.selected.connect(selected.append)
        updated = sorted([dict(r, CPU=100-r["CPU"]) for r in records],
                         key=lambda r: r["CPU"], reverse=True)
        self.view.set_records(updated)
        row = self.button("web39")
        self.assertEqual(row.y()-bar.value(), 100)
        self.assertTrue(row.hasFocus())
        self.assertTrue(row.isChecked())
        self.assertLess(row.y(), self.button("web38").y())
        self.button("More actions for web39").setFocus()
        self.view.set_records(records)
        self.assertTrue(self.button("More actions for web39").hasFocus())
        self.assertEqual(self.button("web39").y()-bar.value(), 100)
        search.setFocus()
        self.view.set_records(updated)
        self.app.processEvents()
        self.assertTrue(search.hasFocus())
        self.assertEqual(selected, [])

    def test_header_arrows_start_at_the_header_and_skip_folded_services(self):
        records = [service("job", "dead", "Dead", "jobs"), service("api"), service("db"),
                   service("old", "created", "Created", "archive")]
        self.view.set_records(records)
        for mode, title in (("list", "Running (2)"), ("groups", "home (2)")):
            with self.subTest(mode=mode):
                self.view.set_mode(mode)
                header = self.button(title)
                self.view.select_id("old-id")
                header.setFocus()
                QTest.keyClick(header, Qt.Key.Key_Down)
                self.assertTrue(self.button("api").hasFocus())
                self.assertTrue(self.button("api").isChecked())
                header.setFocus()
                self.view.select_id("db-id")
                QTest.keyClick(header, Qt.Key.Key_Up)
                self.assertTrue(self.button("job").hasFocus())
                header.setFocus()
                QTest.keyClick(header, Qt.Key.Key_Space)
                QTest.keyClick(header, Qt.Key.Key_Down)
                self.assertTrue(self.button("old").hasFocus())

    def test_created_services_have_their_own_section_and_footer_color_in_list_and_grid(self):
        from PySide6.QtGui import QColor, QPalette

        self.view.set_records([service("new", "created", "Created"),
                               service("old", "exited", "Exited (0) 1 hour ago")])
        created = self.button("new")
        self.button("Created (1)").click()
        self.assertFalse(created.isVisible())
        self.button("Stopped (1)")
        self.button("old")
        self.button("Created (1)").click()
        for mode in ("list", "grid"):
            self.view.set_mode(mode)
            row = self.button("new")
            self.assertEqual(row.accessibleDescription().splitlines()[0], "Created")
            self.assertEqual(self.button("old").accessibleDescription().splitlines()[0], "Stopped")
            self.assertTrue(self.button("Start new").isEnabled())
            for background, blue in (("white", "#136cb0"), ("black", "#69baff")):
                palette = self.view.palette()
                palette.setColor(QPalette.ColorRole.Window, QColor(background))
                self.view.setPalette(palette)
                image = row.grab().toImage()
                self.assertTrue(any(image.pixelColor(x, y).name() == blue
                                    for y in range(image.height()) for x in range(image.width())))

    def test_grid_rows_fit_visible_content_and_align_controls(self):
        self.view.resize(650, 600)
        self.view.set_mode("grid")
        self.view.set_detail(2)
        sparse = {"ID": "api-id", "Names": "api", "State": "running"}
        self.view.set_records([service("web"), sparse, dict(sparse, ID="db-id", Names="db")])
        web, api, db = (self.button(name) for name in ("web", "api", "db"))
        self.assertEqual(web.geometry().bottom(), api.geometry().bottom())
        self.assertGreater(db.y(), web.geometry().bottom())
        self.assertLess(db.height(), web.height())
        self.assertLessEqual(db.height(), max(36, 2 * db.fontMetrics().height()) + 16)
        self.assertEqual(self.button("Stop web").y(), self.button("Stop db").y())
        self.view.set_records([sparse, service("web"), dict(sparse, ID="db-id", Names="db")])
        self.assertGreater(self.button("db").y(), self.button("web").geometry().bottom())

    def test_existing_rows_follow_font_and_only_reserve_visible_lines(self):
        self.view.resize(500, 600)
        self.view.set_records([{"ID": "api-id", "Names": "api", "State": "created"}])
        for mode in ("list", "grid"):
            self.view.set_mode(mode)
            self.view.set_detail(1)
            row = self.button("api")
            self.view.set_detail(0)
            compact = row.height()
            self.view.set_detail(1)
            self.assertEqual(row.height(), compact)
            font = self.view.font()
            font.setPixelSize(30 if mode == "list" else 42)
            self.view.setFont(font)
            self.app.processEvents()
            self.assertGreater(row.height(), compact)
            self.assertGreaterEqual(row.height(), row.fontMetrics().height())
