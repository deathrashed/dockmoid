import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QSettings

from dockmoid_app.compose import compose_config_command, compose_up_command, compose_update_command
from dockmoid_app.engine import Engine
from dockmoid_app.migration import map_widget_settings, read_widget_settings


class ComposeCommandTests(unittest.TestCase):
    def test_compose_commands_preserve_file_paths_as_single_arguments(self):
        engine = Engine("docker", context="home")
        path = "/tmp/project with spaces/compose.yaml"

        self.assertEqual(compose_config_command(engine, path, "web"), ["docker", "--context", "home", "compose", "-f", path, "--profile", "*", "config", "--services"])
        self.assertEqual(compose_up_command(engine, path, "web"), ["docker", "--context", "home", "compose", "-f", path, "up", "-d", "--no-deps", "--no-recreate", "web"])
        for build in (compose_up_command, compose_update_command):
            argv = build(engine, path, "web", project="staging")
            self.assertEqual(argv[6:9], ["--project-name", "staging", "up"])
            self.assertIn("--no-deps", argv)

    def test_compose_allows_long_and_underscored_services_but_not_options(self):
        for service in ('_worker', 'x' * 80, '.worker'):
            self.assertEqual(compose_update_command(Engine(), 'file.yaml', service)[-1], service)
        with self.assertRaises(ValueError):
            compose_config_command(Engine(), 'file.yaml', '--help')

    def test_compose_service_name_must_be_safe(self):
        with self.assertRaises(ValueError):
            compose_up_command(Engine("docker"), "/tmp/compose.yaml", "web; touch /tmp/pwned")


class WidgetSettingsMigrationTests(unittest.TestCase):
    def test_rejects_password_bearing_context_before_import(self):
        with self.assertRaises(ValueError) as error:
            map_widget_settings({"activeContext": " ssh://:private@example.test ", "updateInterval": "30"})
        self.assertNotIn("private", str(error.exception))

    def test_imports_supported_preferences_and_ignores_custom_commands(self):
        imported = map_widget_settings({
            "activeContext": "home",
            "updateInterval": "30",
            "defaultViewMode": "2",
            "customIcons": "nginx=server",
            "serviceIconDirectory": "/srv/icons",
            "listCommand": "touch /tmp/should-not-run",
        })

        self.assertEqual(imported["connection"], "home")
        self.assertEqual(imported["poll_seconds"], 30)
        self.assertEqual(imported["view_mode"], "groups")
        self.assertEqual(imported["custom_icons"], "nginx=server")
        self.assertNotIn("listCommand", imported)

    def test_imports_each_view_with_its_active_detail_level(self):
        for mode, view, detail in (("0", "list", 2), (1, "table", 0), ("2", "groups", 2), (3, "grid", 3)):
            with self.subTest(view=view):
                self.assertEqual(map_widget_settings({
                    "defaultViewMode": mode, "defaultDetailLevel": "2",
                    "defaultTableDetailLevel": "0", "defaultGridDetailLevel": 3,
                }), {"view_mode": view, "detail_level": detail})

    def test_ignores_invalid_views_and_detail_levels(self):
        for mode in ("-1", "4", "other"):
            with self.subTest(mode=mode):
                self.assertEqual(map_widget_settings({"defaultViewMode": mode, "activeContext": "home",
                                                      "defaultDetailLevel": mode}),
                                 {"connection": "home"})

    def test_imports_read_only_as_a_boolean(self):
        for value, expected in ((True, True), (False, False), ("true", True), ("False", False), ("1", True), (0, False)):
            with self.subTest(value=value):
                self.assertIs(map_widget_settings({"readOnly": value}).get("read_only"), expected)
        self.assertEqual(map_widget_settings({"readOnly": "invalid"}), {})

    def test_imports_general_detail_when_view_specific_setting_is_absent(self):
        self.assertEqual(map_widget_settings({"defaultViewMode": "3", "defaultDetailLevel": "0"}),
                         {"view_mode": "grid", "detail_level": 0})

    def test_imports_literal_plasma_groups_only_for_dockmoid(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "plasma-org.kde.plasma.desktop-appletsrc"
            path.write_text(
                "[Containments][4][Applets][7]\n"
                "plugin=com.github.deathrashed.dockmoid\n\n"
                "[Containments][4][Applets][7][Configuration][General]\n"
                "activeContext=home\nupdateInterval=30\nlistCommand=ignored\n\n"
                "[Containments][4][Applets][7][Configuration][commandConfigPage]\n"
                "engineCommand=podman\n\n"
                "[Containments][4][Applets][70]\nplugin=org.example.other\n"
                "[Containments][4][Applets][70][Configuration][General]\nactiveContext=wrong\n",
                encoding="utf-8",
            )

            self.assertEqual(read_widget_settings(path), {"engine": "podman", "connection": "home", "poll_seconds": 30})

    def test_decodes_multiline_icon_rules_and_preserves_literal_backslashes(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "appletsrc"
            path.write_text(
                "[Containments][4][Applets][7]\nplugin=com.github.deathrashed.dockmoid\n"
                "[Containments][4][Applets][7][Configuration][servicesConfigPage]\n"
                r"customIcons=web=server\ncache=drive\\name" "\n",
                encoding="utf-8",
            )

            self.assertEqual(read_widget_settings(path), {"custom_icons": "web=server\ncache=drive\\name"})

    def test_file_import_reads_only_the_dockmoid_applet_configuration(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "appletsrc"
            settings = QSettings(str(path), QSettings.Format.IniFormat)
            settings.setValue("Containments/4/Applets/7/plugin", "com.github.deathrashed.dockmoid")
            settings.setValue("Containments/4/Applets/7/Configuration/generalConfigPage/activeContext", "podman-home")
            settings.setValue("Containments/4/Applets/7/Configuration/commandConfigPage/engineCommand", "podman")
            settings.setValue("Containments/9/Applets/12/plugin", "org.example.other")
            settings.setValue("Containments/9/Applets/12/Configuration/generalConfigPage/activeContext", "wrong-context")
            settings.sync()

            imported = read_widget_settings(path)

        self.assertEqual(imported["engine"], "podman")
        self.assertEqual(imported["connection"], "podman-home")

    def test_rejects_ambiguous_import_instead_of_combining_two_applets(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "appletsrc"
            path.write_text(
                "[Containments][4][Applets][7]\nplugin=com.github.deathrashed.dockmoid\n"
                "[Containments][4][Applets][7][Configuration][General]\nengineCommand=podman\n"
                "[Containments][9][Applets][7]\nplugin=com.github.deathrashed.dockmoid\n"
                "[Containments][9][Applets][7][Configuration][General]\nactiveContext=docker-home\n",
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "Multiple Dockmoid applets"):
                read_widget_settings(path)

    def test_file_import_ignores_unrelated_applet_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "appletsrc"
            settings = QSettings(str(path), QSettings.Format.IniFormat)
            settings.setValue("Containments/9/Applets/12/plugin", "org.example.other")
            settings.setValue("Containments/9/Applets/12/Configuration/generalConfigPage/activeContext", "wrong-context")
            settings.sync()

            self.assertEqual(read_widget_settings(path), {})


if __name__ == "__main__":
    unittest.main()
