import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea

from dockmoid_app.doctor_findings import DoctorFindings


class DoctorFindingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["doctor-test"])

    def setUp(self):
        self.panel = DoctorFindings()
        self.addCleanup(self.panel.close)
        self.panel.show()

    def text(self):
        self.app.processEvents()
        return "\n".join(label.text() for label in self.panel.findChildren(QLabel) if label.isVisible())

    def test_actions_target_exact_ids_even_with_identical_names(self):
        ids = ["a" * 63 + suffix for suffix in "12"]
        self.panel.set_records([dict(ID=cid, Names="worker", State="dead") for cid in ids])
        opened, logs, diagnoses = [], [], []
        self.panel.open_container.connect(opened.append)
        self.panel.view_logs.connect(logs.append)
        self.panel.diagnose.connect(diagnoses.append)
        for title in ("View logs", "Diagnose"):
            buttons = [b for b in self.panel.findChildren(QPushButton) if b.text() == title]
            self.assertEqual(len(buttons), 2)
            for cid, button in zip(reversed(ids), reversed(buttons)):
                self.assertIn(cid, button.accessibleDescription())
                self.assertIn(title, button.accessibleName())
                self.assertIn("worker", button.accessibleName())
                button.click()
        self.assertEqual(logs, ids[::-1])
        self.assertEqual(diagnoses, ids[::-1])
        self.assertEqual(opened, [])

    def test_diagnosis_gate_survives_refresh_and_leaves_logs_available(self):
        diagnoses, logs = [], []
        self.panel.diagnose.connect(diagnoses.append)
        self.panel.view_logs.connect(logs.append)
        self.panel.set_records([dict(ID="old", State="dead")])
        self.panel.set_diagnosis_enabled(False)
        for cid in ("old", "replacement"):
            if cid == "replacement":
                self.panel.set_records([dict(ID=cid, State="failed")])
            link, view, diagnose = self.panel.findChildren(QPushButton)
            self.assertTrue(link.isEnabled())
            self.assertFalse(diagnose.isEnabled())
            self.assertIn("unavailable", diagnose.accessibleDescription())
            self.assertIn(cid, diagnose.accessibleName())
            diagnose.click()
            QTest.keyClick(view, Qt.Key.Key_Space)
        self.assertEqual(logs, ["old", "replacement"])
        self.assertFalse(diagnoses)
        self.panel.set_diagnosis_enabled(True)
        self.assertNotIn("unavailable", diagnose.toolTip())
        QTest.keyClick(diagnose, Qt.Key.Key_Return)
        self.assertEqual(diagnoses, ["replacement"])

    def test_inventory_reasons_and_deep_links_without_private_evidence(self):
        opened = []
        self.panel.open_container.connect(opened.append)
        self.panel.set_records([
            {"ID": "1", "Names": "web", "Health": "unhealthy", "Command": "PRIVATE"},
            {"ID": "2", "Names": "dns", "Status": "Up (unhealthy) token=PRIVATE"},
            {"ID": "3", "State": "exited", "Status": "Exited (42) PRIVATE"},
            {"ID": "4", "State": "dead"}, {"ID": "5", "State": "paused"},
            {"ID": "6", "State": "restarting"}, {"ID": "7", "Health": "starting"},
        ])
        text = self.text().lower()
        for value in ("6 of 7", "unhealthy", "exit code 42", "dead", "paused", "restarting", "logs"):
            self.assertIn(value, text)
        for value in ("private", "crash loop", "inspected"):
            self.assertNotIn(value, text)
        for button in self.panel.findChildren(QPushButton):
            if button.objectName() == "containerLink":
                self.assertFalse(button.icon().isNull())
            button.click()
        self.assertCountEqual(opened, list("123456"))

    def test_refresh_distinguishes_missing_inventory_from_no_attention_signals(self):
        self.panel.set_records([{"State": "failed", "Names": "worker"}, {"ID": "a", "Status": "Restarting (1)"}])
        self.assertIn("2 of 2", self.text())
        self.assertIn("worker", self.text())
        self.assertEqual(len(self.panel.findChildren(QPushButton)), 3)
        self.panel.set_records([{"State": "exited", "Status": f"Exited ({code})"} for code in (0, 130, 137, 143)]
                               + [{"State": "running", "Status": "Up (healthy)"}, {}, {"State": "exited"}])
        self.assertIn("0 of 7", self.text())
        self.assertNotIn("worker", self.text())
        self.assertFalse(self.panel.findChildren(QPushButton))
        self.panel.set_records([])
        self.assertIn("No containers", self.text())

    def test_no_findings_lists_services_with_reported_state_and_status(self):
        self.panel.resize(1156, 600)
        self.panel.set_records([
            dict(ID="web", Names="proxy", State="running", Status="Up 5 hours"),
            dict(ID="job", Names="backup", State="exited", Status="Exited (0) 2 days ago"),
            dict(ID="new", Names="new"),
        ])
        text = self.text()
        for expected in ("Services", "0 of 3", "Running", "Up 5 hours", "Exited", "Exited (0) 2 days ago", "Unknown"):
            self.assertIn(expected, text)
        self.assertNotIn("healthy", text.lower())
        self.assertNotIn("Needs attention", text)
        buttons = self.panel.findChildren(QPushButton)
        self.assertEqual(len(buttons), 9)
        for link, logs, diagnose in zip(buttons[::3], buttons[1::3], buttons[2::3]):
            self.assertFalse(link.icon().isNull())
            self.assertLess(link.geometry().right(), logs.x())
            self.assertLess(logs.geometry().right(), diagnose.x())
            self.assertLess(logs.y(), link.geometry().bottom())
            self.assertGreater(logs.x(), self.panel.width() // 2)
        self.panel.resize(440, 400)
        self.app.processEvents()
        first, view, _ = buttons[:3]
        self.assertLess(first.geometry().right(), view.x())
        self.assertIn("Up 5 hours", self.text())
        self.panel.resize(300, 400)
        self.app.processEvents()
        self.assertEqual(self.panel.findChild(QScrollArea).horizontalScrollBar().maximum(), 0)
        self.assertLess(link.geometry().bottom(), logs.y())

    def test_service_actions_use_exact_ids_and_respect_diagnosis_gate(self):
        opened, logs, diagnoses = [], [], []
        self.panel.open_container.connect(opened.append)
        self.panel.view_logs.connect(logs.append)
        self.panel.diagnose.connect(diagnoses.append)
        ids = ["a" * 63 + suffix for suffix in "12"]
        self.panel.set_diagnosis_enabled(False)
        self.panel.set_records([dict(ID=cid, Names="worker", State="running") for cid in ids])
        self.app.processEvents()
        self.assertEqual(len(self.panel.findChildren(QPushButton)), 6)
        link, view, diagnose = self.panel.findChildren(QPushButton)[3:]
        self.assertFalse(diagnose.isEnabled())
        link.setFocus()
        QTest.keyClick(link, Qt.Key.Key_Return)
        QTest.keyClick(view, Qt.Key.Key_Space)
        self.panel.set_diagnosis_enabled(True)
        view.setFocus()
        QTest.keyClick(view, Qt.Key.Key_Tab)
        self.assertTrue(diagnose.hasFocus())
        QTest.keyClick(diagnose, Qt.Key.Key_Return)
        self.assertEqual([opened, logs, diagnoses], [[ids[1]]] * 3)

    def test_attention_supersedes_services_and_empty_inventory_clears_actions(self):
        normal = dict(ID="ok", Names="web", State="running", Status="Up 1 hour (healthy)")
        self.panel.set_records([normal])
        self.assertIn("Up 1 hour (healthy)", self.text())
        self.panel.set_records([normal, dict(ID="down", Names="db", State="dead")])
        self.assertIn("Needs attention", self.text())
        self.assertIn("1 of 2", self.text())
        self.assertNotIn("healthy", self.text())
        self.assertEqual(len(self.panel.findChildren(QPushButton)), 3)
        self.panel.set_records([normal])
        self.panel.set_records([])
        self.assertIn("No containers", self.text())
        self.assertNotIn("Services", self.text())
        self.assertFalse(self.panel.findChildren(QPushButton))

    def test_failure_emphasis_and_keyboard_navigation(self):
        opened = []
        self.panel.open_container.connect(opened.append)
        self.panel.set_records([{"ID": "a", "State": "failed"}, {"ID": "b", "State": "dead"}])
        self.app.processEvents()
        pills = self.panel.findChildren(QLabel, "pill")
        self.assertEqual([pill.text() for pill in pills], ["Failed", "Dead"])
        self.assertEqual(pills[0].palette().windowText(), pills[1].palette().windowText())
        first, logs, diagnosis, second, _, _ = self.panel.findChildren(QPushButton)
        first.setFocus()
        QTest.keyClick(first, Qt.Key.Key_Return)
        QTest.keyClick(first, Qt.Key.Key_Tab)
        if pills[0].focusPolicy() & Qt.FocusPolicy.TabFocus:
            self.assertIs(self.panel.focusWidget(), pills[0])
            QTest.keyClick(pills[0], Qt.Key.Key_Tab)
        for button in (logs, diagnosis):
            self.assertIs(self.panel.focusWidget(), button)
            QTest.keyClick(button, Qt.Key.Key_Tab)
        self.assertIs(self.panel.focusWidget(), second)
        self.assertEqual(opened, ["a"])

    def test_actions_reflow_without_losing_keyboard_focus(self):
        self.panel.set_records([dict(ID="abc", Names="worker" * 20, State="restarting")])
        link, logs, diagnose = self.panel.findChildren(QPushButton)
        logs.setFocus()
        for width in (340, 850, 300):
            with self.subTest(width=width):
                self.panel.resize(width, 300)
                self.app.processEvents()
                self.assertIs(self.panel.focusWidget(), logs)
                self.assertEqual(self.panel.findChild(QScrollArea).horizontalScrollBar().maximum(), 0)
                self.assertEqual(logs.y(), diagnose.y())
                self.assertLess(logs.geometry().right(), diagnose.x())
                for button in (logs, diagnose):
                    self.assertGreaterEqual(button.width(), button.sizeHint().width())
                    self.assertGreaterEqual(button.height(), button.minimumSizeHint().height())
                    self.assertTrue(button.focusPolicy() & Qt.FocusPolicy.TabFocus)
                    self.assertNotEqual(button.property("primary"), "true")
                if width == 850:
                    self.assertLess(link.geometry().right(), logs.x())
                    self.assertLess(logs.y(), link.geometry().bottom())
                else:
                    self.assertLess(link.geometry().bottom(), logs.y())

    def test_spare_height_stays_below_the_finding(self):
        self.panel.resize(340, 500)
        self.panel.set_records([dict(ID="a", State="dead")])
        self.app.processEvents()
        reason = next(label for label in self.panel.findChildren(QLabel) if "Review" in label.text())
        self.assertLessEqual(reason.height(), reason.heightForWidth(reason.width()) + reason.fontMetrics().height())

    def test_long_names_fit_a_narrow_panel(self):
        name = "example" * 15
        rows = [dict(Names=name, ID="abc", Image=name, Health="unhealthy")]
        self.panel.resize(340, 300)
        self.panel.set_records(rows)
        self.app.processEvents()
        self.assertEqual(self.panel.width(), 340)
        self.assertEqual(self.panel.findChild(QScrollArea).horizontalScrollBar().maximum(), 0)
        link = self.panel.findChild(QPushButton)
        self.assertIn("…", link.text())
        self.assertEqual(link.accessibleName(), f"Open container {name}")

    def test_status_health_and_pause_markers_do_not_expose_status_payloads(self):
        self.panel.set_records([
            {"State": "running", "Status": "Unhealthy"},
            {"State": "running", "Status": "Up 10 minutes (Paused)"},
            {"State": "running", "Status": "Running (health: unhealthy) PRIVATE"},
            {"State": "running", "Status": "Up 1 hour (healthy) PRIVATE"},
        ])
        text = self.text()
        self.assertIn("3 of 4", text)
        self.assertNotIn("PRIVATE", text)
