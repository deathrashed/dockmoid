import unittest
from pathlib import Path

from dockmoid_app import artwork
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import QApplication

ASSETS = Path(__file__).resolve().parents[2] / "contents/assets"


class ArtworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def render(self, icon):
        self.assertIsInstance(icon, QIcon)
        image = icon.pixmap(32, 32).toImage()
        self.assertFalse(image.isNull())
        return image

    def test_unknown_services_use_the_dockmoid_mark(self):
        expected = self.render(QIcon(str(ASSETS.parent / "icons/dockmoid.png")))
        self.assertEqual(self.render(artwork.brand_icon()), expected)
        for record in (
            {},
            {"Names": None, "Project": "plex"},
            {"Image": "docker.io/library/0123456789ab:latest"},
            {"Names": "../lucide/play"},
        ):
            self.assertEqual(self.render(artwork.service_icon(record)), expected)

    def test_specific_names_then_service_then_image_before_loose_matches(self):
        cases = [
            ({"Names": "/PiHole, plex", "Service": "redis"}, "pi-hole"),
            ({"Names": ["other", "/homeassistant"]}, "home-assistant"),
            ({"Service": "adguardhome", "Image": "nginx"}, "adguard-home"),
            (
                {
                    "Names": "demo_plex_1",
                    "Image": "host:5000/ns/portainer-ce:2@sha256:abc",
                },
                "portainer",
            ),
            ({"Image": "ghcr.io/jc21/other:1"}, "nginx-proxy-manager"),
            ({"Image": "docker.io/library/postgres:16"}, "postgresql"),
            ({"Image": "mongo"}, "mongodb"),
            ({"Service": "uptime_kuma"}, "uptime-kuma"),
            ({"Names": "qbittorrent-nox"}, "qbittorrent"),
            ({"Names": "slskdn"}, "slskd"),
            ({"Names": "stack-redis-1"}, "redis"),
            ({"Names": "immich-server", "Image": "redis"}, "immich"),
        ]
        for record, stem in cases:
            with self.subTest(stem=stem):
                expected = QIcon(str(ASSETS / "library" / f"{stem}.svg"))
                self.assertEqual(
                    self.render(artwork.service_icon(record)), self.render(expected)
                )

    def test_lucide_shapes_retain_transparency_and_use_requested_color(self):
        for stem in ("play", "rotate-cw", "square", "heart-pulse"):
            source = self.render(QIcon(str(ASSETS / "lucide" / f"{stem}.svg")))
            for color in (QColor("red"), QColor("cyan")):
                actual = self.render(artwork.glyph(stem, color))
                self.assertEqual(actual.size(), source.size())
                self.assertEqual(actual.createAlphaMask(), source.createAlphaMask())
                self.assertIn(
                    color,
                    [
                        actual.pixelColor(x, y)
                        for x in range(actual.width())
                        for y in range(actual.height())
                    ],
                )

    def test_missing_and_non_stem_glyphs_use_tinted_question_mark(self):
        color = QColor("orange")
        expected = self.render(artwork.glyph("circle-question-mark", color))
        for name in ("not-an-icon", "../library/plex", "/tmp/play", ""):
            self.assertEqual(self.render(artwork.glyph(name, color)), expected)
