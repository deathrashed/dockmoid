import os
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QListView, QPushButton, QSpinBox,
    QFrame, QMenu, QPlainTextEdit, QScrollBar, QTabWidget, QToolButton, QWidget,
    QStyle, QStyleOptionButton, QStyleOptionComboBox, QStyleOptionSpinBox, QTabBar, QTableView,
)

from dockmoid_app import theme
from dockmoid_app.components import ActionButton, Pill, Section
from dockmoid_app.hub_cards import HubCards
from dockmoid_app.inventory import InventoryView
from dockmoid_app.models import ContainerModel


def contrast(first, second):
    def level(color):
        r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
                   for v in color.getRgbF()[:3])
        return 0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05

    low, high = sorted((level(first), level(second)))
    return high / low


class ThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = tempfile.TemporaryDirectory()
        cls.addClassCleanup(config.cleanup)
        environment = patch.dict(os.environ, XDG_CONFIG_HOME=config.name, XDG_CONFIG_DIRS=config.name,
                                 QT_QPA_PLATFORM="offscreen")
        environment.start()
        cls.addClassCleanup(environment.stop)
        cls.app = QApplication.instance() or QApplication(["dockmoid-theme-test"])

    def setUp(self):
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.app.setStyleSheet("")
        self.addCleanup(self.app.setStyle, self.app.style().objectName())
        native = patch.object(self.app, "_dockmoid_native_palette", None, create=True)
        native.start()
        self.addCleanup(native.stop)

    def test_explicit_surfaces_and_blue_ribbon_actions(self):
        theme.apply(self.app, "dark")
        palette = self.app.palette()
        for brush, expected in ((palette.window(), "#252525"), (palette.alternateBase(), "#2b2b2b"),
                                (palette.toolTipBase(), "#303030"), (palette.base(), "#202020"),
                                (palette.button(), "#3e3e3e"), (palette.dark(), "#3e3e3e"),
                                (palette.text(), "#fefefe"), (palette.placeholderText(), "#a6a6a6")):
            self.assertEqual(brush.color().name(), expected)
        theme.apply(self.app, "light")
        palette = self.app.palette()
        self.assertEqual(palette.window().color().name(), "#fefefe")
        self.assertEqual(palette.alternateBase().color().name(), "#f6f6f6")
        self.assertEqual(palette.text().color().name(), "#252525")
        self.assertEqual(palette.placeholderText().color().name(), "#5d5d5d")
        for mode in ("dark", "light", "system"):
            theme.apply(self.app, mode)
            button = QPushButton("Deploy")
            button.setProperty("primary", "true")
            button.ensurePolished()
            self.assertEqual(button.palette().button().color(), QColor("#2560ff"))
            self.assertEqual(button.palette().buttonText().color(), QColor("#fefefe"))
            self.assertGreaterEqual(contrast(button.palette().buttonText().color(), button.palette().button().color()), 4.5)
            palette = self.app.palette()
            link = palette.link().color()
            self.assertGreater(link.blue(), link.green())
            for bg in (palette.window(), palette.button(), palette.base(), palette.light()):
                self.assertGreaterEqual(contrast(link, bg.color()), 4.5)

    def test_secondary_button_has_visible_hover_feedback(self):
        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            panel = QWidget()
            panel.resize(300, 80)
            button = QPushButton("Cancel", panel)
            button.resize(120, 32)
            panel.show()
            self.addCleanup(panel.close)
            self.app.processEvents()
            button.clearFocus()
            QTest.mouseMove(panel, panel.rect().center())
            resting = button.grab().toImage()
            QTest.mouseMove(button, button.rect().center())
            self.assertNotEqual(button.grab().toImage(), resting)
            panel.close()

    def test_pressed_primary_keeps_light_icons_visible(self):
        for mode in ("light", "dark"):
            theme.apply(self.app, mode)
            button = QPushButton("Deploy")
            button.setProperty("primary", True)
            button.resize(120, 32)
            button.setDown(True)
            pressed = button.grab().toImage().scaled(button.size()).pixelColor(6, 12)
            self.assertGreaterEqual(contrast(pressed, self.app.palette().highlightedText().color()), 3)
            self.assertNotEqual(pressed, self.app.palette().highlight().color())

    def test_system_restores_native_dark_surfaces_with_blue_actions(self):
        native = self.app.palette()
        role = QPalette.ColorRole
        surfaces = {role.Window: "#202124", role.WindowText: "#f1f2f3", role.Base: "#161718",
                    role.Button: "#343539", role.AlternateBase: "#272829"}
        for key, value in surfaces.items():
            native.setColor(key, QColor(value))
        native.setColor(role.Highlight, QColor("red"))
        self.app.setPalette(native)
        with patch.object(self.app, "styleHints", return_value=object()):
            theme.apply(self.app, "light")
            self.assertGreater(self.app.palette().window().color().lightness(), 128)
            theme.apply(self.app, "system")
        palette = self.app.palette()
        for key, value in surfaces.items():
            self.assertEqual(palette.color(key), QColor(value))
        self.assertEqual(palette.highlight().color(), QColor("#2560ff"))
        self.assertEqual(palette.highlightedText().color(), QColor("#fefefe"))

    def test_hub_title_tracks_link_colour(self):
        panel = HubCards()
        panel.set_results([{"Name": "web"}])
        panel.show()
        self.addCleanup(panel.close)
        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            self.app.processEvents()
            title = next(label for label in panel.findChildren(QLabel)
                         if label.isVisible() and label.accessibleName() == "web")
            self.assertEqual(title.palette().windowText().color(), self.app.palette().link().color())

    def test_inventory_selection_matches_table_in_list_and_grid(self):
        view = InventoryView()
        view.resize(640, 400)
        view.set_records([{"Names": "web", "ID": "demo", "State": "running", "Image": "example/web"}])
        view.show()
        self.addCleanup(view.close)
        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            table = QTableView()
            table.ensurePolished()
            fill = table.palette().highlight().color()
            self.assertGreater(fill.blue(), fill.green())
            self.assertNotEqual(fill, QColor(theme.ACCENT))
            self.assertGreaterEqual(contrast(fill, self.app.palette().link().color()), 4.5)
            for layout in ("list", "grid", "groups"):
                with self.subTest(mode=mode, layout=layout):
                    view.set_mode(layout)
                    self.app.processEvents()
                    row = next(b for b in view.findChildren(QAbstractButton)
                               if b.isVisible() and b.accessibleName() == "web")
                    view.select_id(None)
                    self.assertNotEqual(row.grab().toImage().pixelColor(6, 10), fill)
                    view.select_id("demo")
                    view.setFocus()
                    image = row.grab().toImage().scaled(row.size())
                    self.assertEqual(image.pixelColor(6, 10), fill)
                    self.assertGreaterEqual(contrast(fill, row.palette().windowText().color()), 4.5)

                    row.setFocus(Qt.FocusReason.TabFocusReason)
                    self.assertTrue(row.hasFocus())
                    focused = row.grab().toImage().scaled(row.size())
                    self.assertEqual(focused.pixelColor(6, 10), fill)
                    self.assertEqual(focused.pixelColor(row.width() // 2, 1), self.app.palette().text().color())

    def test_checked_controls_keep_selection_under_keyboard_focus(self):
        for mode in ("light", "dark"):
            theme.apply(self.app, mode)
            nav = QPushButton("Containers", checkable=True, checked=True)
            nav.setProperty("nav", True)
            tabs = QTabBar()
            tabs.addTab("Logs")
            tool = QToolButton(objectName="tool", text="Grid", checkable=True, checked=True)
            for control in (nav, tool, tabs):
                with self.subTest(mode=mode, control=type(control).__name__):
                    control.show()
                    self.addCleanup(control.close)
                    self.app.processEvents()
                    control.clearFocus()
                    size = control.sizeHint()
                    before = control.grab().toImage().scaled(control.size())
                    control.setFocus(Qt.FocusReason.TabFocusReason)
                    self.assertTrue(control.hasFocus())
                    after = control.grab().toImage().scaled(control.size())
                    self.assertEqual(control.sizeHint(), size)
                    x = control.width() // 2
                    self.assertEqual(after.pixelColor(x, 1), self.app.palette().text().color())
                    self.assertNotEqual(before.pixelColor(x, 0), after.pixelColor(x, 0))
                    self.assertEqual(before.pixelColor(4, 6), after.pixelColor(4, 6))
                    control.close()

    def test_state_pills_and_cells_keep_created_distinct_and_readable(self):
        states = ("running", "unhealthy", "created", "exited")
        model = ContainerModel(grouped=False)
        model.set_containers([{"State": state} for state in states])
        pill = Pill()
        for mode in ("light", "dark"):
            theme.apply(self.app, mode)
            palette = self.app.palette()
            colours = set()
            for row in range(model.rowCount()):
                state = model.index(row, 2).data()
                pill.set_state(state)
                pill.ensurePolished()
                foreground = model.index(row, 2).data(Qt.ItemDataRole.ForegroundRole)
                colours.add(foreground.name())
                if state == "exited":
                    self.assertEqual(foreground.name(), "#d3d3d3" if mode == "dark" else "#3e3e3e")
                self.assertEqual(foreground, pill.palette().windowText().color())
                for background in (pill.palette().window(), palette.window(), palette.alternateBase()):
                    self.assertGreaterEqual(contrast(foreground, background.color()), 4.5)
            self.assertEqual(len(colours), len(states))

    def test_group_background_tracks_active_palette(self):
        model = ContainerModel()
        model.set_containers([{"Names": "web", "State": "running"}])
        group = model.index(0, 0)
        for mode in ("light", "dark"):
            with self.subTest(mode=mode):
                theme.apply(self.app, mode)
                self.assertEqual(group.data(Qt.ItemDataRole.BackgroundRole), self.app.palette().button().color())

    def test_dark_table_selection_uses_theme_text(self):
        theme.apply(self.app, "dark")
        table = QTableView()
        table.ensurePolished()
        self.assertEqual(table.palette().highlightedText().color(), self.app.palette().text().color())

    def test_system_restores_native_light_appearance_without_scheme_api(self):
        palette = self.app.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("white"))
        self.app.setPalette(palette)
        with patch.object(self.app, "styleHints", return_value=object()):
            theme.apply(self.app, "dark")
            theme.apply(self.app, "system")
        self.assertEqual(self.app.palette().window().color(), QColor("white"))

    @unittest.skipUnless(hasattr(Qt, "ColorScheme"), "Requires Qt 6.5")
    def test_system_reads_current_platform_scheme(self):
        with patch.object(self.app, "styleHints") as hints:
            native = self.app.palette().window().color()
            theme.apply(self.app, "light")
            hints.return_value.colorScheme.return_value = Qt.ColorScheme.Dark
            theme.apply(self.app, "system")
            self.assertEqual(self.app.palette().window().color().name(), "#252525")
            hints.return_value.colorScheme.return_value = Qt.ColorScheme.Light
            theme.apply(self.app, "system")
            self.assertEqual(self.app.palette().window().color(), native)

    def test_widget_surfaces_and_inset_fields(self):
        for mode in ("dark", "light"):
            with self.subTest(mode=mode):
                theme.apply(self.app, mode)
                window = self.app.palette().window().color()
                card = QFrame(objectName="card")
                card.ensurePolished()
                panel = card.palette().window().color()
                self.assertEqual(panel, self.app.palette().toolTipBase().color())
                self.assertLessEqual(abs(panel.lightness() - window.lightness()), 24)
                field = QLineEdit()
                field.ensurePolished()
                base = field.palette().base().color()
                self.assertEqual(base, self.app.palette().base().color())
                if mode == "dark":
                    self.assertLess(base.lightness(), panel.lightness())
                else:
                    self.assertGreaterEqual(base.lightness(), panel.lightness())
                self.assertGreaterEqual(contrast(base, field.palette().placeholderText().color()), 4.5)
                self.assertGreaterEqual(field.sizeHint().height(), 24)
                self.assertLessEqual(field.sizeHint().height(), field.fontMetrics().height() + 12)

    def test_heading_hierarchy_preserves_desktop_font(self):
        font = self.app.font()
        theme.apply(self.app, "dark")
        heights = []
        for name in ("muted", "sectionTitle", "pageTitle"):
            label = QLabel("Containers")
            label.setObjectName(name)
            label.ensurePolished()
            self.assertEqual(label.font().family(), font.family())
            heights.append(label.fontMetrics().height())
        self.assertLess(heights[0], heights[1])
        self.assertLess(heights[1], heights[2])
        self.assertLessEqual(heights[2], heights[0] * 1.4)

    def test_toolbar_and_footer_have_only_an_inner_separator(self):
        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            for name, y in (("toolbar", 31), ("footer", 0)):
                with self.subTest(mode=mode, name=name):
                    frame = QFrame(objectName=name)
                    frame.resize(64, 32)
                    image = frame.grab().toImage().scaled(frame.size())
                    self.assertEqual(image.pixelColor(32, y), self.app.palette().dark().color())
                    self.assertEqual(image.pixelColor(32, 31 - y), self.app.palette().window().color())

    def test_inline_tools_and_flat_tabs_keep_selection_geometry(self):
        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            tool = QToolButton(objectName="tool", text="Deploy", checkable=True)
            tool.setIcon(tool.style().standardIcon(QStyle.SP_DirIcon))
            tool.ensurePolished()
            tabs = QTabWidget()
            tabs.addTab(QWidget(), "Logs")
            tabs.addTab(QWidget(), "Health")
            tabs.ensurePolished()
            bar = tabs.tabBar()
            with self.subTest(mode=mode):
                self.assertEqual(tool.toolButtonStyle(), Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                self.assertEqual(tabs.tabPosition(), QTabWidget.TabPosition.North)
                self.assertLessEqual(tool.sizeHint().height(), max(tool.iconSize().height(), tool.fontMetrics().height()) + 12)
                tool.resize(tool.sizeHint())
                tool.setChecked(True)
                tabs.resize(300, 150)
                tabs.grab()
                rect = bar.tabRect(0)
                self.assertGreaterEqual(rect.height(), 24)
                self.assertLessEqual(rect.height(), bar.fontMetrics().height() + 14)
                edge = QColor(theme.CORNFLOWER_BLUE if mode == "dark" else theme.ACCENT)
                for widget, area in ((bar, rect), (tool, tool.rect())):
                    image = widget.grab(area).toImage()
                    scale = image.devicePixelRatio()
                    x = image.width() // 2
                    fill = image.pixelColor(round(4 * scale), image.height() // 2)
                    line = [image.pixelColor(x, image.height() - i) for i in range(1, round(4 * scale) + 1)]
                    self.assertIn(edge, line[:round(2 * scale)])
                    coverage = sum((pixel.red() - fill.red()) / (edge.red() - fill.red()) for pixel in line)
                    self.assertAlmostEqual(coverage / scale, 2, delta=0.1)
                    self.assertGreaterEqual(contrast(edge, fill), 3)
                    self.assertGreaterEqual(contrast(self.app.palette().text().color(), fill), 4.5)
                tabs.setCurrentIndex(1)
                self.assertEqual(bar.tabRect(0), rect)
                self.assertNotEqual(bar.grab(rect).toImage().scaled(rect.size()).pixelColor(8, rect.height() - 1), edge)
                tabs.setTabPosition(QTabWidget.TabPosition.South)
                theme.apply(self.app, mode)
                self.assertEqual(tabs.tabPosition(), QTabWidget.TabPosition.South)

    def test_tables_and_read_only_viewers_run_to_the_edges(self):
        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            table = QTableView()
            viewer = QPlainTextEdit(objectName="viewer")
            table.ensurePolished()
            viewer.ensurePolished()
            self.assertFalse(table.showGrid())
            self.assertTrue(table.alternatingRowColors())
            self.assertEqual(table.frameWidth(), 0)
            self.assertTrue(viewer.isReadOnly())
            self.assertFalse(QPlainTextEdit().isReadOnly())
            self.assertEqual(viewer.palette().base().color(), self.app.palette().window().color())
            stripe = table.palette().alternateBase().color()
            self.assertTrue(1 < abs(stripe.lightness() - table.palette().base().color().lightness()) < 16)

    def test_inspector_disclosure_has_one_separator_and_visible_focus(self):
        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            panel = QFrame(objectName="inspector")
            section = Section("Storage", panel)
            section.resize(200, section.sizeHint().height())
            panel.show()
            self.addCleanup(panel.close)
            self.app.processEvents()
            section.toggle.clearFocus()
            self.assertEqual(panel.palette().window(), self.app.palette().alternateBase())
            image = section.grab().toImage().scaled(section.size())
            self.assertEqual(image.pixelColor(100, 0), self.app.palette().dark().color())
            size = section.toggle.sizeHint()
            before = section.toggle.grab().toImage()
            section.toggle.setFocus(Qt.FocusReason.TabFocusReason)
            self.assertNotEqual(section.toggle.grab().toImage(), before)
            self.assertEqual(section.toggle.sizeHint(), size)
            panel.close()

    def test_secondary_actions_are_compact_and_lose_elevation_when_disabled(self):
        for mode in ("light", "dark"):
            theme.apply(self.app, mode)
            button = ActionButton("Stop")
            button.resize(button.sizeHint())
            self.assertLessEqual(button.height(), button.fontMetrics().height() + 12)
            image = button.grab().toImage().scaled(button.size())
            x = button.width() // 2
            self.assertEqual(image.pixelColor(x, 0), self.app.palette().button().color())
            self.assertNotEqual(image.pixelColor(x, 0), image.pixelColor(x, button.height() - 1))
            button.set_availability(False, "Offline")
            disabled = button.grab().toImage().scaled(button.size())
            self.assertEqual(disabled.pixelColor(x, 0), disabled.pixelColor(x, button.height() - 1))
            self.assertNotEqual(disabled.pixelColor(x, 0), image.pixelColor(x, 0))

    def test_density_and_data_label_roles(self):
        self.assertEqual((theme.PAGE, theme.GAP, theme.TIGHT, theme.SECTION, theme.ROW), (12, 8, 4, 16, 26))
        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            caption = QLabel("Image", objectName="caption")
            value = QLabel("caddy", objectName="value")
            for label in (caption, value):
                label.ensurePolished()
                self.assertGreaterEqual(contrast(label.palette().windowText().color(), label.palette().window().color()), 4.5)
            self.assertLess(caption.font().pointSizeF(), value.font().pointSizeF())
            self.assertNotEqual(caption.palette().windowText().color(), value.palette().windowText().color())

    def test_selection_is_consistent_after_theme_switch(self):
        combo = QComboBox()
        views = (QTableView(), QListView(), combo.view())
        for view in views:
            view.ensurePolished()
        for mode in ("light", "dark"):
            theme.apply(self.app, mode)
            for view in views:
                with self.subTest(mode=mode, view=type(view).__name__):
                    palette = view.palette()
                    self.assertEqual(palette.highlight().color(), views[0].palette().highlight().color())
                    self.assertEqual(palette.highlightedText().color(), self.app.palette().text().color())
                    self.assertGreaterEqual(contrast(palette.highlight().color(), palette.highlightedText().color()), 4.5)

    def test_disabled_actions_lose_emphasis_and_remain_readable(self):
        for mode in ("light", "dark"):
            theme.apply(self.app, mode)
            for variant in ("primary", "danger", "nav"):
                with self.subTest(mode=mode, variant=variant):
                    button = QPushButton("Restart")
                    button.setProperty(variant, True)
                    button.setDisabled(True)
                    button.ensurePolished()
                    palette = button.palette()
                    self.assertNotEqual(palette.button().color(), QColor(theme.ACCENT))
                    self.assertGreaterEqual(contrast(palette.buttonText().color(), palette.button().color()), 4.5)

    def test_keyboard_focus_marks_field_without_resizing(self):
        for mode in ("light", "dark"):
            with self.subTest(mode=mode):
                theme.apply(self.app, mode)
                field = QLineEdit()
                field.show()
                self.addCleanup(field.close)
                self.app.processEvents()
                field.clearFocus()
                size = field.sizeHint()
                field.setFocus(Qt.FocusReason.TabFocusReason)
                self.assertTrue(field.hasFocus())
                image = field.grab().toImage()
                edge = image.pixelColor(image.width() // 2, 0)
                self.assertGreaterEqual(contrast(edge, field.palette().base().color()), 3)
                self.assertEqual(field.sizeHint(), size)

    def test_tab_and_spin_focus_are_visible(self):
        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            tabs = QTabBar()
            tabs.addTab("Logs")
            tabs.addTab("Events")
            for widget in (tabs, QSpinBox()):
                with self.subTest(mode=mode, control=type(widget).__name__):
                    widget.show()
                    self.addCleanup(widget.close)
                    self.app.processEvents()
                    widget.clearFocus()
                    before = widget.grab().toImage()
                    widget.setFocus(Qt.FocusReason.TabFocusReason)
                    self.assertTrue(widget.hasFocus())
                    self.assertNotEqual(before, widget.grab().toImage())
                    widget.close()

    def test_checkbox_press_is_visible_before_toggle_without_moving_focus_or_mark(self):
        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            box = QCheckBox("Wrap")
            box.resize(box.sizeHint())
            box.show()
            self.addCleanup(box.close)
            self.app.processEvents()
            box.setFocus(Qt.FocusReason.TabFocusReason)
            QTest.mouseMove(box, box.rect().center())
            option = QStyleOptionButton()

            def indicator():
                box.initStyleOption(option)
                return box.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, box)

            rect = indicator()
            size = box.sizeHint()
            gap = rect.right() + 3
            for checked in (False, True):
                with self.subTest(mode=mode, checked=checked):
                    self.assertTrue(box.hasFocus())
                    before = box.grab().toImage().scaled(box.size())
                    QTest.mousePress(box, Qt.MouseButton.LeftButton)
                    try:
                        self.assertTrue(box.isDown())
                        self.assertEqual(box.isChecked(), checked)
                        self.assertEqual(indicator(), rect)
                        self.assertEqual(box.sizeHint(), size)
                        pressed = box.grab().toImage().scaled(box.size())
                        self.assertEqual(pressed.pixelColor(gap, 0), before.pixelColor(gap, 0))
                        self.assertNotEqual(pressed.pixelColor(gap, 6), before.pixelColor(gap, 6))
                        if not checked:
                            self.assertNotEqual(pressed.copy(rect), before.copy(rect))
                    finally:
                        QTest.mouseRelease(box, Qt.MouseButton.LeftButton)
                    self.assertEqual(box.isChecked(), not checked)
                    self.assertEqual(indicator(), rect)
                    released = box.grab().toImage().scaled(box.size())
                    self.assertEqual(released.pixelColor(gap, 6), before.pixelColor(gap, 6))
                    self.assertNotEqual(released.copy(rect), pressed.copy(rect))
            box.close()

    def test_checkbox_outline_and_mark_have_contrast_without_layout_shift(self):
        for mode in ("dark", "light"):
            with self.subTest(mode=mode):
                theme.apply(self.app, mode)
                box = QCheckBox("Keep running")
                box.resize(box.sizeHint())
                option = QStyleOptionButton()
                box.initStyleOption(option)
                rect = box.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, box)
                empty = box.grab(rect).toImage().scaled(rect.size())
                middle = rect.height() // 2
                outline = empty.pixelColor(1, middle)
                self.assertGreaterEqual(contrast(outline, box.palette().window().color()), 3)
                self.assertGreaterEqual(contrast(outline, empty.pixelColor(rect.center() - rect.topLeft())), 3)
                box.setChecked(True)
                box.initStyleOption(option)
                self.assertEqual(box.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, box), rect)
                checked = box.grab(rect).toImage().scaled(rect.size())
                marks = sum(contrast(checked.pixelColor(x, y), empty.pixelColor(x, y)) >= 3
                            for x in range(3, rect.width() - 3) for y in range(3, rect.height() - 3))
                self.assertGreaterEqual(marks, 10)

    def test_menu_selection_stands_out_without_moving_items(self):
        for mode in ("dark", "light"):
            with self.subTest(mode=mode):
                theme.apply(self.app, mode)
                menu = QMenu()
                action = menu.addAction("Restart")
                menu.addSeparator()
                menu.addAction("Remove").setEnabled(False)
                menu.resize(menu.sizeHint())
                area = menu.actionGeometry(action)
                point = area.center()
                point.setX(area.left() + 6)
                normal = menu.grab().toImage().scaled(menu.size()).pixelColor(point)
                menu.setActiveAction(action)
                selected = menu.grab().toImage().scaled(menu.size()).pixelColor(point)
                self.assertGreaterEqual(contrast(normal, selected), 3)
                self.assertGreaterEqual(contrast(selected, menu.palette().highlightedText().color()), 4.5)
                self.assertEqual(menu.actionGeometry(action), area)

    def test_disabled_scroll_thumb_loses_emphasis(self):
        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            for orientation, size in ((Qt.Vertical, (12, 120)), (Qt.Horizontal, (120, 12))):
                with self.subTest(mode=mode, orientation=orientation):
                    bar = QScrollBar(orientation)
                    bar.resize(*size)
                    bar.setRange(0, 100)
                    bar.setValue(50)
                    point = bar.rect().center()
                    handle = bar.grab().toImage().scaled(bar.size()).pixelColor(point)
                    window = self.app.palette().window().color()
                    self.assertGreaterEqual(contrast(handle, window), 3)
                    bar.setDisabled(True)
                    disabled = bar.grab().toImage().scaled(bar.size()).pixelColor(point)
                    self.assertLess(contrast(disabled, window), contrast(handle, window))

    def test_field_contrast_and_continuous_focus_ring(self):
        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            for field in (QLineEdit("local"), QComboBox(), QSpinBox()):
                with self.subTest(mode=mode, control=type(field).__name__):
                    field.resize(160, 30)
                    resting = field.grab().toImage().scaled(field.size())
                    base = field.palette().base().color()
                    self.assertEqual(resting.pixelColor(158, 8), base)
                    self.assertGreaterEqual(contrast(resting.pixelColor(0, 8), base), 3)
                    field.show()
                    self.addCleanup(field.close)
                    self.app.processEvents()
                    field.clearFocus()
                    size = field.sizeHint()
                    field.setFocus(Qt.FocusReason.TabFocusReason)
                    self.assertTrue(field.hasFocus())
                    image = field.grab().toImage().scaled(field.size())
                    edge = image.pixelColor(0, 8)
                    self.assertNotEqual(edge, resting.pixelColor(0, 8))
                    self.assertGreaterEqual(contrast(edge, base), 3)
                    self.assertEqual(image.pixelColor(159, 8), edge)
                    self.assertEqual(field.sizeHint(), size)
                    field.setDisabled(True)
                    palette = field.palette()
                    self.assertGreaterEqual(contrast(palette.text().color(), palette.base().color()), 4.5)

    def test_spin_and_dropdown_arrows_are_visible_in_their_hit_areas(self):
        for mode in ("dark", "light"):
            theme.apply(self.app, mode)
            spin = QSpinBox()
            spin.setValue(5)
            combo = QComboBox()
            combo.addItem("docker")
            for widget, option, control, part in (
                (spin, QStyleOptionSpinBox(), QStyle.CC_SpinBox, QStyle.SC_SpinBoxUp),
                (spin, QStyleOptionSpinBox(), QStyle.CC_SpinBox, QStyle.SC_SpinBoxDown),
                (combo, QStyleOptionComboBox(), QStyle.CC_ComboBox, QStyle.SC_ComboBoxArrow),
            ):
                with self.subTest(mode=mode, part=part.name, widget=type(widget).__name__):
                    widget.resize(widget.sizeHint())
                    widget.initStyleOption(option)
                    rect = widget.style().subControlRect(control, option, part, widget)
                    self.assertGreaterEqual(rect.width(), 24)
                    image = widget.grab(rect).toImage()
                    scale = image.devicePixelRatio()
                    dx, dy = round(4 * scale), round(2 * scale)
                    background = image.pixelColor(dx, image.height() // 2)
                    pixels = sum(contrast(image.pixelColor(x, y), background) >= 3
                                 for x in range(dx, image.width() - dx) for y in range(dy, image.height() - dy))
                    self.assertGreaterEqual(pixels / scale ** 2, 10)
