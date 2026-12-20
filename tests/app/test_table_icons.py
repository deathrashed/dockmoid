import unittest
from unittest.mock import patch

from dockmoid_app import artwork
from dockmoid_app.models import ContainerModel
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication


class TableIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_only_container_names_show_bundled_icons(self):
        model = ContainerModel()
        model.set_containers([{"Names": "cache", "Image": "redis:7"}])
        self.assertIsNone(model.index(0, 0).data(Qt.DecorationRole))
        for column in range(1, model.columnCount()):
            self.assertIsNone(model.index(1, column).data(Qt.DecorationRole))
        icon = model.index(1, 0).data(Qt.DecorationRole)
        self.assertIsInstance(icon, QIcon)
        self.assertFalse(icon.isNull())
        self.assertEqual(icon.cacheKey(), artwork.bundled_service_icon("redis").cacheKey())

    def test_repaints_reuse_icons_until_the_next_container_update(self):
        model = ContainerModel(grouped=False)
        record = {"ID": "abc", "Names": "redis"}

        def check_update(expected):
            with patch.object(artwork, "service_icon", wraps=artwork.service_icon) as resolve:
                model.set_containers([record])
                for _ in range(3):
                    actual = model.index(0, 0).data(Qt.DecorationRole)
                    self.assertEqual(actual.cacheKey(), expected.cacheKey())
                resolve.assert_called_once_with(record)

        record["_service_icon"] = artwork.brand_icon()
        check_update(record["_service_icon"])
        record["_service_icon"] = QIcon()
        check_update(record["_service_icon"])
        del record["_service_icon"]
        check_update(artwork.bundled_service_icon("redis"))
