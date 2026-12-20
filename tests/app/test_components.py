import os
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QToolButton, QVBoxLayout

from dockmoid_app import components, theme
from dockmoid_app.components import ActionButton, Card, EmptyState, Pill
from dockmoid_app.models import ContainerModel, RecordModel


Role = Qt.ItemDataRole
Align = Qt.AlignmentFlag


class ComponentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = tempfile.TemporaryDirectory()
        cls.addClassCleanup(config.cleanup)
        environment = patch.dict(os.environ, XDG_CONFIG_HOME=config.name, XDG_CONFIG_DIRS=config.name,
                                 QT_QPA_PLATFORM="offscreen")
        environment.start()
        cls.addClassCleanup(environment.stop)
        cls.app = QApplication.instance() or QApplication(["dockmoid-components-test"])

    def test_card_and_empty_message_use_shared_styles_and_wrap_plain_text(self):
        card = Card()
        self.assertEqual(card.objectName(), "card")
        self.assertTrue(card.testAttribute(Qt.WidgetAttribute.WA_StyledBackground))
        empty = EmptyState("No matches", "Try <all> instead", card)
        for label, name in ((empty.title, "sectionTitle"), (empty.detail, "muted")):
            self.assertIs(empty.findChild(QLabel, name), label)
            self.assertEqual(label.styleSheet(), "")
            self.assertTrue(label.wordWrap())
            self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)

    def test_updated_error_can_be_copied_without_markup_or_clipping(self):
        empty = EmptyState("No matches", "Try another filter")
        empty.resize(260, 220)
        empty.show()
        self.addCleanup(empty.close)
        error = "Cannot open <socket> /" + "x" * 90
        empty.title.setText("Connection failed")
        empty.detail.setText(error)
        self.app.processEvents()
        self.assertLessEqual(empty.width(), 260)
        self.assertTrue(empty.detail.focusPolicy() & Qt.FocusPolicy.TabFocus)
        empty.detail.setFocus()
        QTest.keyClick(empty.detail, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(empty.detail, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.app.clipboard().text(), error)

    def test_section_disclosure_preserves_body_and_keyboard_focus(self):
        section = components.Section("Mounts", expanded=False)
        self.assertIsInstance(section.body, QVBoxLayout)
        toggle = section.toggle
        self.assertIsInstance(toggle, QToolButton)
        self.assertEqual(toggle.accessibleName(), "Mounts")
        self.assertTrue(toggle.focusPolicy() & Qt.FocusPolicy.TabFocus)
        label = QLabel("/data")
        section.body.addWidget(label)
        section.show()
        self.addCleanup(section.close)
        self.app.processEvents()
        self.assertFalse(label.isVisible())
        self.assertFalse(toggle.isChecked())
        self.assertEqual(toggle.arrowType(), Qt.RightArrow)
        toggle.setFocus()
        QTest.keyClick(toggle, Qt.Key_Space)
        self.assertTrue(toggle.hasFocus())
        self.assertTrue(label.isVisible())
        self.assertTrue(toggle.isChecked())
        self.assertEqual(toggle.arrowType(), Qt.DownArrow)
        self.assertIn("expanded", toggle.accessibleDescription().lower())
        QTest.mouseClick(toggle, Qt.LeftButton)
        self.assertFalse(label.isVisible())
        self.assertIn("collapsed", toggle.accessibleDescription().lower())
        toggle.setChecked(True)
        self.assertTrue(label.isVisible())
        self.assertTrue(components.Section("Details", section).toggle.isChecked())

    def test_compact_controls_and_empty_detail(self):
        button = ActionButton("Start")
        self.assertEqual(button.minimumHeight(), 26)
        self.assertLessEqual(button.sizeHint().height(), button.fontMetrics().height() + 12)
        empty = EmptyState("No containers", "")
        self.assertTrue(empty.detail.isHidden())
        empty.detail.setText("Deploy a container")
        self.assertFalse(empty.detail.isHidden())
        empty.detail.setText("")
        self.assertTrue(empty.detail.isHidden())
        self.assertEqual(Card().contentsMargins().left(), 4)

    def test_action_describes_the_current_operation_or_blocker(self):
        button = ActionButton("Restart", primary=True)
        self.assertEqual(button.property("primary"), "true")
        self.assertEqual(button.accessibleName(), "Restart")
        self.assertTrue(button.focusPolicy() & Qt.FocusPolicy.TabFocus)
        button.set_availability(False, "Select a container")
        self.assertFalse(button.isEnabled())
        self.assertEqual(button.toolTip(), "Select a container")
        self.assertEqual(button.accessibleDescription(), button.toolTip())
        button.set_availability(True, "Restart this container")
        self.assertTrue(button.isEnabled())
        self.assertEqual(button.accessibleDescription(), "Restart this container")
        button.set_availability(False)
        self.assertIn("unavailable", button.accessibleDescription().lower())
        self.assertEqual(button.toolTip(), button.accessibleDescription())

    def test_keyboard_help_tracks_action_and_escapes_engine_feedback(self):
        button = ActionButton("Restart")
        button.set_availability(False, "<b>Offline</b>")
        self.assertEqual(button.accessibleDescription(), "<b>Offline</b>")
        self.assertNotIn("<b>", button.toolTip())
        self.assertEqual(button.whatsThis(), button.toolTip())
        button.set_availability(True, "Restart")
        self.assertIn("Restart", button.whatsThis())
        self.assertIn("container", button.toolTip())
        self.assertNotIn("Offline", button.statusTip())
        self.assertEqual(button.statusTip(), button.accessibleDescription())

    def test_state_stays_compact_and_copyable_after_a_change(self):
        pill = Pill("running")
        pill.show()
        self.addCleanup(pill.close)
        pill.set_state("restarting")
        self.app.processEvents()
        self.assertLessEqual(pill.sizeHint().height(), pill.fontMetrics().height() + 4)
        self.assertTrue(pill.focusPolicy() & Qt.FocusPolicy.TabFocus)
        pill.setFocus()
        QTest.keyClick(pill, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(pill, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.app.clipboard().text(), "Restarting")

    def test_live_state_colours_follow_theme_without_rebuilding_rows(self):
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.app.setStyleSheet("")
        self.addCleanup(self.app.setStyle, self.app.style().objectName())
        native = patch.object(self.app, "_dockmoid_native_palette", None, create=True)
        native.start()
        self.addCleanup(native.stop)
        model = ContainerModel(grouped=False)
        model.set_containers([{"State": "running"}, {"State": "unhealthy"}, {"State": "paused"}])
        card = Card()
        pill = Pill("running", card)
        card.show()
        self.addCleanup(card.close)
        samples = []
        for mode in ("light", "dark", "light"):
            theme.apply(self.app, mode)
            self.app.processEvents()
            palette = pill.palette()
            colours = [model.index(row, 2).data(Role.ForegroundRole) for row in range(3)]
            self.assertEqual(len({colour.name() for colour in colours if colour}), 3)
            samples.append((palette.window().color(), palette.windowText().color(), *colours))
            self.app.processEvents()
            self.assertEqual(pill.palette(), palette)
        self.assertEqual(samples[0], samples[2])
        for light, dark in zip(*samples[:2]):
            self.assertGreater(abs(light.lightness() - dark.lightness()), 50)

    def test_child_pill_tracks_palette_only_changes(self):
        self.addCleanup(self.app.setPalette, self.app.palette())
        card = Card()
        pill = Pill("dead", card)
        card.show()
        self.addCleanup(card.close)
        for colour in ("white", "black", "white"):
            palette = self.app.palette()
            palette.setColor(QPalette.ColorRole.Window, QColor(colour))
            self.app.setPalette(palette)
            self.app.processEvents()
            foreground = pill.palette().windowText().color()
            self.assertGreater(foreground.red(), foreground.green())
            self.assertEqual(foreground.lightness() > 128, colour == "black")

    def test_pill_exposes_state_as_text_even_for_unknown_values(self):
        pill = Pill()
        for state, text in ((" UNHEALTHY ", "Unhealthy"), (None, "Unknown")):
            pill.set_state(state)
            self.assertEqual(pill.text(), text)
            self.assertIn(text, pill.accessibleName())
            self.assertEqual(pill.textFormat(), Qt.TextFormat.PlainText)

    def test_grouping_and_full_container_cell_context(self):
        model = ContainerModel()
        image = "registry/" + "long-name" * 20
        record = {"Names": "api", "State": "running", "Image": image, "ID": "abc123"}
        model.set_containers([{"Names": "worker", "State": "dead"}, record])
        group = model.index(0, 0)
        self.assertFalse(group.flags() & Qt.ItemFlag.ItemIsSelectable)
        self.assertIn("Running", group.data(Role.AccessibleTextRole))
        self.assertIs(model.record_at(1), record)
        cell = model.index(1, 1)
        self.assertEqual(cell.data(), image)
        self.assertIn(image, cell.data(Role.ToolTipRole))
        self.assertIn("abc123", cell.data(Role.ToolTipRole))
        for text in ("api", "Image", image):
            self.assertIn(text, cell.data(Role.AccessibleTextRole))
        self.assertEqual(model.index(1, 2).data(Role.TextAlignmentRole), Align.AlignCenter)
        model.set_filter("worker")
        self.assertEqual(model.rowCount(), 2)
        self.assertEqual(model.index(1, 0).data(), "worker")

    def test_only_failed_and_unhealthy_container_statuses_are_emphasised(self):
        model = ContainerModel(grouped=False)
        for state, status, health, warning in (
            ("exited", "Exited (1) 2 days ago", "", True),
            ("running", "Up 1 hour (unhealthy)", "", True),
            ("running", "Up 1 hour", "unhealthy", True),
            ("dead", "Dead", "", True),
            ("running", "Up 1 hour (healthy)", "healthy", False),
            ("restarting", "Restarting (1)", "", False),
            *(("exited", f"Exited ({code})", "", False) for code in (0, 130, 137, 143)),
        ):
            with self.subTest(state=state, status=status, health=health):
                model.set_containers([{"Names": "api", "State": state, "Status": status, "Health": health}])
                cell = model.index(0, 3)
                self.assertTrue(cell.flags() & Qt.ItemFlag.ItemIsSelectable)
                self.assertEqual(cell.data(Role.AccessibleTextRole), f"api, Status: {status}")
                if state == "exited":
                    self.assertEqual(cell.data(), status)
                colour = cell.data(Role.ForegroundRole)
                if warning:
                    self.assertIsInstance(colour, QColor)
                    self.assertGreater(colour.red(), colour.green())
                else:
                    self.assertIsNone(colour)

    def test_unhealthy_status_leads_with_warning_and_preserves_engine_values(self):
        model = ContainerModel()
        status = "Up 3 hours (unhealthy)"
        record = {"Names": "api", "ID": "abc123", "State": "running", "Status": status}
        model.set_containers([record])
        cell = model.index(1, 3)
        self.assertEqual(cell.data(), "Unhealthy · Up 3 hours")
        self.assertIn(status, cell.data(Role.ToolTipRole))
        self.assertIn("abc123", cell.data(Role.ToolTipRole))
        self.assertIn(status, cell.data(Role.AccessibleTextRole))
        self.assertEqual(model.record_at(1)["Status"], status)
        self.assertEqual(model.index(1, 2).data(), "running")
        self.assertIn("Running", model.index(0, 0).data())
        healthy = "Up 3 hours (healthy)"
        model.set_containers([{**record, "Status": healthy}])
        self.assertEqual(model.index(1, 3).data(), healthy)

    def test_record_roles_follow_column_names_and_preserve_numeric_zero(self):
        model = RecordModel()
        detail = "Long description " * 25
        model.set_records([{"Name": "api", "Stars": 0, "Description": detail, "State": "dead"}],
                          ("Stars", "Description", "Name", "State"))
        stars = model.index(0, 0)
        self.assertEqual(stars.data(), 0)
        self.assertEqual(stars.data(Role.TextAlignmentRole), Align.AlignRight | Align.AlignVCenter)
        self.assertIn("0", stars.data(Role.AccessibleTextRole))
        self.assertEqual(model.index(0, 1).data(Role.ToolTipRole), detail)
        self.assertIn("api", model.index(0, 1).data(Role.AccessibleTextRole))
        self.assertIn("Description", model.index(0, 1).data(Role.AccessibleTextRole))
        self.assertIsNotNone(model.index(0, 3).data(Role.ForegroundRole))
