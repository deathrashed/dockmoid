import unittest

from dockmoid_app.diagnostics import redact_report
from dockmoid_app.engine import Engine, action_command, available_actions, parse_containers, parse_records, resource_commands


class ContainerParsingTests(unittest.TestCase):
    def test_docker_inventory_exposes_only_compose_names_from_labels(self):
        row, = parse_containers(
            b'{"Labels":"com.docker.compose.project.config_files=a,b,com.docker.compose.project=shop,'
            b'com.docker.compose.service=api,token=private=value","Networks":"front,back",'
            b'"Mounts":"data","Status":"Up 5 seconds (health: starting)"}\n')

        self.assertEqual((row["Project"], row["Service"]), ("shop", "api"))
        self.assertEqual((row["Networks"], row["Mounts"], row["Health"]), ("front,back", "data", "starting"))
        self.assertNotIn("Labels", row)
        self.assertNotIn("private", str(row))

    def test_podman_inventory_normalizes_arrays_and_prefers_explicit_health(self):
        row, = parse_containers(
            b'[{"Labels":{"io.podman.compose.project":"shop","io.podman.compose.service":"db",'
            b'"token":"private"},"Networks":["front","back"],"Mounts":["data","logs"],'
            b'"HealthStatus":"healthy","Status":"Up (unhealthy)"}]')

        self.assertEqual((row["Project"], row["Service"]), ("shop", "db"))
        self.assertEqual((row["Networks"], row["Mounts"], row["Health"]), ("front, back", "data, logs", "healthy"))
        self.assertNotIn("private", str(row))

    def test_malformed_inventory_does_not_stringify_nested_data(self):
        row, = parse_containers(
            b'{"Labels":{"com.docker.compose.service":{"token":"private"}},"Mounts":null,'
            b'"Networks":[null,{"token":"private"}],"HealthStatus":{}}')

        self.assertEqual((row["Project"], row["Service"], row["Networks"], row["Mounts"]), ("", "", "", ""))
        self.assertEqual(row["Health"], "none")

    def test_docker_status_health_and_object_labels(self):
        row, = parse_containers(b'{"Status":"Up (unhealthy)","Labels":{"com.docker.compose.service":"worker"}}')
        self.assertEqual((row["Service"], row["Health"]), ("worker", "unhealthy"))

    def test_parses_docker_json_lines_and_groups_state_order(self):
        output = b'{"ID":"b","Names":"sleeping","Image":"busybox","State":"exited","Status":"Exited","Ports":""}\n{"ID":"a","Names":"web","Image":"nginx","State":"running","Status":"Up","Ports":"80/tcp"}\n'

        rows = parse_containers(output)

        self.assertEqual([row["Names"] for row in rows], ["web", "sleeping"])
        self.assertEqual(rows[0]["ID"], "a")
        self.assertEqual([row["Ports"] for row in rows], ["80/tcp", ""])

    def test_podman_ports_use_docker_display_format(self):
        row, = parse_containers(
            b'[{"Id":"abc","Names":["web"],"State":"running","Ports":['
            b'{"host_ip":"","host_port":8080,"container_port":80,"range":1,"protocol":"tcp"},'
            b'{"HostIP":"127.0.0.1","HostPort":5353,"ContainerPort":53,"Protocol":"udp"},'
            b'{"host_port":0,"container_port":443},"9000/tcp"]}]', engine="podman")

        self.assertEqual(row["Ports"],
                         "0.0.0.0:8080->80/tcp, 127.0.0.1:5353->53/udp, 443/tcp, 9000/tcp")

    def test_podman_port_ranges_and_protocols_are_unambiguous(self):
        row, = parse_containers(
            b'[{"Ports":[{"host_ip":"::1","host_port":8000,"container_port":80,"range":3,'
            b'"protocol":"tcp,udp"},{"container_port":65535,"range":2},'
            b'{"container_port":80,"host_port":65535,"range":2}]}]')

        self.assertEqual(row["Ports"], "[::1]:8000-8002->80-82/tcp, [::1]:8000-8002->80-82/udp")

    def test_missing_or_unusable_ports_leave_display_empty(self):
        for ports in (b'null', b'[]', b'{}', b'false', b'"  "', b'[null, {}, [], "", 42]'):
            with self.subTest(ports=ports):
                row, = parse_containers(b'[{"Ports":' + ports + b'}]')
                self.assertEqual(row["Ports"], "")

    def test_bad_port_entries_do_not_hide_valid_neighbors_or_leak_nested_values(self):
        row, = parse_containers(
            b'[{"Ports":[{"container_port":80},{"host_port":8080},'
            b'{"container_port":true},{"container_port":0},{"container_port":65536},'
            b'{"container_port":{"token":"private"}},{"container_port":80,"host_port":-1},'
            b'{"container_port":80,"host_port":8080,"host_ip":["private"]},'
            b'{"container_port":80,"protocol":{"token":"private"}},'
            b'{"container_port":53,"protocol":"udp"}]}]')

        self.assertEqual(row["Ports"], "80/tcp, 53/udp")

    def test_parses_podman_json_array(self):
        rows = parse_containers(b'[{"Id":"abc","Names":["web"],"Image":"nginx","State":"running","Status":"Up"}]')

        self.assertEqual(rows[0]["ID"], "abc")
        self.assertEqual(rows[0]["Names"], "web")
        self.assertEqual(rows[0]["Ports"], "")

    def test_configured_podman_container_is_created_and_startable(self):
        row, = parse_containers(b'[{"Id":"abc","Names":["web"],"State":"configured"}]')

        self.assertEqual(row["State"], "created")
        self.assertEqual(available_actions(row)["start"], (True, ""))


