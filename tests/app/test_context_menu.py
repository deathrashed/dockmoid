import gc
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent, QPixmap
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QComboBox, QDialog, QDialogButtonBox, QLineEdit,
    QListWidget, QMenu, QMessageBox, QPushButton,
)

from dockmoid_app import menu_ui
from dockmoid_app.icon_sources import Icon
from dockmoid_app.service_icons import PreparedIcon
from dockmoid_app.window import MainWindow, SettingsDialog


def picker_control(dialog, kind, *name):
    widget = dialog.findChild(kind, *name)
    if widget is None:
        dialog.reject()
        raise AssertionError(f"Missing {kind.__name__} {name}")
    return widget


def action(menu, title):
    return next(a for a in menu.actions() if a.text() == title and a.isVisible())


class ContextMenuTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        gc.collect()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, HOME=temp.name, XDG_CONFIG_HOME=temp.name,
                         XDG_DATA_HOME=temp.name, QT_QPA_PLATFORM="offscreen")
        env.start()
        self.addCleanup(env.stop)
        self.app = QApplication.instance() or QApplication([])
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        settings = patch("dockmoid_app.window.QSettings", side_effect=lambda *_: QSettings(
            str(self.root / "desktop.ini"), QSettings.Format.IniFormat))
        settings.start()
        self.addCleanup(settings.stop)
        self.w = self.window()
        self.first, self.second = [r["ID"] for r in self.w.containers[:2]]

    def window(self):
        w = MainWindow(simulate=4)
        w.runner.run = Mock(return_value=Mock(state="running"))
        self.addCleanup(self.dispose_window, w)
        w.show()
        w.poll_timer.stop()
        self.app.processEvents()
        return w

    def dispose_window(self, w):
        w.poll_timer.stop()
        w.tray_timer.stop()
        for menu in w.findChildren(QMenu):
            menu.close()
        w.quick_popup.hide()
        w.tray.hide()
        w.hide()
        w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def row(self, index=1):
        return next(b for b in self.w.inventory.findChildren(QAbstractButton)
                    if b.isVisible() and b.accessibleName() == f"service-{index:03d}")

    def context(self, widget, point=None):
        pos = point or widget.rect().center()
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, widget.mapToGlobal(pos))
        self.app.sendEvent(widget, event)
        self.app.processEvents()

    def test_native_context_and_keyboard_across_views(self):
        w = self.w
        menu = w.more_button.menu()
        for mode in w.modes:
            with self.subTest(mode=mode.text()):
                mode.trigger()
                w.select_id(self.first)
                self.app.processEvents()
                table = w.container_table
                if table.isVisible():
                    self.context(table.viewport(), QPoint(5, table.viewport().height() - 5))
                    self.assertFalse(menu.isVisible())
                    self.context(table.viewport(), table.visualRect(w.container_model.index(1, 1)).center())
                    target = table
                else:
                    target = self.row()
                    self.context(target)
                self.assertTrue(menu.isVisible())
                self.assertEqual(w.selected_record()["ID"], self.second)
                menu.hide()
                for key, modifier in ((Qt.Key.Key_Menu, Qt.KeyboardModifier.NoModifier),
                                      (Qt.Key.Key_F10, Qt.KeyboardModifier.ShiftModifier)):
                    target.setFocus()
                    QTest.keyClick(target, key, modifier)
                    self.assertTrue(menu.isVisible())
                    self.assertEqual(w.selected_record()["ID"], self.second)
                    menu.hide()

    def live_stub(self):
        self.w.simulate = None
        self.w._apply_controls()
        self.w.poll_timer.stop()

    def test_native_stop_after_refresh_and_sort_uses_clicked_id(self):
        self.live_stub()
        w = self.w
        w.select_id(self.first)
        self.context(self.row())
        w._apply_container_rows([dict(r, CPU=i) for i, r in enumerate(w.containers)])
        w.sorts[4].trigger()
        menu = w.more_menu
        stop = action(menu, "Stop")
        self.assertFalse(stop.icon().isNull())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as ask:
            QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(stop).center())
            self.assertIn(self.second, ask.call_args.args[2])
            self.assertEqual(ask.call_args.args[-1], QMessageBox.StandardButton.No)
        self.assertEqual(w.runner.run.call_args.args[0][-2:], ["stop", self.second])

    def test_old_menu_cannot_pause_new_selection_or_connection(self):
        self.live_stub()
        w = self.w
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as ask:
            self.context(self.row())
            pause = action(w.more_menu, "Pause")
            w.select_id(self.first)
            pause.trigger()
            self.context(self.row())
            w.connection_generation += 1
            action(w.more_menu, "Pause").trigger()
            ask.assert_not_called()

    def test_simulation_copy_and_hidden_inspector(self):
        w = self.w
        w.positions[2].trigger()
        self.context(self.row())
        menu = w.more_menu
        for title in ("Stop", "Restart", "Pause", "Update", "Apply Compose", "Diagnose container", "Refresh inspector"):
            self.assertFalse(action(menu, title).isEnabled())
        copy = action(menu, "Copy").menu()
        for title, expected in (("Name", "service-001"), ("ID", self.second), ("Image", "example/pihole:latest"),
                                ("Project", "stack-0"), ("Service", "pihole"), ("Ports", "8080/tcp")):
            action(copy, title).trigger()
            self.assertEqual(self.app.clipboard().text(), expected)
        menu.setActiveAction(action(menu, "Logs"))
        QTest.keyClick(menu, Qt.Key.Key_Return)
        self.assertTrue(w.inspector.isVisible())
        self.assertEqual(w.inspect_tabs.tabText(w.inspect_tabs.currentIndex()), "Logs")
        self.assertIs(w.inspect_tabs.currentWidget(), w.log_view)
        self.assertIs(w.log_view.editor, w.logs_text)
        self.assertTrue(w.logs_text.isVisible())
        w.runner.run.assert_not_called()

    def test_read_only_allows_refresh_but_blocks_mutations(self):
        self.w.settings.setValue("read_only", True)
        self.live_stub()
        w = self.w
        w.positions[2].trigger()
        self.context(self.row())
        for title in ("Stop", "Restart", "Pause", "Update", "Apply Compose"):
            item = action(w.more_menu, title)
            self.assertFalse(item.isEnabled())
            self.assertIn("Read-only", item.toolTip())
        w.runner.run.reset_mock()
        action(w.more_menu, "Refresh inspector").trigger()
        self.assertTrue(w.inspector.isVisible())
        self.assertEqual(w.runner.run.call_count, 3)

    def pick(self, during=None, original=True):
        path = self.root / "choice.png"
        pixmap = QPixmap(36, 36)
        pixmap.fill(Qt.GlobalColor.magenta)
        self.assertTrue(pixmap.save(str(path)))
        self.context(self.row())
        icons = action(self.w.more_menu, "Customize Service Icon").menu()
        with patch("dockmoid_app.menu_ui.IconPicker") as picker:
            dialog = picker.return_value
            dialog.selected_path = str(path)
            dialog.original = original
            dialog.exec.return_value = QDialog.DialogCode.Accepted
            if during:
                dialog.exec.side_effect = during
            action(icons, "Choose Icon…").trigger()
            dialog.exec.assert_called_once()
        self.w.more_menu.hide()
        path.unlink()

    def test_icon_choice_reaches_views_and_survives_restart_until_reset(self):
        w = self.w
        w.select_id(self.second)
        automatic = w.art.pixmap().toImage()
        w._set_resources([{"Name": "example/pihole:latest", "ID": "abc", "Details": ""}], "image")
        w.resource_table.selectRow(0)
        self.pick()

        def color(icon):
            return icon.pixmap(24, 24).toImage().pixelColor(12, 12).name()

        self.assertEqual(w.art.pixmap().toImage().pixelColor(12, 12).name(), "#ff00ff")
        self.assertEqual(color(self.row().icon), "#ff00ff")
        self.assertTrue(any(color(entry.icon()) == "#ff00ff" for entry, _ in w.quick_popup.artwork))
        self.assertTrue(any(color(link.icon()) == "#ff00ff" for link in
                            w.resource_details.findChildren(QAbstractButton, "containerLink")))
        w.refresh_containers()
        w.modes[1].trigger()
        self.assertEqual(color(w.container_model.index(1, 0).data(Qt.ItemDataRole.DecorationRole)), "#ff00ff")
        self.w = w = self.window()
        w.modes[0].trigger()
        self.app.processEvents()
        self.context(self.row())
        self.assertEqual(color(self.row().icon), "#ff00ff")
        action(action(w.more_menu, "Customize Service Icon").menu(), "Use Automatic Icon").trigger()
        self.assertEqual(w.art.pixmap().toImage(), automatic)
        w._apply_container_rows(w.containers)
        self.assertEqual(w.art.pixmap().toImage(), automatic)
        reopened = self.window()
        reopened.select_id(self.second)
        self.assertEqual(reopened.art.pixmap().toImage(), automatic)

    def test_inspector_edits_replaces_and_restores_through_native_picker(self):
        w = self.w
        w.settings.setValue("read_only", True)
        w.select_id(self.second)
        automatic = w.art.pixmap().toImage()
        edit = w.inspector.findChild(QAbstractButton, "editServiceIcon")
        self.assertIsNotNone(edit)
        self.assertTrue(edit.isVisible())
        self.assertEqual(edit.accessibleName(), "Edit service icon")
        restore_available = []

        def choose():
            dialog = QApplication.activeModalWidget()
            if not isinstance(dialog, QDialog):
                return
            restore = dialog.findChild(QPushButton, "restoreIcon")
            restore_available.append(restore is not None)
            if len(restore_available) < 3:
                library = picker_control(dialog, QListWidget)
                library.setCurrentRow(len(restore_available))
                dialog.accept()
            elif restore:
                restore.click()
            if dialog.isVisible():
                dialog.reject()

        images = []
        for keyboard in (False, True, False):
            self.app.processEvents()
            QTimer.singleShot(0, w, choose)
            if keyboard:
                edit.setFocus()
                QTest.keyClick(edit, Qt.Key.Key_Space)
            else:
                QTest.mouseClick(edit, Qt.MouseButton.LeftButton)
            images.append(w.art.pixmap().toImage())
        self.assertEqual(restore_available, [False, True, True])
        self.assertNotEqual(images[0], automatic)
        self.assertNotEqual(images[0], images[1])
        self.assertEqual(images[2], automatic)
        self.assertEqual(json.loads(w.settings.value("custom_icon_files")), {})
        w.runner.run.assert_not_called()

    def test_downloaded_icon_saves_preview_and_source_without_refetching(self):
        w = self.w
        w.select_id(self.second)
        icon = Icon("selfh.st", "Docker", "https://raw.githubusercontent.com/selfhst/icons/main/svg/docker.svg", "MIT")
        data = (b'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20">'
                b'<rect width="20" height="20" fill="red"/></svg>')

        def choose():
            dialog = QApplication.activeModalWidget()
            if not isinstance(dialog, QDialog):
                return
            try:
                picker_control(dialog, QComboBox, "iconSource").setCurrentText(icon.source)
                picker_control(dialog, QLineEdit).setText(icon.name)
                picker_control(dialog, QPushButton, "searchIcons").click()
                menu_ui.catalogue_pool().waitForDone(2000)
                self.app.processEvents()
                picker_control(dialog, QListWidget).setCurrentRow(0)
                menu_ui.preview_pool().waitForDone(2000)
                self.app.processEvents()
                picker_control(dialog, QComboBox, "iconColors").setCurrentIndex(1)
                picker_control(dialog, QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
            finally:
                if dialog.isVisible():
                    dialog.reject()

        with patch("dockmoid_app.icon_sources.search", return_value=[icon]), \
                patch("dockmoid_app.icon_sources.fetch_icon", return_value=data) as fetch:
            QTimer.singleShot(0, w, choose)
            w.edit_icon_button.click()
            fetch.assert_called_once_with(icon)
        entry = json.loads(w.settings.value("custom_icon_files", "{}"))["docker|service:stack-0/pihole"]
        self.assertEqual((entry["provider"], entry["source"], entry["label"], entry["license"], entry["original"]),
                         (icon.source, icon.url, icon.name, icon.license, False))
        self.assertEqual(w.art.pixmap().toImage().pixelColor(12, 12), QApplication.palette().windowText().color())
        w.runner.run.assert_not_called()

    def test_picker_does_not_write_after_target_changes(self):
        def switch():
            self.w.select_id(self.first)
            return QDialog.DialogCode.Accepted

        self.pick(switch)
        self.assertFalse(self.w.settings.contains("custom_icon_files"))

    def test_tinted_icon_follows_palette_and_invalid_connection_drops_override(self):
        w = self.w
        self.pick(original=False)
        for mode in ("dark", "light"):
            w.apply_preferences(mode)
            self.assertEqual(w.art.pixmap().toImage().pixelColor(12, 12), QApplication.palette().windowText().color())
        w.settings.setValue("connection", "ssh://[")
        w.apply_preferences()
        self.context(self.row())
        icons = action(w.more_menu, "Customize Service Icon").menu()
        self.assertFalse(action(icons, "Choose Icon…").isEnabled())
        self.assertNotIn("_service_icon", w.selected_record())

    def test_group_and_blank_space_do_not_use_previous_selection(self):
        w = self.w
        w.modes[2].trigger()
        w.select_id(self.first)
        self.app.processEvents()
        header = next(b for b in w.inventory.findChildren(QAbstractButton)
                      if b.isVisible() and b.accessibleName().startswith("stack-0"))
        self.context(header)
        QTest.keyClick(header, Qt.Key.Key_Menu)
        self.context(w.inventory.viewport(), QPoint(1, w.inventory.viewport().height() - 1))
        self.assertFalse(w.more_menu.isVisible())

    def test_changed_connection_during_confirmation_cancels_command(self):
        self.live_stub()
        w = self.w
        self.context(self.row())
        w.runner.run.reset_mock()

        def switch(*_):
            w.settings.setValue("connection", "other")
            return QMessageBox.StandardButton.Yes

        with patch.object(QMessageBox, "question", side_effect=switch) as ask:
            action(w.more_menu, "Restart").trigger()
            ask.assert_called_once()
        w.runner.run.assert_not_called()

    def test_import_preview_and_immediate_icon_rule(self):
        w = self.w
        w.select_id(self.second)
        dialog = SettingsDialog(w.settings, w)
        imported = {"custom_icons": "pihole=", "custom_icon_files": "{}", "icon_directory": str(self.root),
                    "compose_directory": "/example"}
        with patch("dockmoid_app.window.QFileDialog.getOpenFileName", return_value=("fixture", "")), \
                patch("dockmoid_app.window.read_widget_settings", return_value=imported), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as ask:
            dialog.import_widget_settings()
        active, stored = ask.call_args.args[2].split("Stored only")
        for key in ("custom_icons", "custom_icon_files", "icon_directory"):
            self.assertIn(key, active)
        self.assertIn("compose_directory", stored)
        with patch("dockmoid_app.window.SettingsDialog", return_value=dialog), \
                patch.object(dialog, "exec", return_value=QDialog.DialogCode.Accepted), \
                patch.object(w, "refresh_containers"):
            w.open_settings()
        self.assertTrue(w.art.pixmap().isNull())
        self.assertTrue(self.row().icon.isNull())

    def test_second_request_targets_new_row_and_hides_missing_fields(self):
        w = self.w
        w._apply_container_rows([dict(r, Ports="", Project="", Service="") for r in w.containers])
        self.context(self.row())
        self.context(self.row(2))
        self.assertEqual(w.selected_record()["Names"], "service-002")
        menu = w.more_menu
        visible = {a.text() for a in menu.actions() if a.isVisible()}
        self.assertIn("Start", visible)
        self.assertFalse(visible & {"Stop", "Pause", "Restart", "Resume", "Kill", "Remove"})
        self.assertEqual([a.text() for a in action(menu, "Copy").menu().actions() if a.isVisible()],
                         ["Name", "ID", "Image"])

    def test_icon_resolution_stays_out_of_repaints(self):
        self.pick()
        with patch("dockmoid_app.window.ServiceIcons.decorate") as decode:
            self.row().grab()
            self.w.modes[1].trigger()
            self.w.container_table.viewport().grab()
            self.w.quick_popup.list.grab()
            decode.assert_not_called()

    def test_inspector_more_reopens_shared_menu_for_new_selection(self):
        w = self.w
        self.context(self.row())
        menu = w.more_menu
        menu.hide()
        w.select_id(self.first)
        self.app.processEvents()
        self.assertIs(w.more_button.menu(), menu)
        events = action(menu, "Events")

        def activate():
            menu.setActiveAction(events)
            QTest.keyClick(menu, Qt.Key.Key_Return)
            menu.hide()

        QTimer.singleShot(0, menu, activate)
        QTest.mouseClick(w.more_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIs(w.inspect_tabs.currentWidget(), w.events_text)
        self.assertEqual(w.selected_record()["ID"], self.first)

    def test_doctor_targets_filtered_service_without_inspector_round_trip(self):
        w = self.w
        w.settings.setValue("read_only", True)
        w.search.setText("service-000")
        w.select_id(self.first)
        target = w.containers[3]["ID"]

        def button(name):
            return next(b for b in w.findings.findChildren(QAbstractButton) if b.accessibleName() == name)

        w.show_page("Doctor")
        self.assertFalse(button("Diagnose service-003").isEnabled())
        w.findings.diagnose.emit(target)
        self.assertFalse(w.diagnosis_pending)
        self.live_stub()
        w.show_page("Doctor")
        w.runner.run.reset_mock()
        button("Diagnose service-003").click()
        self.assertTrue(w.findings.isVisible())
        self.assertEqual(w.selected_record()["ID"], self.first)
        self.assertEqual(w.search.text(), "service-000")
        w.runner.run.assert_called_once()
        self.assertEqual(w.runner.run.call_args.args[0][-2:], ["inspect", target])
        button("View logs for service-003").click()
        self.assertEqual(w.selected_record()["ID"], target)
        self.assertTrue(w.logs_text.isVisible())
        w.show_page("Doctor")
        w.runner.run.reset_mock()
        for identifier in ("gone", target):
            if identifier == target:
                w._inventory_failed("Offline")
            w.findings.view_logs.emit(identifier)
            w.findings.diagnose.emit(identifier)
            self.assertTrue(w.nav_buttons["Doctor"].isChecked())
        w.runner.run.assert_not_called()

    def test_diagnosis_uses_clicked_service_and_resume_replaces_pause(self):
        self.live_stub()
        w = self.w
        self.context(self.row(3))
        menu = w.more_menu
        self.assertTrue(action(menu, "Resume").isEnabled())
        self.assertFalse(any(a.text() == "Pause" and a.isVisible() for a in menu.actions()))
        menu.setActiveAction(action(menu, "Diagnose container"))
        QTest.keyClick(menu, Qt.Key.Key_Return)
        self.assertEqual(w.runner.run.call_args.args[0][-2:], ["inspect", w.containers[3]["ID"]])

    def test_window_cleanup_releases_popup_menus_and_actions(self):
        other = MainWindow(simulate=1)
        other.select_id(other.containers[0]["ID"])
        other.more_menu.popup(QPoint(10, 10))
        menus = other.findChildren(QMenu)
        objects = [other, other.quick_popup, *menus, *(item for menu in menus for item in menu.actions())]
        destroyed = [(type(obj).__name__, QSignalSpy(obj.destroyed)) for obj in objects]
        self.dispose_window(other)
        self.assertEqual([name for name, spy in destroyed if not spy.count()], [])
        self.assertNotIn(other.quick_popup, self.app.topLevelWidgets())

    def reset_action(self, entries):
        self.w.settings.setValue("custom_icon_files", json.dumps(entries))
        self.context(self.row())
        icons = action(self.w.more_menu, "Customize Service Icon").menu()
        reset = action(icons, "Use Automatic Icon")
        self.assertTrue(reset.isEnabled())
        return reset

    def test_missing_service_file_can_be_reset_without_confirmation(self):
        reset = self.reset_action({"docker|service:stack-0/pihole": {"file": "missing.png"}})
        with patch.object(QMessageBox, "question") as ask:
            reset.trigger()
            ask.assert_not_called()
        self.assertEqual(json.loads(self.w.settings.value("custom_icon_files")), {})

    def test_picker_restore_of_missing_shared_image_requires_confirmation(self):
        w = self.w
        entries = {"docker|image:example/pihole:latest": {"file": "missing.png"}}
        w.settings.setValue("custom_icon_files", json.dumps(entries))
        w.select_id(self.second)
        buttons = QMessageBox.StandardButton
        with patch("dockmoid_app.menu_ui.IconPicker") as factory, \
                patch.object(QMessageBox, "question", return_value=buttons.Cancel) as ask:
            picker = factory.return_value
            picker.exec.return_value = QDialog.DialogCode.Accepted
            picker.remove_requested = True
            w.edit_icon_button.click()
            self.assertTrue(factory.call_args.kwargs["has_custom"])
            self.assertEqual(ask.call_args.args[-1], buttons.Cancel)
            self.assertEqual(json.loads(w.settings.value("custom_icon_files")), entries)
            ask.return_value = buttons.Yes
            w.edit_icon_button.click()
        self.assertEqual(json.loads(w.settings.value("custom_icon_files")), {})

    def test_shared_reset_defaults_to_cancel_and_clears_only_related_keys_on_accept(self):
        unrelated = {"docker|name:service-000": {"file": "keep.png"}}
        entries = {**unrelated, "docker|service:stack-0/pihole": {"file": "service.png"},
                   "docker|name:service-001": {"file": "name.png"},
                   "docker|image:example/pihole:latest": {"file": "image.png"}}
        reset = self.reset_action(entries)
        buttons = QMessageBox.StandardButton
        with patch.object(QMessageBox, "question", return_value=buttons.Cancel) as ask:
            reset.trigger()
            ask.assert_called_once()
            _, _, detail, options, default = ask.call_args.args
            self.assertIn("example/pihole:latest", detail)
            self.assertIn("all services", detail.lower())
            self.assertEqual(options, buttons.Yes | buttons.Cancel)
            self.assertEqual(default, buttons.Cancel)
            self.assertEqual(json.loads(self.w.settings.value("custom_icon_files")), entries)
            ask.return_value = buttons.Yes
            reset.trigger()
        self.assertEqual(json.loads(self.w.settings.value("custom_icon_files")), unrelated)
        self.w.runner.run.assert_not_called()

    def test_shared_reset_rechecks_generation_after_confirmation(self):
        entries = {"docker|image:example/pihole:latest": {"file": "missing.png"}}
        reset = self.reset_action(entries)

        def reconnect(*_):
            self.w.connection_generation += 1
            return QMessageBox.StandardButton.Yes

        with patch.object(QMessageBox, "question", side_effect=reconnect) as ask:
            reset.trigger()
            ask.assert_called_once()
        self.assertEqual(json.loads(self.w.settings.value("custom_icon_files")), entries)

    def test_prepared_replacement_reuses_pixels_for_replicas_without_decoding(self):
        w = self.w
        selected, replica, other, unrelated = map(dict, w.containers)
        replica.update(Project=selected["Project"], Service=selected["Service"])
        other["Image"] = selected["Image"]
        path = self.root / "choice.png"
        pixmap = QPixmap(128, 128)
        pixmap.fill(Qt.GlobalColor.blue)
        self.assertTrue(pixmap.save(str(path)))
        for row in (selected, other, unrelated):
            w._service_icons().choose(row, path)
        w._apply_container_rows([selected, replica, other, unrelated])
        w.select_id(selected["ID"])
        unchanged = [row["_service_icon"].cacheKey() for row in w.containers[2:]]
        pixmap.fill(Qt.GlobalColor.magenta)
        self.assertTrue(pixmap.save(str(path)))
        prepared = PreparedIcon(path)
        with patch("dockmoid_app.menu_ui.IconPicker") as picker, \
                patch("PySide6.QtGui.QImageReader.read", side_effect=AssertionError("unexpected decode")):
            dialog = picker.return_value
            dialog.exec.return_value = QDialog.DialogCode.Accepted
            dialog.prepared_icon = prepared
            dialog.original = True
            w._customize_icon(False)
            for row in w.containers[:2]:
                rendered = row["_service_icon"].pixmap(128, 128).toImage()
                self.assertEqual(rendered.size(), pixmap.size())
                self.assertEqual(rendered.pixelColor(16, 16).name(), "#ff00ff")
            w._customize_icon(True)
        for row in w.containers[:2]:
            self.assertNotIn("_service_icon", row)
        self.assertEqual([row["_service_icon"].cacheKey() for row in w.containers[2:]], unchanged)

    def test_shared_reset_keeps_shadowing_service_without_reloading_it(self):
        w = self.w
        selected, named, shared, shadowed = map(dict, w.containers)
        named["Names"] = selected["Names"]
        shared["Image"] = shadowed["Image"] = selected["Image"]
        custom = self.root / "dockmoid/icons/custom"
        custom.mkdir(parents=True)
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.GlobalColor.blue)
        self.assertTrue(pixmap.save(str(custom / "blue.png")))
        entry = {"file": "blue.png", "original": True}
        entries = {
            "docker|name:" + selected["Names"]: entry,
            "docker|image:" + shared["Image"]: entry,
            "docker|service:" + shadowed["Project"] + "/" + shadowed["Service"]: entry,
        }
        w.settings.setValue("custom_icon_files", json.dumps(entries))
        w._apply_container_rows([selected, named, shared, shadowed])
        w.select_id(selected["ID"])
        self.assertTrue(all("_service_icon" in row for row in w.containers))
        previous = w.containers[-1]["_service_icon"].cacheKey()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                patch("PySide6.QtGui.QImageReader.read", side_effect=AssertionError("shadowed image decoded")):
            w._customize_icon(True)
        self.assertTrue(all("_service_icon" not in row for row in w.containers[:3]))
        self.assertEqual(w.containers[-1]["_service_icon"].cacheKey(), previous)
