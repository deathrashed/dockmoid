from io import BytesIO
import unittest
from unittest.mock import Mock, patch

from dockmoid_app.hub import SearchTask


class HubSearchTests(unittest.TestCase):
    def search(self, response):
        task = SearchTask("nginx")
        replies = []
        task.signals.finished.connect(replies.append)
        with patch("dockmoid_app.hub.urlopen", return_value=BytesIO(response)):
            task.run()
        reply, = replies
        return reply

    def test_transport_and_decode_failures_return_search_errors(self):
        for body in (b'broken', b'\xff'):
            with self.subTest(body=body):
                self.assertIn("Invalid", self.search(body)[1])
        task = SearchTask("nginx")
        replies = []
        task.signals.finished.connect(replies.append)
        with patch("dockmoid_app.hub.urlopen", side_effect=TimeoutError("timed out")):
            task.run()
        self.assertEqual(replies, [([], "Docker Hub search unavailable: timed out")])

    def test_unexpected_worker_error_keeps_traceback_and_completes_search(self):
        with patch("dockmoid_app.hub.json.load", side_effect=RuntimeError("worker error")):
            with self.assertLogs("dockmoid_app.hub", level="ERROR") as logs:
                records, error = self.search(b'{}')
        self.assertEqual(records, [])
        self.assertIn("unexpected", error.lower())
        self.assertIsNotNone(logs.records[0].exc_info[2])

    def test_signal_failure_propagates_without_retry(self):
        task = SearchTask("nginx")
        task.signals = Mock()
        emit = task.signals.finished.emit
        emit.side_effect = RuntimeError("signal failed")
        with patch("dockmoid_app.hub.urlopen", return_value=BytesIO(b'{"results":[]}')):
            with self.assertRaisesRegex(RuntimeError, "signal failed"):
                task.run()
        emit.assert_called_once_with(([], ""))

    def test_valid_results_and_empty_search(self):
        self.assertEqual(self.search(b'{"results":[]}'), ([], ""))
        self.assertEqual(self.search(b'{"results":[{"repo_name":"nginx","is_official":true}]}'),
                         ([{"Name": "nginx", "Description": "", "Stars": "0", "Pulls": "", "Official": "Official"}], ""))

    def test_invalid_response_shape_is_distinct_from_an_outage(self):
        for body in (b'[]', b'{}', b'{"results":{}}', b'{"results":[null]}',
                     b'{"results":[{}]}', b'{"results":[{"repo_name":12}]}'):
            with self.subTest(body=body):
                records, error = self.search(body)
                self.assertEqual(records, [])
                self.assertIn("invalid", error.lower())
                self.assertNotIn("unavailable", error)