class ResourceParsingTests(unittest.TestCase):
    def test_podman_network_has_display_fields_and_removal_target(self):
        network, = parse_records(b'[{"name":"backend","id":"abcd1234","driver":"bridge"}]')

        self.assertEqual(network["Name"], "backend")
        self.assertEqual(network["Driver"], "bridge")
        self.assertEqual(resource_commands(Engine("podman"), "network", network["ID"]),
                         ["podman", "network", "rm", "abcd1234"])


class EngineCommandTests(unittest.TestCase):
    def test_dispatch_rejects_uri_passwords_without_echoing_credentials(self):
        uri = "ssh://user:private%40value@example.test:22/run/podman.sock"
        for engine in (Engine("podman", connection=uri), Engine("docker", context=uri)):
            with self.subTest(engine=engine.name):
                with self.assertRaises(ValueError) as error:
                    engine.argv(["ps"])
                self.assertNotIn("private", str(error.exception))

    def test_podman_selects_named_connections_and_socket_uris(self):
        for value, option in (("podman-home", "--connection"), ("unix:///run/podman.sock", "--url")):
            with self.subTest(value=value):
                self.assertEqual(Engine("podman", connection=value).argv(["ps"]),
                                 ["podman", option, value, "ps"])
        self.assertEqual(Engine("podman", connection="  ").argv(["ps"]), ["podman", "ps"])

    def test_remote_engine_options_are_argument_arrays(self):
        engine = Engine("podman", connection="ssh://user@example.test/run/podman/podman.sock")

        self.assertEqual(engine.argv(["ps", "-a"]), ["podman", "--url", "ssh://user@example.test/run/podman/podman.sock", "ps", "-a"])

    def test_action_availability_explains_disabled_actions(self):
        reasons = available_actions({"State": "exited"})
        busy_reasons = available_actions({"State": "exited"}, busy=True)

        self.assertTrue(reasons["start"][0])
        self.assertFalse(reasons["stop"][0])
        self.assertIn("not running", reasons["stop"][1])
        self.assertFalse(busy_reasons["restart"][0])
        self.assertIn("in progress", busy_reasons["restart"][1])

    def test_stopped_containers_can_only_start_when_idle(self):
        for output in (
            b'{"ID":"abc","Names":"web","State":"stopped"}\n',
            b'[{"Id":"abc","Names":["web"],"State":"stopped"}]',
        ):
            with self.subTest(output=output):
                row, = parse_containers(output)
                self.assertEqual(available_actions(row)["start"], (True, ""))
                self.assertEqual(available_actions(row, busy=True)["start"],
                                 (False, "Another operation is in progress"))

    def test_dead_containers_cannot_start_and_restart_loops_can_be_stopped(self):
        self.assertEqual(available_actions({"State": "dead"})["start"], (False, "Container is dead"))
        restarting = available_actions({"State": "restarting"})
        self.assertEqual(restarting["stop"], (True, ""))
        for action in ("start", "restart", "pause", "unpause", "kill"):
            self.assertFalse(restarting[action][0])
        self.assertFalse(available_actions({"State": "restarting"}, busy=True)["stop"][0])

    def test_resource_commands_keep_ids_as_separate_arguments(self):
        engine = Engine("docker")

        self.assertEqual(resource_commands(engine, "volume", "my-volume"), ["docker", "volume", "rm", "my-volume"])

    def test_mutating_command_rejects_option_like_container_identifiers(self):
        with self.assertRaises(ValueError):
            action_command(Engine("docker"), "stop", "--help")


class ReportRedactionTests(unittest.TestCase):
    def test_redacts_common_secret_values_before_export(self):
        report = redact_report("password: hunter2\nTOKEN=abc123\nAuthorization: Bearer secret-value")

        self.assertNotIn("hunter2", report)
        self.assertNotIn("abc123", report)
        self.assertNotIn("secret-value", report)
        self.assertIn("[REDACTED]", report)

    def test_redacts_complete_secrets_in_timestamped_logs(self):
        timestamp = "2026-12-19T23:27:41.123Z "
        for line, fragments in (
            ("DB_PASSWORD=dbpass ACCESS_TOKEN=access123", ("dbpass", "access123")),
            (r'{"password": "first, second\" last", "token":"json123"}', ("first", "second", "last", "json123")),
            ("'client_secret': 'quoted; tail'", ("quoted", "tail")),
            ("redis://:redispass@cache:6379/0", ("redispass",)),
            ("auth=Bearer abc123", ("abc123",)),
        ):
            with self.subTest(line=line):
                report = redact_report(timestamp + line + "\nhealthy")
                self.assertTrue(report.startswith(timestamp))
                self.assertTrue(report.endswith("\nhealthy"))
                for fragment in fragments:
                    self.assertNotIn(fragment, report)
                self.assertEqual(redact_report(report), report)

    def test_redacts_home_user_remote_hosts_and_non_loopback_ipv4(self):
        report = redact_report(
            "Error: open /home/riley/docker/app/compose.yaml: riley denied via "
            "ssh://riley@nas.local:22 at 192.168.1.20 and 127.0.0.1",
            home="/home/riley", user="riley",
        )

        self.assertEqual(report, "Error: open ~/docker/app/compose.yaml: <user> denied via ssh://<host>:22 at <ip> and 127.0.0.1")


if __name__ == "__main__":
    unittest.main()
