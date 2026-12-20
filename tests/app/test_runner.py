import sys
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEventLoop, QProcess, QTimer
from PySide6.QtWidgets import QApplication

from dockmoid_app.runner import CommandRunner


class CommandRunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["runner-test", "-platform", "offscreen"])

    def result_for(self, runner, argv, timeout_ms=1000, cancel_after=None):
        loop = QEventLoop()
        result = []

        def completed(value):
            result.append((value, command.process.state()))
            loop.quit()

        command = runner.run(argv, completed, timeout_ms=timeout_ms)
        if cancel_after is not None:
            QTimer.singleShot(cancel_after, runner.cancel_all)
        QTimer.singleShot(2500, loop.quit)
        loop.exec()
        self.assertEqual(len(result), 1)
        value, process_state = result[0]
        self.assertEqual(process_state, QProcess.ProcessState.NotRunning)
        return value

    def test_synchronous_start_failure_arrives_after_run_returns(self):
        class MissingProcess(QProcess):
            def start(self, program, arguments):
                self.errorOccurred.emit(QProcess.ProcessError.FailedToStart)

        runner = CommandRunner()
        results = []
        with patch("dockmoid_app.runner.QProcess", MissingProcess):
            command = runner.run(["missing-engine"], results.append)
            self.assertEqual(command.state, "running")
            self.assertEqual(results, [])
            self.app.processEvents()

        self.assertEqual([result.state for result in results], ["missing"])
        self.assertEqual(runner.active_count, 0)

    def test_arguments_are_passed_without_shell_interpretation(self):
        runner = CommandRunner()
        argument = "value; this is not a shell command"

        result = self.result_for(runner, [sys.executable, "-c", "import sys; print(sys.argv[1])", argument])

        self.assertEqual(result.state, "ok")
        self.assertEqual(result.stdout.decode().strip(), argument)

    @patch("dockmoid_app.runner.MAX_OUTPUT_BYTES", 4)
    def test_only_stdout_beyond_the_limit_marks_success_as_truncated(self):
        runner = CommandRunner()
        for output, state in [("1234", "ok"), ("12345", "truncated")]:
            with self.subTest(output=output):
                result = self.result_for(runner, [sys.executable, "-c", f"print('{output}', end='')"])
                self.assertEqual(result.stdout, b"1234")
                self.assertEqual(result.state, state)
                self.assertEqual(result.exit_code, 0)

    def test_timeout_completes_with_a_timeout_state(self):
        runner = CommandRunner()

        result = self.result_for(runner, [sys.executable, "-c", "import time; time.sleep(5)"], timeout_ms=80)

        self.assertEqual(result.state, "timeout")

    def test_cancellation_completes_once_and_stops_the_child(self):
        runner = CommandRunner()

        result = self.result_for(runner, [sys.executable, "-c", "import time; time.sleep(5)"], cancel_after=50)

        self.assertEqual(result.state, "cancelled")
        self.assertEqual(runner.active_count, 0)

    def test_shutdown_stops_every_running_child_before_returning(self):
        runner = CommandRunner()
        results = []
        command = runner.run([sys.executable, "-c", "import time; time.sleep(5)"], results.append)

        self.app.processEvents()
        self.assertTrue(command.process.waitForStarted(1000))
        queued = runner.run([sys.executable, "-c", "pass"], results.append)
        starts = []
        queued.process.started.connect(lambda: starts.append(True))

        self.assertTrue(runner.shutdown())

        self.assertEqual([result.state for result in results], ["cancelled", "cancelled"])
        self.assertEqual(command.process.state(), command.process.ProcessState.NotRunning)
        self.app.processEvents()
        self.assertEqual(queued.process.state(), QProcess.ProcessState.NotRunning)
        self.assertEqual(starts, [])
        self.assertEqual(runner.active_count, 0)


if __name__ == "__main__":
    unittest.main()
