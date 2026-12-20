import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from dockmoid_app.runner import CommandResult

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QDialog, QMessageBox
from shiboken6 import isValid

from dockmoid_app.window import MainWindow, SettingsDialog


class DesktopShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config_dir = tempfile.TemporaryDirectory()
        os.environ["XDG_CONFIG_HOME"] = cls.config_dir.name
        cls.app = QApplication.instance() or QApplication(["dockmoid-test"])

    @classmethod
    def tearDownClass(cls):
        cls.config_dir.cleanup()

    def cleanup_window(self, window):
        self.addCleanup(self.app.sendPostedEvents, window, QEvent.Type.DeferredDelete)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)

    def manager(self):
        window = MainWindow(simulate=2)
        self.cleanup_window(window)
        window.simulate = None
        self.requests = []
        self.handles = []

        def run(argv, callback, timeout_ms):
            self.requests.append((argv, callback))
            self.handles.append(Mock(state='running'))
            return self.handles[-1]

        window.runner.run = run
        window._apply_controls()
        window.poll_timer.stop()
        return window

    def choose(self, window, index=0):
        window.show()
        window.poll_timer.stop()
        self.app.processEvents()
        name = f"service-{index:03d}"
        row = next(b for b in window.inventory.findChildren(QAbstractButton)
                   if b.isVisible() and b.accessibleName() == name)
        QTest.mouseClick(row, Qt.MouseButton.LeftButton)
        self.assertEqual(window.current_container["Names"], name)

    def reply(self, index, output=b'', state='ok', stderr=b''):
        argv, callback = self.requests[index]
        callback(CommandResult(tuple(argv), state, 0, output, stderr))

    def test_log_tab_tracks_output_errors_and_selection_changes(self):
        w = self.manager()
        self.choose(w)
        w._open_finding(w.current_container["ID"], logs=True)
        self.assertIs(w.inspect_tabs.currentWidget(), w.log_view)
        self.assertIs(w.logs_text, w.log_view.editor)
        self.reply(0, b"\x1b[31mERROR\x1b[0m disk full")
        self.assertEqual(w.logs_text.toPlainText(), "ERROR disk full")
        w.log_view.search.setText("disk")
        w.select_id(w.containers[1]["ID"])
        self.assertFalse(w.log_view.search.text())
        self.reply(3, state="failed", stderr=b"\x1b[31mdenied\x1b[0m")
        self.assertEqual(w.logs_text.toPlainText(), "denied")
        w._select(None)
        w.log_view.full.toggle()
        self.assertFalse(w.logs_text.toPlainText())

    def test_window_destruction_invalidates_retained_list_rows(self):
        window = MainWindow(simulate=2)
        window._activity("Refresh", "Done")
        popup = window.quick_popup
        rows = {"popup": popup.list.item(0), "activity": window.activity.item(0)}
        window.deleteLater()
        self.app.sendPostedEvents(window, QEvent.Type.DeferredDelete)
        self.app.sendPostedEvents(popup, QEvent.Type.DeferredDelete)
        for name, row in rows.items():
            with self.subTest(name=name):
                self.assertIsNotNone(row)
                self.assertFalse(isValid(row))

    def test_read_only_blocks_every_mutation_even_during_confirmation(self):
        w = self.manager()
        self.choose(w)
        self.addCleanup(w.settings.remove, 'read_only')
        w.compose_file.setText('/tmp/compose.yaml')
        w.compose_service_input.setText('web')
        w._resources_received(CommandResult((), 'ok', 0, b'[{"ID":"abc"}]', b''), 'image')
        w.resource_table.selectRow(0)
        w.compose_path, w.compose_project, w.compose_service = '/tmp/compose.yaml', 'demo', 'web'
        before = len(self.requests)

        def lock(*args):
            w.settings.setValue('read_only', True)
            w.apply_preferences()
            return QMessageBox.StandardButton.Yes

        with patch('dockmoid_app.window.QMessageBox.question', side_effect=lock) as ask:
            w.perform_action('stop')
            for verb in ('stop', 'restart', 'pause', 'update', 'apply'):
                w.perform_action(verb)
            w.apply_compose()
            w.deploy_compose()
            w._compose_validated(CommandResult((), 'ok', 0, b'web', b''), '/tmp/compose.yaml', 'web', True)
            w.remove_resource()
            ask.assert_called_once()
        self.assertEqual(len(self.requests), before)
        self.assertTrue(w.lock_label.isVisible())
        for button in (*w.action_buttons.values(), w.compose_deploy, w.resource_remove):
            self.assertFalse(button.isEnabled())
            self.assertIn('Read-only', button.toolTip())

    def test_stats_are_keyed_by_id_and_expire_on_inventory_failure(self):
        w = self.manager()
        w.refresh_containers()
        self.reply(-1, b'[{"ID":"abc123","Names":"web","State":"running"},{"ID":"def123","Names":"web","State":"running"}]')
        self.reply(-1, b'abc|web|13%|2%\ndef|web|3%|9%')
        self.assertEqual([r.get('CPU') for r in w.containers], [13., 3.])
        w.refresh_containers()
        self.reply(-1, b'[{"ID":"abc123","Names":"web","State":"running"}]')
        pending = len(self.requests) - 1
        w.refresh_containers()
        self.reply(-1, state='failed')
        self.reply(pending, b'abc|web|22%|7%')
        self.assertNotIn('CPU', w.containers[0])
        self.assertIn('CPU —', w.usage["CPU"].text())

    def test_row_action_and_table_sort_target_the_selected_id(self):
        w = self.manager()
        w.apply_preferences()
        w.show()
        self.app.processEvents()
        button = next(b for b in w.inventory.findChildren(QAbstractButton)
                      if b.isVisible() and b.accessibleName() == 'Stop service-001')
        with patch('dockmoid_app.window.QMessageBox.question', return_value=QMessageBox.StandardButton.No) as ask:
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            self.assertIn(w.containers[1]['ID'], ask.call_args.args[2])
        self.addCleanup(w.settings.remove, 'view_mode')
        w.modes[1].trigger()
        w._apply_container_rows([dict(w.containers[0], CPU=9.), dict(w.containers[1], CPU=12.)])
        w.sorts[4].trigger()
        self.assertEqual(w.container_table.currentIndex().row(), 0)
        self.assertEqual(w.container_model.index(0, 0).data(), 'service-001')
        w.container_table.selectRow(1)
        self.assertEqual(w.current_container['ID'], w.containers[0]['ID'])
        self.assertEqual(len(self.requests), 6)
        w.filters[3].trigger()
        self.assertIsNone(w.current_container)

    def test_pause_resume_and_explicit_refresh(self):
        w = self.manager()
        self.choose(w)
        w.inspector_refresh.click()
        self.reply(0, b'stale')
        self.reply(3, b'fresh')
        self.assertEqual(w.logs_text.toPlainText(), 'fresh')
        for state, title, verb in [('running', 'Pause', 'pause'), ('paused', 'Resume', 'unpause')]:
            w._apply_container_rows([dict(w.current_container, State=state)])
            action = next(a for a in w.more_menu.actions() if a.text() == title and a.isVisible())
            with patch('dockmoid_app.window.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes) as ask:
                action.trigger()
                self.assertIn(title, ask.call_args.args[1])
                self.assertEqual(self.requests[-1][0][-2:], [verb, w.current_container['ID']])
            self.reply(-1)

    def test_stats_without_alerts_follow_id_without_reloading_inspector(self):
        w = self.manager()
        self.addCleanup(w.settings.remove, 'alerts_enabled')
        w.settings.setValue('alerts_enabled', False)
        data = b'[{"ID":"abc123","Names":"service-000","State":"running"}]'
        w.refresh_containers()
        self.reply(-1, data)
        self.assertIn('stats', self.requests[-1][0])
        self.choose(w)
        self.reply(2, b'keep')
        self.reply(1, b'abc|service-000|99.1%|95%')
        self.assertEqual(w.current_container['CPU'], 99.1)
        self.assertEqual(w.current_container['Memory'], 95.0)
        self.assertIn('99.10%', w.usage["CPU"].text())
        self.assertFalse(w.alert_started)
        w.refresh_containers()
        self.reply(-1, data)
        self.assertEqual(w.current_container['CPU'], 99.1)
        self.reply(-1, b'def|service-000|88%|12%')
        self.assertNotIn('CPU', w.current_container)
        self.assertEqual(w.logs_text.toPlainText(), 'keep')
        self.assertEqual(len(self.requests), 7)

    def test_widget_import_activates_view_detail_and_read_only(self):
        w = self.manager()
        dialog = SettingsDialog(w.settings, w)
        imported = dict(view_mode='grid', detail_level=3, read_only=True)
        with patch('dockmoid_app.window.QFileDialog.getOpenFileName', return_value=('fixture', '')), patch(
                'dockmoid_app.window.read_widget_settings', return_value=imported), patch(
                'dockmoid_app.window.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes) as ask:
            dialog.import_widget_settings()
            self.assertNotIn('stored only', ask.call_args.args[2].lower())
        for key, value in imported.items():
            self.assertEqual(dialog.values()[key], value)

    def test_password_uri_cannot_be_saved_or_run_on_startup(self):
        window = self.manager()
        self.addCleanup(window.settings.remove, 'connection')
        uri = 'ssh://user:private@host'
        with patch('dockmoid_app.window.SettingsDialog') as dialog, patch('dockmoid_app.window.QMessageBox.warning') as warn:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.values.return_value = {'connection': uri}
            window.open_settings()
            self.assertFalse(window.settings.value('connection', ''))
            warn.assert_called_once()
        window.settings.setValue('connection', uri)
        with patch('dockmoid_app.window.CommandRunner.run') as run:
            blocked = MainWindow()
            self.cleanup_window(blocked)
            run.assert_not_called()
            self.assertIn('password', blocked.banner.text())

    def test_simulation_never_dispatches_live_engine_commands(self):
        window = MainWindow(simulate=2)
        self.cleanup_window(window)
        with patch.object(window.runner, 'run') as run, patch('dockmoid_app.window.QMessageBox.question') as ask:
            self.choose(window)
            window.perform_action('stop')
            window.compose_file.setText('/tmp/compose.yaml')
            window.compose_service_input.setText('web')
            window.deploy_compose()
            window.run_doctor()
            run.assert_not_called()
            ask.assert_not_called()
            self.assertFalse(window.compose_deploy.isEnabled())
            self.assertFalse(window.action_buttons['stop'].isEnabled())

    def test_remote_labels_cannot_select_local_compose_files(self):
        window = self.manager()
        window.settings.setValue('connection', 'staging')
        self.addCleanup(window.settings.remove, 'connection')
        self.choose(window)
        self.reply(1, b'[{"State":{},"Config":{"Labels":{"com.docker.compose.project":"staging","com.docker.compose.project.config_files":"/tmp/a.yaml","com.docker.compose.service":"web"}}}]')
        self.reply(-1, b'ssh://remote\n')
        self.assertFalse(window.action_buttons['apply'].isEnabled())
        with patch('dockmoid_app.window.QMessageBox.question') as ask:
            window.apply_compose()
            ask.assert_not_called()

    def test_late_deploy_completion_keeps_new_validation_and_records_outcome(self):
        w = self.manager()
        w.compose_file.setText('/tmp/compose.yaml')
        for state in ('failed', 'ok'):
            with self.subTest(state=state):
                w.compose_service_input.setText('web')
                w.deploy_compose()
                with patch('dockmoid_app.window.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
                    self.reply(-1, b'web')
                pending = len(self.requests) - 1
                self.assertIn('up', self.requests[pending][0])
                w.compose_service_input.setText('api')
                w.validate_compose()
                self.reply(-1, b'api')
                status = w.compose_status.text()
                self.assertIn('Validation passed for service api', status)
                self.reply(pending, state=state)
                self.assertEqual(w.compose_status.text(), status)
                self.assertIn('web', w.activity.item(0).text())
                self.assertIn('completed' if state == 'ok' else 'failed', w.activity.item(0).text())
        self.assertIn('ps', self.requests[-1][0])

    def test_failed_inventory_disables_stale_actions_and_clears_doctor_until_recovery(self):
        w = self.manager()
        self.choose(w)
        w._apply_container_rows([w.containers[0], dict(w.containers[1], State='paused')])
        w.show_page('Doctor')
        self.app.processEvents()
        def links():
            return [b for b in w.findings.findChildren(QAbstractButton) if b.isVisible()]
        self.assertTrue(links())
        w.refresh_containers()
        self.reply(-1, state='failed')
        self.assertFalse(links())
        self.assertIn('unavailable', w.findings_status.text().lower())
        w.show_page('Containers')
        w.show_page('Doctor')
        self.assertFalse(links())
        w.show_page('Containers')
        self.assertTrue(w.inventory.isVisible())
        self.assertFalse(w.action_buttons['stop'].isEnabled())
        w.compose_path, w.compose_project, w.compose_service = '/tmp/compose.yaml', 'test', 'web'
        with patch('dockmoid_app.window.QMessageBox.question') as ask:
            w.perform_action('stop')
            w.apply_compose()
            ask.assert_not_called()
        w.show_page('Doctor')
        w.refresh_containers()
        self.reply(-1, b'[{"ID":"bbb","Names":"new","State":"paused"}]')
        self.app.processEvents()
        self.assertCountEqual([b.accessibleName() for b in links()],
                              ['Open container new', 'View logs for new', 'Diagnose new'])
        self.assertFalse(w.findings_status.isVisible())

    def test_partial_or_malformed_inventory_never_authorizes_removal(self):
        w = self.manager()
        w.show_page('Resources')
        w.resource_kind.setCurrentIndex(1)
        self.reply(-1, b'{"Name":"data"}')
        w.resource_table.selectRow(0)
        self.assertTrue(w.resource_remove.isEnabled())
        row = b'{"ID":"abc","Names":"web","State":"running","Mounts":""}'
        for payload in (b'garbage', b'null', b'{}', row + b'\nbroken', b'[' + row + b',null]',
                        b'[' + row + b',{}]', row + b'\n' + row, row.replace(b'"abc"', b'null'),
                        row.replace(b'"Mounts":""', b'"Mounts":[{}]'), b'\xff'):
            with self.subTest(payload=payload):
                previous = [r['ID'] for r in w.containers]
                w.refresh_containers()
                self.reply(-1, payload)
                self.assertFalse(w.inventory_loaded)
                self.assertEqual([r['ID'] for r in w.containers], previous)
                self.assertFalse(w.resource_remove.isEnabled())
                with patch('dockmoid_app.window.QMessageBox.question') as ask:
                    w.remove_resource()
                    ask.assert_not_called()
                w.refresh_containers()
                self.reply(-1, b'[]')
                self.assertTrue(w.resource_remove.isEnabled())
        w.refresh_containers()
        self.reply(-1, b'')
        self.assertTrue(w.inventory_loaded)
        w.settings.setValue('engine', 'podman')
        self.addCleanup(w.settings.remove, 'engine')
        w.refresh_containers()
        self.reply(-1, b'')
        self.assertFalse(w.resource_remove.isEnabled())

    def test_incomplete_resource_response_has_no_removal_target(self):
        w = self.manager()
        for payload in (b'{"ID":"abc"}\ninvalid', b'[{"ID":"abc"},{}]', b'[{"ID":null}]'):
            w.refresh_resources()
            self.reply(-1, payload)
            self.assertIn('invalid', w.resource_status.text().lower())
            self.assertFalse(w.resource_model.records)
            self.assertFalse(w.resource_remove.isEnabled())

    def test_removal_confirmation_cannot_survive_inventory_failure_and_recovery(self):
        w = self.manager()
        w.resource_kind.setCurrentIndex(1)
        self.reply(-1, b'{"Name":"data"}')
        w.resource_table.selectRow(0)
        def reconnect(*args):
            w.refresh_containers()
            self.reply(-1, state='truncated')
            w.refresh_containers()
            self.reply(-1, b'[]')
            return QMessageBox.StandardButton.Yes
        with patch('dockmoid_app.window.QMessageBox.question', side_effect=reconnect) as ask:
            w.remove_resource()
            ask.assert_called_once()
        self.assertFalse(any('rm' in argv for argv, _ in self.requests))

    def test_unknown_container_references_cannot_prompt_removal(self):
        w = self.manager()
        w.resource_kind.setCurrentIndex(1)
        self.reply(-1, b'{"Name":"data"}')
        w.resource_table.selectRow(0)
        for mounts in (b'', b',"Mounts":null'):
            w.refresh_containers()
            self.reply(-1, b'{"ID":"abc","Names":"web","State":"running"' + mounts + b'}')
            self.assertFalse(w.resource_remove.isEnabled())
            with patch('dockmoid_app.window.QMessageBox.question') as ask:
                w.remove_resource()
                ask.assert_not_called()

    def test_doctor_does_not_report_stale_inventory_after_pending_check(self):
        w = self.manager()
        self.choose(w)
        w.diagnose_selected()
        pending = len(self.requests) - 1
        w.refresh_containers()
        self.reply(-1, state='failed')
        count = len(self.requests)
        self.reply(pending, b'[{"State":{}}]')
        self.assertEqual(len(self.requests), count)
        w.diagnose_selected()
        self.assertEqual(len(self.requests), count)
        w.run_doctor()
        self.reply(-1, b'28')
        self.assertNotIn('Containers: 2', w.doctor_text.toPlainText())
        self.assertIn('unavailable', w.doctor_text.toPlainText().lower())

    def test_refresh_failure_during_confirmation_cancels_dispatch(self):
        w = self.manager()
        self.choose(w)
        w.refresh_containers()
        def fail(*args):
            self.reply(-1, state='failed')
            return QMessageBox.StandardButton.Yes
        with patch('dockmoid_app.window.QMessageBox.question', side_effect=fail):
            w.perform_action('stop')
        self.assertFalse(any('stop' in argv for argv, _ in self.requests))

    def test_deploy_excludes_reentry_through_confirmation_and_completion(self):
        w = self.manager()
        w.compose_file.setText("/tmp/project.yaml")
        w.compose_service_input.setText("web")
        w.compose_deploy.click()
        self.assertFalse(w.compose_validate.isEnabled())
        self.assertFalse(w.load_services.isEnabled())
        self.assertFalse(w.compose_deploy.isEnabled())
        w.deploy_compose()
        self.assertEqual(len(self.requests), 1)

        def confirm(*args):
            self.assertFalse(w.compose_deploy.isEnabled())
            w.deploy_compose()
            return QMessageBox.StandardButton.Yes

        with patch("dockmoid_app.window.QMessageBox.question", side_effect=confirm):
            self.reply(0, b"web")
        self.assertEqual(len(self.requests), 2)
        self.assertTrue(w.compose_validate.isEnabled())
        self.assertTrue(w.load_services.isEnabled())
        self.assertEqual(self.requests[1][0][-1], "web")
        self.assertIn("--no-recreate", self.requests[1][0])
        w.compose_service_input.setText("api")
        w._apply_controls()
        w.poll_timer.stop()
        self.assertFalse(w.compose_deploy.isEnabled())
        w.validate_compose(deploy=True)
        self.assertEqual(len(self.requests), 2)
        self.reply(1, state="failed")
        self.assertTrue(w.compose_deploy.isEnabled())
        self.assertEqual(w.compose_service_input.text(), "api")
        self.assertIn("web", w.activity.item(0).text())

    def test_deploy_retry_after_validation_failure_cancel_edit_and_host_switch(self):
        w = self.manager()
        self.addCleanup(w.settings.remove, "connection")
        w.compose_file.setText("/tmp/project.yaml")
        w.compose_service_input.setText("web")
        for state, output in (("failed", b""), ("ok", b"other"), ("cancelled", b""), ("ok", b"web")):
            w.deploy_compose()
            self.assertFalse(w.compose_deploy.isEnabled())
            with patch("dockmoid_app.window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                self.reply(-1, output, state=state)
            self.assertTrue(w.compose_deploy.isEnabled())
        w.deploy_compose()
        w.compose_service_input.setText("api")
        self.assertTrue(w.compose_deploy.isEnabled())
        w.deploy_compose()
        with patch("dockmoid_app.window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes) as ask:
            self.reply(-2, b"web")
            ask.assert_not_called()
            self.assertFalse(w.compose_deploy.isEnabled())
            self.reply(-1, b"api")
        old = len(self.requests) - 1
        self.assertIn("up", self.requests[old][0])
        with patch("dockmoid_app.window.SettingsDialog") as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.values.return_value = {"connection": "staging"}
            w.open_settings()
        self.assertTrue(w.compose_deploy.isEnabled())
        w.compose_file.setText("/tmp/other.yaml")
        w.compose_service_input.setText("web")
        w.deploy_compose()
        self.reply(old)
        self.assertFalse(w.compose_deploy.isEnabled())
        with patch("dockmoid_app.window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            self.reply(-1, b"web")
        self.reply(-1)
        self.assertTrue(w.compose_deploy.isEnabled())

    def test_fresh_deployment_never_replaces_existing_service(self):
        window = self.manager()
        window.compose_file.setText('/tmp/compose.yaml')
        window.compose_service_input.setText('web')
        window.deploy_compose()
        with patch('dockmoid_app.window.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            self.reply(-1, b'web\n')
        self.assertIn('--no-recreate', self.requests[-1][0])

    def test_only_current_inspector_can_enable_one_project_update(self):
        window = self.manager()
        self.choose(window)
        self.choose(window, 1)
        labels = b'[{"State":{"Status":"running"},"Config":{"Labels":{"com.docker.compose.project":"staging","com.docker.compose.project.config_files":"/tmp/a.yaml","com.docker.compose.service":"web"}}}]'
        self.reply(4, state='failed')
        self.reply(0, b'old logs')
        self.reply(1, labels)
        self.reply(2, b'old events')
        self.assertFalse(window.action_buttons['update'].isEnabled())
        self.assertNotIn('old', window.logs_text.toPlainText() + window.events_text.toPlainText())
        self.choose(window)
        self.reply(7, labels)
        self.assertFalse(window.action_buttons['apply'].isEnabled())
        self.reply(9, b'unix:///var/run/docker.sock\n')
        self.assertTrue(window.action_buttons['apply'].isEnabled())
        with patch('dockmoid_app.window.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes) as ask:
            window.perform_action('update')
            self.assertIn('staging', ask.call_args.args[2])
            self.assertIn('staging', self.requests[-1][0])
            self.assertFalse(window.action_buttons['update'].isEnabled())
            self.assertFalse(window.action_buttons['apply'].isEnabled())
            window.perform_action('apply')
            ask.assert_called_once()
        self.choose(window, 1)
        self.assertFalse(window.action_buttons['apply'].isEnabled())

    def test_resource_switch_and_reconnection_ignore_old_results(self):
        window = self.manager()
        window.resource_kind.setCurrentIndex(1)
        window.resource_kind.setCurrentIndex(2)
        self.reply(0, b'{"Name":"old-volume"}')
        self.assertFalse(window.resource_remove.isEnabled())
        self.assertFalse(window.resource_model.records)
        self.reply(1, b'{"Name":"old-net"}')
        window.resource_table.selectRow(0)
        self.choose(window)
        window.compose_file.setText('/tmp/old.yaml')
        window.show_page('Resources')
        stale = len(self.requests) - 1
        with patch('dockmoid_app.window.SettingsDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.values.return_value = {'connection': 'remote'}
            self.addCleanup(window.settings.remove, 'connection')
            window.open_settings()
        self.reply(stale, b'{"Name":"stale"}')
        self.assertFalse(window.resource_model.records)
        self.assertFalse(window.resource_remove.isEnabled())
        self.assertFalse(window.containers)
        self.assertIsNone(window.current_container)
        self.assertFalse(window.compose_file.text())
        self.assertTrue(any('network' in argv and 'remote' in argv for argv, _ in self.requests))

    def test_cli_appearance_precedes_saved_preferences_and_show_restores_polling(self):
        with patch('dockmoid_app.window.theme.apply') as apply:
            window = MainWindow(simulate=0, theme_override='system')
            self.cleanup_window(window)
            apply.assert_called_once_with(self.app, 'system')
        self.assertTrue(window.isHidden())
        window.settings.setValue('keep_running', True)
        self.addCleanup(window.settings.remove, 'keep_running')
        window.apply_preferences()
        self.assertEqual(window.poll_timer.interval(), 30000)
        window.show()
        self.assertEqual(window.poll_timer.interval(), 5000)

    def test_login_command_quotes_executable(self):
        window = self.manager()
        with patch('sys.executable', '/tmp/My Projects/100%/python'):
            window._write_autostart(True)
        entry = Path(self.config_dir.name, 'autostart', 'dockmoid.desktop').read_text()
        self.assertIn('Exec="/tmp/My Projects/100%%/python" -m dockmoid_app', entry)
        icon = next(line[5:] for line in entry.splitlines() if line.startswith('Icon='))
        canonical = Path(__file__).resolve().parents[2] / 'contents/icons/dockmoid.png'
        self.assertEqual(Path(icon).read_bytes(), canonical.read_bytes())

    def test_validate_and_deploy_require_exact_service_match(self):
        window = self.manager()
        window.compose_file.setText('/tmp/project.yaml')
        window.compose_service_input.setText('web')
        with patch('dockmoid_app.window.QMessageBox.question', return_value=QMessageBox.StandardButton.No) as ask:
            for action in (window.validate_compose, window.deploy_compose):
                action()
                self.reply(-1, b'web-dev\n')
                self.assertIn('not found', window.compose_status.text())
                ask.assert_not_called()
            window.deploy_compose()
            self.reply(-1, b'web\n')
            ask.assert_called_once()
        self.assertFalse(window.compose_service)

    def test_latest_doctor_request_owns_report_and_logs_include_stderr(self):
        window = self.manager()
        self.choose(window)
        self.reply(0, b'starting', stderr=b'permission denied')
        self.assertIn('permission denied', window.logs_text.toPlainText())
        self.assertIn('starting', window.logs_text.toPlainText())
        window.run_doctor()
        window.diagnose_selected()
        window.diagnose_selected()
        self.reply(5, b'[{"State":')
        self.reply(6, stderr=b'permission denied')
        self.reply(3, b'old version')
        self.reply(4, b'[]')
        self.assertEqual(len(self.requests), 7)
        report = window.doctor_text.toPlainText()
        self.assertIn('incomplete', report.lower())
        self.assertIn('Recent logs contain', report)
        self.assertNotIn('No immediate failure', report)
        window.diagnose_selected()
        self.reply(-1, state='failed')
        window.run_doctor()
        self.reply(-1, b'latest version')
        self.reply(-2, b'old')
        self.assertIn('latest version', window.doctor_text.toPlainText())

    def test_filter_clears_hidden_selection(self):
        window = self.manager()
        self.choose(window)
        window.search.setText('no match')
        self.reply(0, b'old')
        self.assertIsNone(window.current_container)
        self.assertFalse(window.logs_text.toPlainText())
        self.assertFalse(any(button.isEnabled() for button in window.action_buttons.values()))

    def test_initial_failure_never_claims_connected(self):
        with patch('dockmoid_app.window.CommandRunner.run') as run:
            window = MainWindow()
            self.cleanup_window(window)
            self.assertTrue(window.empty_state.isHidden())
            run.call_args.args[1](CommandResult((), 'missing', None, b'', b''))
            self.assertTrue(window.empty_state.isHidden())
            window.refresh_containers()
            run.call_args.args[1](CommandResult((), 'ok', 0, b'[]', b''))
            self.assertFalse(window.empty_state.isHidden())

    def test_edited_controls_override_import(self):
        window = self.manager()
        dialog = SettingsDialog(window.settings, window)
        dialog.imported = {'engine': 'podman', 'connection': 'old', 'view_mode': 'grid', 'custom_icons': 'web'}
        dialog.connection.setText('new')
        values = dialog.values()
        self.assertEqual((values['engine'], values['connection'], values['view_mode'], values['custom_icons']), ('docker', 'new', 'list', 'web'))

    def test_alert_settings_reject_invalid_numbers_and_keep_valid_limits(self):
        window = self.manager()
        keys = ("alert_cpu", "alert_memory", "alert_seconds")
        for key in keys:
            self.addCleanup(window.settings.remove, key)
        for raw, expected in ((("bad", "", "1.5"), (90, 90, 120)),
                              ((-1, 101, 3601), (90, 90, 120)),
                              ((101, -1, -1), (90, 90, 120)),
                              (("0", 0, 0), (0, 0, 0)),
                              ((100, "100", "3600"), (100, 100, 3600))):
            with self.subTest(raw=raw):
                for key, value in zip(keys, raw):
                    window.settings.setValue(key, value)
                values = SettingsDialog(window.settings, window).values()
                self.assertEqual(tuple(values[key] for key in keys), expected)

    def test_stats_use_default_alert_thresholds_and_duration_for_invalid_settings(self):
        window = self.manager()
        for key, value in (("alert_cpu", "bad"), ("alert_memory", 101), ("alert_seconds", -1)):
            window.settings.setValue(key, value)
            self.addCleanup(window.settings.remove, key)
        with patch.object(window, "_notify") as notify, patch("dockmoid_app.window.time.monotonic") as clock:
            for now, usage in ((0, 89), (1, 90), (120, 90), (121, 90)):
                clock.return_value = now
                window.refresh_containers()
                self.reply(-1, b'[{"ID":"abc","Names":"web","State":"running"}]')
                self.reply(-1, f"abc|web|{usage}%|{usage}%".encode())
                if now < 121:
                    notify.assert_not_called()
            self.assertCountEqual([item.args[0] for item in notify.call_args_list],
                                  ["High CPU usage", "High Memory usage"])

    def test_alerts_expire_when_stats_or_inventory_disappear(self):
        window = self.manager()
        window.settings.setValue('alert_seconds', 0)
        self.addCleanup(window.settings.remove, 'alert_seconds')
        with patch.object(window, '_notify') as notify:
            for identifier in ('abc', 'def'):
                window.refresh_containers()
                self.reply(-1, ('[{"ID":"%s","Names":"web","State":"running"}]' % identifier).encode())
                self.reply(-1, f'{identifier}|web|95%|0%'.encode())
            self.assertEqual(notify.call_count, 2)
            window.refresh_containers()
            self.reply(-1, b'[{"ID":"def","Names":"web","State":"running"}]')
            self.reply(-1)
            self.assertFalse(window.alert_sent)
            window.refresh_containers()
            self.reply(-1, b'[{"ID":"def","Names":"web","State":"running"}]')
            self.reply(-1, b'def|web|95%|0%')
            window.refresh_containers()
            self.reply(-1, b'[]')
            self.assertFalse(window.alert_started)
            self.assertFalse(window.alert_sent)

    def test_connection_change_invalidates_open_confirmations_and_inventory(self):
        window = self.manager()
        self.choose(window)
        window.refresh_containers()
        pending = len(self.requests) - 1
        self.addCleanup(window.settings.remove, 'connection')

        def switch(*args):
            with patch('dockmoid_app.window.SettingsDialog') as dialog:
                dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
                dialog.return_value.values.return_value = {'connection': window.engine().context + 'other'}
                window.open_settings()
            return QMessageBox.StandardButton.Yes

        with patch('dockmoid_app.window.QMessageBox.question', side_effect=switch):
            window.perform_action('stop')
        self.reply(pending, b'[{"ID":"abc","Names":"stale"}]')
        self.assertFalse(window.containers)
        self.assertFalse(any('stop' in argv for argv, _ in self.requests))
        window.compose_file.setText('/tmp/project.yaml')
        window.compose_service_input.setText('web')
        window.deploy_compose()
        with patch('dockmoid_app.window.QMessageBox.question', side_effect=switch):
            self.reply(-1, b'web\n')
        self.assertFalse(any('up' in argv for argv, _ in self.requests))

    def test_shutdown_ignores_action_cancellation(self):
        window = self.manager()
        self.choose(window)
        with patch('dockmoid_app.window.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            window.perform_action('stop')
        count = len(self.requests)
        with patch('dockmoid_app.window.QMessageBox.warning') as warn, patch.object(
                window.runner, 'shutdown', side_effect=lambda: self.reply(-1, state='cancelled')):
            window.quit()
            warn.assert_not_called()
            self.assertEqual(len(self.requests), count)

    def test_network_removal_requires_same_inventory_after_confirmation(self):
        window = self.manager()
        window.resource_kind.setCurrentIndex(2)
        self.reply(-1, b'[{"name":"backend","id":"abcd","Driver":"bridge"}]')
        window.resource_table.selectRow(0)
        self.assertEqual(window.resource_model.records[0], {'Name': 'backend', 'ID': 'abcd', 'Details': 'bridge'})

        def confirm(*args):
            window.resource_kind.setCurrentIndex(1)
            return QMessageBox.StandardButton.Yes

        with patch('dockmoid_app.window.QMessageBox.question', side_effect=confirm):
            window.remove_resource()
        self.assertFalse(any('rm' in argv for argv, _ in self.requests))

    def test_changing_selection_cancels_pending_inspector_commands(self):
        window = self.manager()
        self.choose(window)
        self.choose(window, 1)
        for command in self.handles[:3]:
            command.cancel.assert_called_once()

    def test_invalid_nested_inspection_is_unavailable_in_both_views(self):
        window = self.manager()
        self.choose(window)
        invalid = b'[{"State":{"Health":"bad"}}]'
        self.reply(1, invalid)
        self.assertIn('invalid', window.health_text.toPlainText().lower())
        window.diagnose_selected()
        self.reply(-1, invalid)
        self.reply(-1)
        self.assertIn('incomplete', window.doctor_text.toPlainText().lower())

    def test_image_removal_uses_tag_or_dangling_id(self):
        window = self.manager()
        for tag, expected in [('stable', 'example/web:stable'), ('<none>', 'abc')]:
            window.refresh_resources()
            self.reply(-1, ('{"ID":"abc","Repository":"example/web","Tag":"%s"}' % tag).encode())
            window.resource_table.selectRow(0)
            with patch('dockmoid_app.window.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes) as ask:
                window.remove_resource()
                self.assertIn(expected, ask.call_args.args[2])
            self.assertEqual(self.requests[-1][0][-1], expected)

    def test_import_preview_distinguishes_inactive_settings(self):
        window = self.manager()
        dialog = SettingsDialog(window.settings, window)
        active = {'custom_icons': 'web=nginx', 'custom_icon_files': '{}', 'icon_directory': '/icons', 'poll_seconds': 10}
        stored = {'compose_directory': '/deploy', 'compose_storage_directory': '/storage'}
        imported = {**active, **stored}
        with patch('dockmoid_app.window.QFileDialog.getOpenFileName', return_value=('fixture', '')), patch(
                'dockmoid_app.window.read_widget_settings', return_value=imported), patch(
                'dockmoid_app.window.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes) as ask:
            dialog.import_widget_settings()
        preview, marker, inactive = ask.call_args.args[2].lower().partition('stored only')
        self.assertTrue(marker)
        self.assertIn('no effect in the desktop app', inactive)
        for key, value in active.items():
            self.assertIn(f'{key}: {value}', preview)
            self.assertNotIn(key, inactive)
        for key, value in stored.items():
            self.assertIn(f'{key}: {value}', inactive)
            self.assertNotIn(key, preview)
        values = dialog.values()
        for key, value in imported.items():
            self.assertEqual(values[key], value)

    def test_inventory_parsed_once(self):
        window = self.manager()
        window.refresh_containers()
        with patch('dockmoid_app.window.parse_containers', return_value=[]) as parse:
            self.reply(-1, b'[]')
            parse.assert_called_once_with(b'[]', engine=window.engine().name)

    def test_hub_card_configures_safe_preview_without_dispatch(self):
        w = self.manager()
        w.show()
        w.show_page('Deploy')
        w._hub_results(([dict(Name='team/web')], ''))
        self.app.processEvents()
        def click(title):
            self.app.processEvents()
            next(b for b in w.hub_cards.findChildren(QAbstractButton) if b.isVisible() and b.accessibleName() == title).click()
        with patch('PySide6.QtCore.QThreadPool.start') as start:
            click('Similar to team/web')
            self.assertEqual(start.call_args.args[0].query, 'web')
            start.call_args.args[0].signals.finished.emit(([dict(Name='team/web')], ''))
        click('Select team/web')
        self.assertTrue(w.preview.isVisible())
        self.assertFalse(w.compose_deploy.isVisible())
        self.assertEqual(w.image_input.text(), 'docker.io/team/web')
        w.image_input.setText('docker.io/team/web:1.4')
        w.preview_service.setText('site')
        preview = w.preview.toPlainText()
        self.assertIn('docker.io/team/web:1.4', preview)
        self.assertIn('site', preview)
        w.copy_preview.click()
        self.assertEqual(self.app.clipboard().text(), preview)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'demo.yaml'
            with patch('dockmoid_app.window.QFileDialog.getSaveFileName', return_value=(str(target), '')):
                w.save_preview.click()
                self.assertEqual(target.read_text(), preview)
                w.image_input.setText('bad image: ${COMMAND}')
                self.assertFalse(w.copy_preview.isEnabled())
                self.assertFalse(w.save_preview.isEnabled())
                self.assertFalse(w.preview.toPlainText())
                w.image_input.setText('redis:7')
                w.save_preview.click()
                self.assertEqual(target.read_text(), preview)
                target.unlink()
                self.addCleanup(w.settings.remove, 'read_only')
                w.settings.setValue('read_only', True)
                w.apply_preferences()
                self.assertFalse(w.save_preview.isEnabled())
                w.save_compose_preview()
                self.assertFalse(target.exists())
        self.assertFalse(self.requests)

    def test_load_services_ignores_stale_files_and_revalidates_before_start(self):
        w = self.manager()
        w.show()
        w.show_page('Deploy')
        w.deploy_tabs.setCurrentIndex(2)
        w.compose_file.setText('/tmp/first.yaml')
        w.load_services.click()
        self.assertEqual(self.requests[-1][0][-2:], ['config', '--services'])
        w.compose_file.setText('/tmp/other.yaml')
        self.reply(-1, b'stale')
        self.assertFalse(w.compose_services.count())
        w.load_services.click()
        self.reply(-1, b'web\n--bad\napi\n')
        self.assertEqual(w.compose_services.count(), 2)
        w.compose_services.setCurrentIndex(1)
        w.compose_deploy.click()
        self.assertEqual(self.requests[-1][0][-2:], ['config', '--services'])
        with patch('dockmoid_app.window.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            self.reply(-1, b'web\napi\n')
        self.assertEqual(self.requests[-1][0][-3:], ['--no-deps', '--no-recreate', 'api'])

    def test_resource_search_related_links_and_removal_guards(self):
        w = self.manager()
        w.show()
        w.show_page('Resources')
        self.reply(-1, b'[{"Repository":"example/caddy","Tag":"latest","ID":"abc"}]')
        w.resource_table.selectRow(0)
        self.assertFalse(w.resource_remove.isEnabled())
        w.resource_search.setText('absent')
        self.assertFalse(w.resource_details.isVisible())
        w.resource_search.setText('CADDY')
        w.resource_table.selectRow(0)
        self.app.processEvents()
        next(b for b in w.resource_details.findChildren(QAbstractButton) if b.isVisible() and b.accessibleName() == 'Open container service-000').click()
        self.assertEqual(w.current_container['ID'], w.containers[0]['ID'])
        w.show_page('Resources')
        w.resource_kind.setCurrentIndex(2)
        self.reply(-1, b'[{"Name":"bridge"},{"Name":"host"},{"Name":"none"},{"Name":"podman"},{"Name":"media_net"}]')
        with patch('dockmoid_app.window.QMessageBox.question') as ask:
            for i in range(5):
                w.resource_table.selectRow(i)
                self.assertFalse(w.resource_remove.isEnabled())
                w.remove_resource()
            ask.assert_not_called()
        w.resource_kind.setCurrentIndex(1)
        self.reply(-1, b'[{"Name":"data"}]')
        w.resource_table.selectRow(0)
        def attach(*args):
            w._apply_container_rows([dict(w.containers[0], Mounts='data')])
            return QMessageBox.StandardButton.Yes
        with patch('dockmoid_app.window.QMessageBox.question', side_effect=attach) as ask:
            w.remove_resource()
            self.assertIn('permanent', ask.call_args.args[2].lower())
        self.assertFalse(any('rm' in argv for argv, _ in self.requests))

    def test_image_default_tag_and_podman_aliases_are_protected(self):
        w = self.manager()
        w._apply_container_rows([dict(w.containers[0], Image='nginx')])
        w.show_page('Resources')
        self.reply(-1, b'[{"Id":"aabb","Names":["docker.io/library/nginx:latest","other:stable"]}]')
        w.resource_table.selectRow(0)
        self.assertFalse(w.resource_remove.isEnabled())
        self.assertIn('In use', w.resource_status.text())
        w.resource_search.setText('nginx')
        w.refresh_resources()
        self.reply(-1, b'[{"Repository":"nginx","Tag":"latest","ID":"abc"},{"Repository":"web","Tag":"latest","ID":"def"}]')
        self.assertEqual(w.resource_model.rowCount(), 1)
        w.resource_table.selectRow(0)
        self.assertFalse(w.resource_remove.isEnabled())

    def test_missing_logs_are_explicit_and_activity_links_use_exact_id(self):
        w = self.manager()
        self.choose(w, 1)
        w.diagnose_selected()
        self.reply(-1, b'[{"State":{"Running":true}}]')
        self.reply(-1, state='failed', stderr=b'private evidence')
        report = w.doctor_text.toPlainText().lower()
        self.assertIn('logs unavailable', report)
        self.assertNotIn('private evidence', report)
        w.search.setText('missing')
        w.show_page('Activity')
        w.activity.setCurrentRow(0)
        QTest.keyClick(w.activity, Qt.Key.Key_Return)
        self.assertEqual(w.current_container['ID'], w.containers[1]['ID'])
        w.show_page('Activity')
        w.clear_activity.click()
        self.assertFalse(w.activity.count())
        self.assertTrue(w.activity_empty.isVisible())

    def test_search_uses_thread_pool(self):
        window = self.manager()
        window.hub_query.setText('alpine')
        with patch('PySide6.QtCore.QThreadPool.start') as start:
            window.search_hub()
            start.assert_called_once()

    def test_autostart_failure_is_nonfatal(self):
        with patch.object(MainWindow, '_write_autostart', side_effect=OSError('read only')):
            window = self.manager()
        self.assertIn('read only', window.activity.item(0).text())

    def test_export_contains_findings_without_raw_logs(self):
        window = self.manager()
        self.choose(window)
        window.diagnose_selected()
        self.reply(-1, b'[{"State":{"Status":"running"}}]')
        self.reply(-1, b'permission denied {"password":"example"} private-log-content')
        path = Path(self.config_dir.name) / 'report.txt'
        with patch('dockmoid_app.window.QFileDialog.getSaveFileName', return_value=(str(path), '')):
            window.export_report()
        report = path.read_text()
        self.assertIn('failure signal;', report)
        self.assertNotIn('private-log-content', report)
        self.assertNotIn('example', report)

    def test_simulated_inventory_is_grouped_and_searchable(self):
        window = MainWindow(simulate=1000)
        self.addCleanup(window.runner.cancel_all)
        self.cleanup_window(window)

        self.assertEqual(len(window.containers), 1000)
        window.show()
        self.assertTrue(any(b.accessibleName().startswith("Running (") for b in window.inventory.findChildren(QAbstractButton)))
        window.search.setText("service-009")
        self.choose(window, 9)
        self.assertFalse(any(b.isVisible() and b.accessibleName() == "service-100"
                             for b in window.inventory.findChildren(QAbstractButton)))

    def test_all_primary_flows_have_navigation_pages(self):
        window = MainWindow(simulate=0)
        self.addCleanup(window.runner.cancel_all)
        self.cleanup_window(window)

        self.assertEqual(tuple(window.nav_buttons), ("Containers", "Deploy", "Resources", "Doctor", "Activity"))
        window.show_page("Doctor")
        self.assertEqual(window.pages.currentIndex(), 3)


if __name__ == "__main__":
    unittest.main()
