import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea

from dockmoid_app.resource_details import ResourceDetails


class ResourceDetailsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["resources-test"])

    def setUp(self):
        self.panel = ResourceDetails()
        self.addCleanup(self.panel.close)
        self.panel.show()

    def text(self):
        self.app.processEvents()
        return "\n".join(label.text() for label in self.panel.findChildren(QLabel) if label.isVisible())

    def test_network_selection_copy_and_navigation(self):
        opened = []
        self.panel.open_container.connect(opened.append)
        self.panel.set_record("network", {"Name": "bridge", "ID": "net1", "Details": "local", "Secret": "PRIVATE"}, [
            {"Names": "proxy", "ID": "abc", "Networks": "web, bridge", "Status": "PRIVATE"},
            {"Names": "other", "ID": "def", "Networks": "bridge2"},
        ])
        text = self.text()
        for value in ("bridge", "net1", "local"):
            self.assertIn(value, text)
        self.assertNotIn("PRIVATE", text)
        buttons = {button.text(): button for button in self.panel.findChildren(QPushButton)}
        self.assertEqual(set(buttons), {"Copy reference", "proxy"})
        buttons["proxy"].click()
        self.assertEqual(opened, ["abc"])
        buttons["Copy reference"].click()
        self.assertEqual(self.app.clipboard().text(), "bridge")
        self.panel.clear()
        self.assertNotIn("net1", self.text())
        self.assertFalse(buttons["Copy reference"].isEnabled())
        self.assertFalse(self.panel.findChildren(QPushButton, "containerLink"))

    def test_only_known_references_survive_selection_changes(self):
        containers = [
            {"ID": "a", "Mounts": ["data", "logs"], "Image": "web:1"},
            {"ID": "b", "Mounts": "/srv/data, database", "Image": "web:10"},
            {"ID": "c", "Mounts": "logs, data", "Image": "sha256:abcd"},
            {"ID": "d", "Mounts": None},
            {"Image": "web:1"},
        ]
        for kind, name, expected in (("Volumes", "data", ["a", "c"]), ("image", "web:1", ["a", "c"]),
                                     ("image", "<none>", ["c"]), ("network", "missing", [])):
            with self.subTest(name=name):
                self.panel.set_record(kind, {"Name": name, "ID": "abcd"}, containers)
                text = self.text()
                self.assertNotIn("unused", text.lower())
                links = self.panel.findChildren(QPushButton, "containerLink")
                self.assertEqual([link.text() for link in links], expected)
                if not expected:
                    self.assertIn("unknown", text.lower())
                if name == "<none>":
                    next(b for b in self.panel.findChildren(QPushButton) if b.text() == "Copy reference").click()
                    self.assertEqual(self.app.clipboard().text(), "abcd")

    def test_compact_copy_and_empty_selection(self):
        self.panel.resize(289, 300)
        self.panel.set_record("image", {"Name": "example/pihole:latest"}, [])
        self.app.processEvents()
        copy = self.panel.findChild(QPushButton)
        self.assertEqual(copy.accessibleName(), "Copy reference")
        self.assertFalse(copy.text())
        self.assertFalse(copy.icon().isNull())
        QTest.keyClick(copy, Qt.Key.Key_Return)
        self.assertEqual(self.app.clipboard().text(), "example/pihole:latest")
        self.panel.resize(400, 300)
        self.assertEqual(copy.text(), "Copy reference")
        self.panel.clear()
        self.app.processEvents()
        self.assertFalse(copy.isVisible())
        self.assertEqual(self.text(), "Select a resource")
        title = self.panel.findChild(QLabel, "sectionTitle")
        self.assertLessEqual(title.parentWidget().height(), title.fontMetrics().height() + 26)

    def test_flat_reference_rows_are_keyboard_accessible(self):
        opened = []
        self.panel.open_container.connect(opened.append)
        self.panel.set_record("volume", {"Name": "data"}, [dict(ID="abc", Mounts="data")])
        self.app.processEvents()
        copy, link = self.panel.findChildren(QPushButton)
        copy.setFocus()
        QTest.keyClick(copy, Qt.Key.Key_Tab)
        self.assertTrue(link.hasFocus())
        QTest.keyClick(link, Qt.Key.Key_Return)
        self.assertEqual(opened, ["abc"])
        self.assertTrue(link.isFlat())
        self.assertGreaterEqual(link.height(), link.minimumSizeHint().height())

    def test_long_names_fit_a_narrow_panel(self):
        name = "example" * 15
        rows = [dict(Names=name, ID="abc", Image=name, Health="unhealthy")]
        self.panel.resize(340, 300)
        self.panel.set_record("image", {"Name": name, "ID": "a" * 64}, rows)
        self.app.processEvents()
        self.assertEqual(self.panel.width(), 340)
        self.assertEqual(self.panel.findChild(QScrollArea).horizontalScrollBar().maximum(), 0)
        link = self.panel.findChild(QPushButton, "containerLink")
        self.assertIn("…", link.text())
        self.assertEqual(link.accessibleName(), f"Open container {name}")
        self.assertIn("…", self.panel.findChild(QLabel, "sectionTitle").text())
