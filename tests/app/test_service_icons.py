import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dockmoid_app import icon_sources, service_icons
from dockmoid_app.artwork import service_icon
from dockmoid_app.engine import Engine
from dockmoid_app.service_icons import ServiceIcons
from PySide6.QtCore import QEvent, QSettings
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication


class ServiceIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dispose(self, widget):
        destroyed = []
        widget.destroyed.connect(lambda: destroyed.append(True))
        widget.close()
        widget.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertTrue(destroyed)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, XDG_DATA_HOME=temp.name, HOME=temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.custom = self.root / "dockmoid/icons/custom"
        self.settings = QSettings(
            str(self.root / "desktop.ini"), QSettings.Format.IniFormat
        )
        self.icons = ServiceIcons(self.settings, Engine(context="lab"))
        self.record = {
            "Names": "/demo-db-1",
            "Project": "demo",
            "Service": "db",
            "Image": "redis:7",
        }

    def image(self, path, color="red", width=32):
        image = QImage(width, 32, QImage.Format.Format_ARGB32)
        image.fill(QColor(color))
        self.assertTrue(image.save(str(path)))
        return path

    def rendered(self, icon):
        return icon.pixmap(32, 32).toImage()

    def test_choice_survives_recreation_and_reset_keeps_files(self):
        source = self.image(self.root / "my icon.PNG")
        baseline = self.rendered(service_icon(self.record))
        self.assertEqual(self.rendered(self.icons.resolve(self.record)), baseline)
        self.icons.choose(self.record, source)
        saved = json.loads(self.settings.value("custom_icon_files"))
        entry = saved["docker --context lab|service:demo/db"]
        self.assertIs(entry["original"], True)
        self.assertRegex(entry["file"], r"^icon-[\w-]+\.png$")
        copied = self.custom / entry["file"]
        self.assertEqual(copied.read_bytes(), source.read_bytes())
        source.unlink()
        replica = dict(self.record, Names="demo-db-2")
        self.assertTrue(self.icons.has_custom(replica))
        self.assertFalse(ServiceIcons(self.settings, Engine()).has_custom(replica))
        decorated = self.icons.decorate(replica)
        self.assertEqual(
            self.rendered(service_icon(decorated)).pixelColor(16, 16), QColor("red")
        )
        self.assertEqual(self.rendered(service_icon(replica)), baseline)
        self.icons.reset(replica)
        self.assertTrue(copied.exists())
        self.assertFalse(self.icons.has_custom(replica))
        self.assertEqual(
            self.rendered(service_icon(self.icons.decorate(decorated))), baseline
        )

    def test_imported_podman_precedence_and_reset_are_endpoint_specific(self):
        icons = ServiceIcons(self.settings, Engine("podman", connection="ssh://host"))
        self.custom.mkdir(parents=True)
        prefix = "podman --connection ssh://host|"
        entries = {"docker|image:redis:7": {"file": "blue.png", "license": "keep"}}
        for key, color in [
            ("service:demo/db", "red"),
            ("name:demo-db-1", "green"),
            ("image:redis:7", "blue"),
        ]:
            path = self.image(self.custom / f"{color}.png", color)
            entries[prefix + key] = {"file": path.name, "original": True}
        self.settings.setValue("custom_icon_files", json.dumps(entries))
        for color in ("red", "green", "blue"):
            self.assertEqual(
                self.rendered(icons.resolve(self.record)).pixelColor(16, 16),
                QColor(color),
            )
            (self.custom / f"{color}.png").unlink()
        icons.reset(self.record)
        self.assertEqual(
            json.loads(self.settings.value("custom_icon_files")),
            {"docker|image:redis:7": entries["docker|image:redis:7"]},
        )

    def test_rules_use_first_match_in_bundled_library_or_hide(self):
        self.settings.setValue(
            "custom_icons", "# comment\n =redis\n REDIS:7 = PlEx\ndb\n"
        )
        expected = self.rendered(service_icon({"Names": "plex"}))
        self.assertEqual(self.rendered(self.icons.resolve(self.record)), expected)
        self.settings.setValue("custom_icons", "DB\nredis=plex")
        self.assertTrue(self.icons.resolve(self.record).isNull())
        self.assertTrue(service_icon(self.icons.decorate(self.record)).isNull())
        self.assertFalse(self.icons.has_custom(self.record))
        self.icons.choose(self.record, self.image(self.root / "custom.png"))
        self.assertEqual(
            self.rendered(self.icons.resolve(self.record)).pixelColor(16, 16),
            QColor("red"),
        )
        self.icons.reset(self.record)
        self.assertTrue(self.icons.resolve(self.record).isNull())

    def test_configured_library_automatic_match_rule_and_format_preference(self):
        self.settings.setValue("icon_directory", "~/library")
        library = self.root / "library"
        library.mkdir()
        self.image(library / "ReDis.png", "green")
        self.image(library / "other.png", "blue")
        webp = self.image(library / "other.webp", "red")
        self.assertEqual(
            self.rendered(self.icons.resolve(self.record)).pixelColor(16, 16),
            QColor("green"),
        )
        self.settings.setValue("custom_icons", "demo-db=other")
        self.assertEqual(
            self.rendered(self.icons.resolve(self.record)).pixelColor(16, 16),
            QImage(str(webp)).pixelColor(16, 16),
        )
        (library / "other.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" fill="cyan"/></svg>'
        )
        self.assertEqual(
            self.rendered(self.icons.resolve(self.record)).pixelColor(16, 16),
            QColor("cyan"),
        )

    def test_unsafe_files_are_rejected_before_storage(self):
        source = self.image(self.root / "good.png")
        link = self.root / "link.png"
        link.symlink_to(source)
        for path in [
            link,
            self.image(self.root / "wide.png", width=4097),
            self.root / "missing.png",
        ]:
            with self.assertRaises((OSError, ValueError)):
                self.icons.choose(self.record, path)
        for filename, data in [
            ("broken.png", b"not an image"),
            ("wrong.webp", source.read_bytes()),
            ("file.jpg", source.read_bytes()),
            ("huge.png", source.read_bytes() + bytes(5 * 1024 * 1024)),
            (
                "bad.svg",
                b'<svg width="32" height="32"><image href="file:///invalid"/></svg>',
            ),
            ("huge.svg", b'<svg width="100000" height="100000"/>'),
            (
                "entity.svg",
                b'<!DOCTYPE svg [<!ENTITY a "abcd">]><svg width="32" height="32"/>',
            ),
        ]:
            path = self.root / filename
            path.write_bytes(data)
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                self.icons.choose(self.record, path)
        self.assertFalse(self.custom.exists())
        self.assertFalse(self.settings.contains("custom_icon_files"))

    def test_unsafe_imports_and_malformed_json_do_not_replace_automatic_artwork(self):
        self.custom.mkdir(parents=True)
        outside = self.image(self.custom.parent / "outside.png")
        (self.custom / "link.png").symlink_to(outside)
        automatic = self.rendered(service_icon(self.record))
        for file in [
            "../outside.png",
            str(outside),
            "link.png",
            "absent.png",
            None,
            [],
            {},
        ]:
            raw = json.dumps({"docker --context lab|name:demo-db-1": {"file": file}})
            self.settings.setValue("custom_icon_files", raw)
            self.assertFalse(self.icons.has_custom(self.record))
            self.assertEqual(self.rendered(self.icons.resolve(self.record)), automatic)
        for raw in ["broken", "[]", "null", '{"other":NaN}']:
            self.settings.setValue("custom_icon_files", raw)
            self.icons.reset(self.record)
            self.assertFalse(self.icons.has_custom(self.record))
            with self.assertRaises(ValueError):
                self.icons.choose(self.record, outside)
            self.assertEqual(self.settings.value("custom_icon_files"), raw)

    def test_managed_directory_cannot_be_redirected(self):
        target = self.root / "outside"
        target.mkdir()
        (self.root / "dockmoid").symlink_to(target)
        with self.assertRaises(OSError):
            self.icons.choose(self.record, self.image(self.root / "icon.png"))
        self.assertEqual(list(target.iterdir()), [])

    def test_name_choice_stores_original_flag_and_tints_silhouette(self):
        source = self.root / "shape.svg"
        source.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><rect width="20" height="20" fill="blue"/></svg>'
        )
        record = {"Names": ["/worker", "alias"]}
        self.icons.choose(record, source, original=False)
        entry = json.loads(self.settings.value("custom_icon_files"))[
            "docker --context lab|name:worker"
        ]
        self.assertIs(entry["original"], False)
        image = self.rendered(self.icons.resolve(record))
        self.assertEqual(
            image.pixelColor(16, 16), self.app.palette().windowText().color()
        )
        self.assertEqual(image.pixelColor(31, 31).alpha(), 0)

    def test_failed_settings_write_leaves_no_active_choice(self):
        invalid = self.image(self.root / "not-a-folder.png")
        settings = QSettings(str(invalid / "prefs.ini"), QSettings.Format.IniFormat)
        icons = ServiceIcons(settings, Engine())
        with self.assertRaises(OSError):
            icons.choose(self.record, invalid)
        self.assertFalse(icons.has_custom(self.record))
        self.assertEqual(list(self.custom.glob("*")), [])

    def test_choice_requires_local_path_and_a_stable_target(self):
        source = self.image(self.root / "source.png")
        for path in [
            None,
            "https://example.invalid/test.png",
            "file://remote/test.png",
        ]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.icons.choose(self.record, path)
        with self.assertRaises(ValueError):
            self.icons.choose({"Image": "redis"}, source)
        self.assertFalse(self.custom.exists())

    def test_external_library_matches_exact_stems_before_normalizing(self):
        library = self.root / "dockmoid/dashboard-icons/svg"
        library.mkdir(parents=True)
        self.image(library / "my_app.png", "green")
        self.image(library / "my-app.png", "red")
        self.image(library / "apache-couchdb-light.png", "blue")
        for name, color in [("my_app", "green"), ("couchdb", "blue")]:
            with self.subTest(name=name):
                self.assertEqual(
                    self.rendered(self.icons.resolve({"Names": name})).pixelColor(
                        16, 16
                    ),
                    QColor(color),
                )

    def test_every_picker_choice_restores_after_reopening_settings(self):
        from dockmoid_app import artwork
        from dockmoid_app.menu_ui import IconPicker
        from PySide6.QtWidgets import QLabel, QListWidget

        picker = IconPicker(None, artwork.brand_icon())
        self.addCleanup(self.dispose, picker)
        library = picker.findChild(QListWidget)
        preview = picker.findChild(QLabel, "iconPreview")
        self.assertGreater(library.count(), 0)
        self.assertEqual(library.count(), len(artwork._SERVICES))
        for row in range(library.count()):
            item = library.item(row)
            with self.subTest(icon=item.text()):
                library.setCurrentRow(row)
                self.assertEqual(
                    picker.selected_path, str(artwork._SERVICES[item.text()])
                )
                self.icons.choose(self.record, picker.selected_path, picker.original)
                reopened = QSettings(
                    self.settings.fileName(), QSettings.Format.IniFormat
                )
                restored = ServiceIcons(reopened, Engine(context="lab"))
                self.assertTrue(restored.has_custom(self.record))
                pixmap = restored.resolve(self.record).pixmap(64, 64)
                self.assertFalse(pixmap.isNull())
                self.assertEqual(pixmap.toImage(), preview.pixmap().toImage())

    def test_local_file_with_bundled_name_cannot_bypass_svg_validation(self):
        path = self.root / "calibre.svg"
        path.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><filter id="x"/></svg>'
        )
        with self.assertRaises(ValueError):
            self.icons.choose(self.record, path)
        self.assertFalse(self.custom.exists())

    def test_mapping_scope_includes_missing_and_shadowed_entries(self):
        prefix = "docker --context lab|"
        for key in ("service:demo/db", "name:demo-db-1", "image:redis:7"):
            with self.subTest(key=key):
                entries = {prefix + key: {"file": "missing.png"}}
                self.settings.setValue("custom_icon_files", json.dumps(entries))
                self.assertTrue(self.icons.has_mapping(self.record))
                self.assertFalse(self.icons.has_custom(self.record))
                self.assertEqual(
                    self.icons.shared_image_mapping(self.record),
                    key.startswith("image:"),
                )
                self.assertFalse(
                    ServiceIcons(self.settings, Engine()).has_mapping(self.record)
                )
        self.icons.choose(self.record, self.image(self.root / "original.png"))
        self.assertTrue(self.icons.shared_image_mapping(self.record))
        self.icons.reset(self.record)
        self.assertFalse(self.icons.has_mapping(self.record))
        self.assertFalse(self.icons.shared_image_mapping(self.record))
        for raw in ["broken", "[]", '{"docker|image:redis:7":null}', "{}"]:
            self.settings.setValue("custom_icon_files", raw)
            self.assertFalse(self.icons.has_mapping(self.record))
            self.assertFalse(self.icons.shared_image_mapping(self.record))

    def test_preview_is_untinted_and_does_not_assign(self):
        data = (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="1em" height="1em" '
            b'viewBox="0 0 24 24" style="flex:none;line-height:1"><title>Icon</title>'
            b'<path fill="#3969ca" d="M0 0h24v24H0z"/></svg>'
        )
        icon = service_icons.preview_download(data, "https://example.org/icon.svg?v=1")
        self.assertEqual(self.rendered(icon).pixelColor(12, 12), QColor("#3969ca"))
        self.assertFalse(self.custom.exists())
        self.assertFalse(self.settings.contains("custom_icon_files"))

    def test_download_rejects_resources_and_invalid_images(self):
        url = "https://example.org/icon.svg"
        svg = b'<svg viewBox="0 0 32 32">%s</svg>'
        for content in (
            b'<image href="file:///bad"/>',
            b'<use href="other.svg#id"/>',
            b'<path fill="url(https://example.org/f)"/>',
            b'<style>@import "other.css";</style>',
            b'<path style="stroke:u&#114;l(data:image/png,bad)"/>',
            b'<g xml:base="https://example.org/"><use href="#x"/></g>',
            b'<style><?xml-stylesheet href="other.css"?></style>',
            b"<script/>",
            b"<foreignObject/>",
        ):
            with self.subTest(content=content), self.assertRaises(ValueError):
                service_icons.preview_download(svg % content, url)
        png = self.image(self.root / "source.png").read_bytes()
        for data, location in (
            (b"<!DOCTYPE svg>" + svg % b"", url),
            (b'<svg width="4097" height="32"/>', url),
            (b"<html/>", url),
            (png, url),
            (png + bytes(5 * 1024 * 1024), url.replace("svg", "png")),
            (
                self.image(self.root / "wide.png", width=4097).read_bytes(),
                url.replace("svg", "png"),
            ),
            (svg % b"", "file:///icon.svg"),
            (svg % b"", "https://user:secret@example.org/icon.svg"),
            (None, url),
        ):
            with self.subTest(location=location), self.assertRaises(ValueError):
                service_icons.preview_download(data, location)

    def test_download_reopens_with_widget_provenance_and_keeps_fallback(self):
        url = "https://raw.githubusercontent.com/selfhst/icons/main/svg/docker.svg"
        data = (
            b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" '
            b'viewBox="0 0 32 32"><defs><linearGradient id="a">'
            b'<stop stop-color="red"/><stop offset="1" stop-color="blue"/>'
            b'</linearGradient></defs><rect width="32" height="32" fill="url(#a)"/></svg>'
        )
        prefix = "docker --context lab|"
        fallback = {prefix + "image:redis:7": {"file": "old.png"}}
        self.settings.setValue("custom_icon_files", json.dumps(fallback))
        preview = service_icons.preview_download(data, url)
        self.icons.choose_download(
            self.record, data, url=url, source="selfh.st", label="Docker", license="MIT"
        )
        reopened = QSettings(self.settings.fileName(), QSettings.Format.IniFormat)
        entries = json.loads(reopened.value("custom_icon_files"))
        entry = entries.pop(prefix + "service:demo/db")
        self.assertEqual(entries, fallback)
        origin = {"provider": "selfh.st", "source": url, "license": "MIT"}
        path = self.custom / entry["file"]
        self.assertRegex(path.name, r"^icon-[a-f0-9]+[.]png$")
        self.assertEqual(
            entry, dict(origin, label="Docker", original=True, file=path.name)
        )
        self.assertEqual(
            json.loads(path.with_suffix(".png.source.json").read_text()), origin
        )
        restored = ServiceIcons(reopened, Engine(context="lab"))
        self.assertEqual(
            self.rendered(restored.resolve(self.record)), self.rendered(preview)
        )

    def test_failed_download_replacement_preserves_assignment_and_files(self):
        path = self.image(self.root / "local.png")
        self.icons.choose(self.record, path)
        before = self.settings.value("custom_icon_files")
        files = set(self.custom.iterdir())
        origin = dict(url="https://example.org/icon.png", source="Icons", label="Logo")
        with patch.object(self.settings, "sync", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                self.icons.choose_download(self.record, path.read_bytes(), **origin)
        self.assertEqual(set(self.custom.iterdir()), files)
        self.assertEqual(self.settings.value("custom_icon_files"), before)
        for data, metadata in (
            (b"bad", origin),
            (path.read_bytes(), dict(origin, source=None)),
            (path.read_bytes(), dict(origin, label=["Logo"])),
            (path.read_bytes(), dict(origin, license={})),
            (
                b'<svg viewBox="0 0 24 24"><use href="file:///x"/></svg>',
                dict(origin, url="https://example.org/icon.svg"),
            ),
        ):
            with self.assertRaises(ValueError):
                self.icons.choose_download(self.record, data, **metadata)
            self.assertEqual(set(self.custom.iterdir()), files)
            self.assertEqual(self.settings.value("custom_icon_files"), before)

    def test_raster_downloads_tint_only_on_resolution_by_name(self):
        record = {"Names": ["/worker"]}
        for fmt in ("png", "webp"):
            with self.subTest(fmt=fmt):
                path = self.image(self.root / f"test.{fmt}")
                data = path.read_bytes()
                url = f"https://example.org/test.{fmt}"
                preview = service_icons.preview_download(data, url)
                self.icons.choose_download(
                    record, data, url=url, source="Icons", label="Test", original=False
                )
                entry = json.loads(self.settings.value("custom_icon_files"))[
                    "docker --context lab|name:worker"
                ]
                self.assertIs(entry["original"], False)
                self.assertEqual(entry["license"], "")
                color = QImage(str(path)).pixelColor(16, 16)
                self.assertEqual(self.rendered(preview).pixelColor(16, 16), color)
                self.assertEqual(
                    QImage(str(self.custom / entry["file"])).pixelColor(16, 16), color
                )
                self.assertEqual(
                    self.rendered(self.icons.resolve(record)).pixelColor(16, 16),
                    self.app.palette().windowText().color(),
                )

    def test_prepared_download_stores_only_validated_png_without_second_decode(self):
        icon = icon_sources.Icon(
            "SVGL", "Orbit", "https://example.org/orbit.svg", "MIT"
        )
        svg = (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512">'
            b'<rect width="512" height="512" fill="red"/></svg>'
        )
        with self.assertRaises(ValueError):
            service_icons.PreparedIcon(icon, svg.replace(b"<rect", b"<script/><rect"))
        self.assertFalse(self.custom.exists())
        prepared = service_icons.PreparedIcon(icon, svg)
        self.assertIsInstance(prepared.preview, QImage)
        self.assertEqual(prepared.preview.width(), 64)
        with patch("PySide6.QtGui.QImageReader.read", side_effect=AssertionError):
            self.icons.choose_prepared(self.record, prepared, original=False)
        entry = json.loads(self.settings.value("custom_icon_files"))[
            "docker --context lab|service:demo/db"
        ]
        path = self.custom / entry["file"]
        self.assertEqual(path.suffix, ".png")
        self.assertEqual(QImage(str(path)).width(), 512)
        self.assertEqual(QImage(str(path)).pixelColor(0, 0), QColor("red"))
        self.assertEqual(entry["source"], icon.url)
        self.assertEqual(entry["provider"], "SVGL")
        self.assertEqual(entry["label"], "Orbit")
        self.assertEqual(entry["license"], "MIT")
        self.assertFalse(entry["original"])
        with self.assertRaises(ValueError):
            self.icons.choose_prepared(self.record, svg)

    def test_browsed_preview_saves_the_checked_pixels_if_file_changes(self):
        import threading

        from dockmoid_app.menu_ui import IconPicker
        from PySide6.QtCore import QThreadPool
        from PySide6.QtGui import QIcon, QImageReader
        from PySide6.QtWidgets import QFileDialog, QPushButton

        picker = IconPicker(None, QIcon())
        self.addCleanup(self.dispose, picker)
        path = self.image(self.root / "image.webp")
        workers = []
        read = QImageReader.read

        def track(reader):
            workers.append(threading.current_thread())
            return read(reader)

        with (
            patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")),
            patch.object(QImageReader, "read", track),
        ):
            picker.findChild(QPushButton, "browseIcon").click()
            self.assertTrue(QThreadPool.globalInstance().waitForDone(2000))
            self.app.processEvents()
            self.assertEqual(picker.selected_path, str(path))
            self.assertIsNone(picker.selected_remote)
            self.assertEqual(picker.remote_data, b"")
            self.assertNotIn(threading.main_thread(), workers)
            self.image(path, "blue")
            self.icons.choose_prepared(self.record, picker.prepared_icon)
            self.assertEqual(len(workers), 1)
        saved = next(self.custom.glob("*.png"))
        self.assertGreater(QImage(str(saved)).pixelColor(1, 1).red(), 240)
        self.assertEqual(list(self.custom.glob("*.json")), [])
