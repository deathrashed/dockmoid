import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QProgressBar, QToolButton, QWidget

from dockmoid_app import theme
from dockmoid_app.overview import Overview


class OverviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["overview-test"])

    def setUp(self):
        self.panel = Overview()
        self.addCleanup(self.panel.close)
        self.panel.resize(540, 500)
        self.panel.show()

    def labels(self):
        self.app.processEvents()
        return [label for label in self.panel.findChildren(QLabel) if label.isVisible() and label.text()]

    def text(self):
        return "\n".join(label.text() for label in self.labels())

    def test_narrow_mappings_fit_and_copy_verbatim(self):
        self.panel.resize(407, 500)
        port = "[2001:db8:abcd:1234::1234]:12345->12345/tcp"
        mount = "/home/example/docker/pihole/config → /etc/pihole"
        self.panel.set_record({"Status": "Up", "Ports": port, "Mounts": mount})
        labels = {label.text(): label for label in self.labels()}
        self.assertEqual(labels["Up"].y(), labels["Status"].y())
        self.assertLessEqual(labels["Up"].x() - labels["Mounts"].geometry().right(), 12)
        labels["Up"].setFocus()
        for title, text in (("Ports", port), ("Mounts", mount)):
            value = labels[text]
            QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
            self.assertIsInstance(self.app.focusWidget(), QToolButton)
            QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
            self.assertTrue(value.hasFocus())
            self.assertIn(title, value.accessibleName())
            self.assertTrue(value.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
            QTest.keyClick(value, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(value, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(self.app.clipboard().text(), text)
            if value.fontMetrics().horizontalAdvance(text) <= value.width():
                self.assertLessEqual(value.height(), value.fontMetrics().height() + 2)
        self.panel.resize(540, 500)
        self.app.processEvents()
        self.assertEqual(labels[mount].x(), labels["Up"].x())

    def test_sections_preserve_keyboard_choice_across_refresh_and_missing_data(self):
        record = dict(Status="Up", Ports="80/tcp", Mounts="/data", CPU=0)
        self.panel.set_record(record)
        self.assertIn("80/tcp", self.text())
        headers = [b for b in self.panel.findChildren(QToolButton) if b.isVisible()]
        self.assertEqual([b.text() for b in headers], ["Summary", "Networking", "Storage", "Usage"])
        network = headers[1]
        network.setFocus()
        QTest.keyClick(network, Qt.Key.Key_Space)
        self.panel.set_record(dict(record, Ports="81/tcp"))
        self.assertNotIn("81/tcp", self.text())
        self.assertTrue(network.hasFocus())
        self.panel.set_record({"Status": "Up"})
        self.assertFalse(network.isVisible())
        self.panel.set_record(record)
        self.assertNotIn("80/tcp", self.text())
        QTest.keyClick(network, Qt.Key.Key_Space)
        self.assertIn("80/tcp", self.text())
        self.assertIn("/data", self.text())

    def test_wide_mappings_keep_full_width_when_usage_appears(self):
        self.panel.resize(960, 400)
        mapping = "/source/" + "example/" * 9 + "config → /etc/config"
        for usage in ({"CPU": 0}, {}, {"CPU": 0}):
            self.panel.set_record({"Mounts": mapping, **usage})
            labels = {label.text(): label for label in self.labels()}
            value = labels[mapping]
            self.assertEqual(value.y(), labels["Mounts"].y())
            self.assertIn(mapping, value.accessibleName())
            self.assertEqual(value.objectName(), "value")
            self.assertEqual(labels["Mounts"].objectName(), "caption")

    def test_summary_and_selection_lifecycle(self):
        self.panel.set_record({
            "Names": "pihole", "Image": "example/pihole:latest", "State": "running",
            "Status": "Up 5 hours (healthy)", "Project": "media", "Service": "dns",
            "Ports": "8080->80/tcp, 8443->443/tcp", "Networks": "media_net",
            "Mounts": ["/home/example/config", "/mnt/data"], "Command": "PRIVATE",
        })
        text = self.text()
        for value in ("Up 5 hours (healthy)", "media / dns", "8080->80/tcp\n8443->443/tcp",
                      "media_net", "/home/example/config\n/mnt/data"):
            self.assertIn(value, text)
        self.assertNotIn("PRIVATE", text)
        self.panel.set_record({"State": "exited"})
        self.assertIn("exited", self.text())
        self.assertNotIn("media", self.text())
        self.panel.clear()
        self.assertEqual(self.text(), "Select a container")

    def test_only_safe_inspect_facts_and_plain_text(self):
        self.panel.set_record({"Status": "<b>Up</b>"}, {
            "State": {"Health": {"Status": "healthy", "Log": [{"Output": "PRIVATE"}]}},
            "Config": {"Env": ["TOKEN=PRIVATE"], "Labels": {"secret": "PRIVATE"}},
            "NetworkSettings": {
                "Networks": {"bridge": {"IPAddress": "172.18.0.2", "EndpointID": "PRIVATE"}},
                "Ports": {"80/tcp": [{"HostIp": "::", "HostPort": "8080"}]},
            },
            "Mounts": [{"Source": "/data", "Destination": "/db", "Mode": "PRIVATE"}],
        })
        text = self.text()
        for value in ("healthy", "bridge", "172.18.0.2", "[::]:8080->80/tcp", "/data", "/db"):
            self.assertIn(value, text)
        self.assertNotIn("PRIVATE", text)
        status = next(label for label in self.labels() if label.text() == "<b>Up</b>")
        self.assertEqual(status.textFormat(), Qt.TextFormat.PlainText)
        self.panel.set_record({"Status": {"Env": "PRIVATE"}, "Networks": [None, {}]}, {
            "State": {"Health": []}, "NetworkSettings": ["PRIVATE"], "Mounts": [None, {}],
        })
        self.assertIn("No overview data", self.text())

    def test_usage_preserves_multicore_percent_and_rejects_invalid_samples(self):
        self.panel.set_record({"CPU": 125.4, "Memory": 1.2, "MemoryUsage": "138 MiB / 16 GiB"})
        for value in ("CPU 125.4%", "RAM 1.2%", "138 MiB / 16 GiB"):
            self.assertIn(value, self.text())
        bars = self.panel.findChildren(QProgressBar)
        self.assertCountEqual([bar.accessibleDescription() for bar in bars], ["CPU 125.4%", "RAM 1.2%"])
        for label in self.labels():
            if label.text() != "Usage":
                self.assertTrue(label.focusPolicy() & Qt.FocusPolicy.TabFocus)
                self.assertTrue(label.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.assertEqual(sorted(bar.value() / bar.maximum() for bar in bars), [0.012, 1])
        self.panel.set_record({"CPU": 0.0, "Memory": None})
        self.assertIn("CPU 0.0%", self.text())
        self.assertNotIn("Memory", self.text())
        self.assertNotIn("RAM", self.text())
        for invalid in (float("inf"), float("nan"), True, -1, "PRIVATE", {}):
            self.panel.set_record({"CPU": invalid, "Memory": invalid}, [])
            self.assertIn("No overview data", self.text())

    def test_sections_stack_and_scroll_in_short_panel(self):
        self.panel.set_record({"Status": "Up", "Mounts": [f"/data/{i}" for i in range(20)], "CPU": 2.4})
        for width in (540, 1060, 205):
            self.panel.resize(width, 125)
            self.app.processEvents()
            self.assertIn("CPU 2.4%", self.text())
            headers = [b for b in self.panel.findChildren(QToolButton) if b.isVisible()]
            self.assertEqual(len(headers), 3)
            for first, second in zip(headers, headers[1:]):
                self.assertLess(first.mapTo(self.panel, first.rect().bottomLeft()).y(),
                                second.mapTo(self.panel, second.rect().topLeft()).y())
            self.assertGreater(self.panel.verticalScrollBar().maximum(), 200)
            self.assertEqual(self.panel.horizontalScrollBar().maximum(), 0)

    def test_long_paths_wrap_without_changing_the_value(self):
        path = "/mnt/" + "x" * 120
        self.panel.resize(205, 110)
        self.panel.set_record({"Mounts": path})
        self.app.processEvents()
        value = next(label for label in self.labels() if label.text() == path)
        self.assertGreater(value.height(), 5 * value.fontMetrics().height())
        self.assertGreater(self.panel.verticalScrollBar().maximum(), 0)

        self.panel.set_record({"Mounts": path * 4, "CPU": 2.4})
        self.panel.resize(540, 700)
        self.app.processEvents()
        self.app.processEvents()
        self.panel.resize(1060, 150)
        self.app.processEvents()
        self.app.processEvents()
        self.assertGreaterEqual(value.height(), value.heightForWidth(value.width()))

    def test_record_health_without_inspect_and_lucide_icons(self):
        self.panel.set_record({"Status": "Up", "Health": "healthy", "CPU": 0.5})
        self.assertIn("healthy", self.text())
        icons = [label for label in self.panel.findChildren(QLabel)
                 if label.isVisible() and not label.pixmap().isNull()]
        self.assertEqual(len(icons), 3)

    def test_spare_height_stays_below_sections(self):
        self.panel.resize(540, 760)
        self.panel.set_record({"Status": "Up", "CPU": 1.0})
        positions = {label.text(): label.mapTo(self.panel, label.rect().topLeft()) for label in self.labels()}
        self.assertLess(positions["CPU 1.0%"].y() - positions["Status"].y(), 6 * self.panel.fontMetrics().height())

    def test_initial_theme_survives_parenting_before_show(self):
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        theme.apply(self.app, "dark")
        host = QWidget()
        self.addCleanup(host.close)
        panel = Overview()
        panel.setParent(host)
        panel.set_record(dict(CPU=20, Memory=15))
        host.show()
        self.app.processEvents()
        cpu, ram = panel.findChildren(QProgressBar)
        self.assertNotEqual(cpu.palette().highlight(), ram.palette().highlight())

    def test_rendered_icons_and_usage_follow_theme_after_construction(self):
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        self.panel.hide()
        self.panel.set_record({"Status": "Up", "Networks": "bridge", "Mounts": "/data",
                               "CPU": 2.4, "Memory": 1.2})
        for mode, width in (("dark", 460), ("light", 960), ("dark", 960)):
            theme.apply(self.app, mode)
            self.panel.resize(width, 600)
            self.panel.show()
            self.app.processEvents()
            image = self.panel.grab().toImage().scaled(self.panel.size())
            checked = []
            background = self.app.palette().alternateBase().color()
            muted = self.app.palette().placeholderText().color()
            for label in self.panel.findChildren(QLabel):
                if not label.isVisible():
                    continue
                is_icon = not label.pixmap().isNull()
                if not is_icon and not label.text().startswith(("CPU ", "RAM ")):
                    continue
                with self.subTest(mode=mode, width=width, label=label.text() or "glyph"):
                    checked.append(label.text() or "glyph")
                    origin = label.mapTo(self.panel, label.rect().topLeft())
                    pixels = (image.pixelColor(origin.x() + x, origin.y() + y)
                              for x in range(label.width()) for y in range(label.height()))
                    color = max(pixels, key=lambda pixel: abs(pixel.lightness() - background.lightness()))
                    self.assertGreaterEqual(_contrast(color, background), 3 if is_icon else 4.5)
                    if is_icon and color.saturation() < 60:
                        self.assertLess(abs(color.lightness() - muted.lightness()), 45)
                    elif label.text().startswith("RAM"):
                        self.assertGreater(color.red(), color.green())
                    else:
                        self.assertGreater(color.green(), color.red())

            self.assertCountEqual(checked, ["glyph"] * 4 + ["CPU 2.4%", "RAM 1.2%"])


def _contrast(first, second):
    def luminance(color):
        channels = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
                    for v in color.getRgbF()[:3]]
        return sum(v * weight for v, weight in zip(channels, (0.2126, 0.7152, 0.0722)))

    low, high = sorted((luminance(first), luminance(second)))
    return (high + 0.05) / (low + 0.05)
