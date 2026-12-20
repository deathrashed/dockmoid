import unittest

from PySide6.QtCore import Qt

from dockmoid_app.models import RecordModel


Role = Qt.ItemDataRole
Horizontal = Qt.Orientation.Horizontal


class ResourceModelTests(unittest.TestCase):
    def setUp(self):
        self.model = RecordModel()

    def headers(self):
        return tuple(self.model.headerData(i, Horizontal) for i in range(self.model.columnCount()))

    def test_volume_omits_repeated_id_and_retains_raw_record_after_filtering(self):
        volume = {"Name": "cache", "ID": "cache", "Details": "local"}
        self.model.set_resource_kind("volume")
        self.model.set_records([volume])
        self.assertEqual(self.headers(), ("Volume", "Driver"))
        self.assertEqual(self.model.index(0, 0).data(), "cache")
        self.assertEqual(self.model.index(0, 1).data(), "local")
        self.model.set_records([])
        self.assertEqual(self.headers(), ("Volume", "Driver"))
        self.model.set_records([volume])
        self.assertIs(self.model.records[0], volume)
        self.assertEqual(volume, {"Name": "cache", "ID": "cache", "Details": "local"})

    def test_switching_kind_updates_labels_and_alignment_on_existing_rows(self):
        self.model.set_resource_kind("volume")
        self.model.set_records([{"Name": "cache", "ID": "123", "Details": "local"}])
        self.assertEqual(self.model.index(0, 0).data(Role.AccessibleTextRole), "Volume: cache")
        self.assertEqual(self.model.index(0, 1).data(Role.AccessibleTextRole), "cache, Driver: local")
        self.model.set_resource_kind("network")
        self.assertEqual(self.headers(), ("Network", "Network ID", "Driver"))
        self.assertEqual(self.model.index(0, 1).data(), "123")
        self.assertEqual(self.model.index(0, 2).data(), "local")
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        self.assertEqual(self.model.index(0, 1).data(Role.TextAlignmentRole), left)
        self.assertEqual(self.model.index(0, 2).data(Role.TextAlignmentRole), left)

    def test_image_size_and_full_identifier_are_readable_without_changing_target(self):
        identifier = "sha256:" + "a" * 64
        image = {"Name": "api", "ID": identifier, "Details": 0, "Target": "api:stable"}
        self.model.set_resource_kind("image")
        self.model.set_records([image])
        self.assertEqual(self.headers(), ("Image", "Image ID", "Size"))
        self.assertEqual(self.model.index(0, 1).data(Role.ToolTipRole), identifier)
        self.assertEqual(self.model.index(0, 1).data(Role.AccessibleTextRole), f"api, Image ID: {identifier}")
        size = self.model.index(0, 2)
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        self.assertEqual(size.data(Role.TextAlignmentRole), right)
        self.assertEqual(self.model.headerData(2, Horizontal, Role.TextAlignmentRole), right)
        self.assertEqual(size.data(Role.ToolTipRole), "0")
        self.assertEqual(size.data(Role.AccessibleTextRole), "api, Size: 0")
        self.assertEqual(self.model.records[0]["Target"], "api:stable")

    def test_generic_and_custom_columns_keep_their_original_names(self):
        self.assertEqual(self.headers(), ("Name", "ID", "Details"))
        self.model.set_resource_kind("volume")
        self.model.set_records([{"Name": "api"}], ("Name", "Stars"))
        self.assertEqual(self.headers(), ("Name", "Stars"))
        self.model.set_records([])
        self.assertEqual(self.headers(), ("Name", "ID", "Details"))
