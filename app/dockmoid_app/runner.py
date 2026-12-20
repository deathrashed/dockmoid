from dataclasses import dataclass

from PySide6.QtCore import QObject, QProcess, QTimer, Signal


MAX_OUTPUT_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class CommandResult:
    argv: tuple[str, ...]
    state: str
    exit_code: int | None
    stdout: bytes
    stderr: bytes


class Command(QObject):
    completed = Signal(object)

    def __init__(self, argv, timeout_ms, parent=None):
        super().__init__(parent)
        self.argv = tuple(str(arg) for arg in argv)
        self.state = "running"
        self._cancel_reason = None
        self.stdout = bytearray()
        self._stdout_truncated = False
        self.stderr = bytearray()
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._read_stdout)
        self.process.readyReadStandardError.connect(self._read_stderr)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._error)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(lambda: self.cancel("timeout"))
        self.timeout.setInterval(timeout_ms)
        QTimer.singleShot(0, self._start)

    def _start(self):
        if self.state != "running":
            return
        self.timeout.start()
        self.process.start(self.argv[0], list(self.argv[1:]))

    def _append(self, destination, incoming):
        remaining = MAX_OUTPUT_BYTES - len(destination)
        if destination is self.stdout and len(incoming) > remaining:
            self._stdout_truncated = True
        if remaining > 0:
            destination.extend(incoming[:remaining])

    def _read_stdout(self):
        self._append(self.stdout, self.process.readAllStandardOutput().data())

    def _read_stderr(self):
        self._append(self.stderr, self.process.readAllStandardError().data())

    def _complete(self, state, exit_code=None):
        if self.state != "running":
            return
        self._read_stdout()
        self._read_stderr()
        if self._cancel_reason is not None:
            state = self._cancel_reason
            exit_code = None
        elif state == "ok" and self._stdout_truncated:
            state = "truncated"
        self.state = state
        self.timeout.stop()
        self.completed.emit(CommandResult(self.argv, state, exit_code, bytes(self.stdout), bytes(self.stderr)))

    def _finished(self, code, _status):
        self._complete("ok" if code == 0 else "failed", code)

    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._complete("missing")

    def cancel(self, state="cancelled"):
        if self.state != "running" or self._cancel_reason is not None:
            return
        if self.process.state() == QProcess.ProcessState.NotRunning:
            self._complete(state)
            return
        self._cancel_reason = state
        self.timeout.stop()
        self.process.terminate()
        QTimer.singleShot(1000, self.process.kill)


class CommandRunner(QObject):
    command_finished = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._commands = set()
        self._callbacks = {}

    @property
    def active_count(self):
        return len(self._commands)

    def run(self, argv, callback=None, timeout_ms=20000):
        if not argv:
            raise ValueError("Command argument array must not be empty")
        command = Command(argv, timeout_ms, self)
        self._commands.add(command)
        if callback:
            self._callbacks[command] = callback
        command.completed.connect(self._on_completed)
        return command

    def _on_completed(self, result):
        command = self.sender()
        self._commands.discard(command)
        callback = self._callbacks.pop(command, None)
        self.command_finished.emit(result)
        if callback:
            callback(result)
        command.deleteLater()

    def cancel_all(self):
        for command in tuple(self._commands):
            command.cancel()

    def shutdown(self):
        commands = tuple(self._commands)
        for command in commands:
            command.cancel()
        for command in commands:
            process = command.process
            if process.state() == QProcess.ProcessState.NotRunning:
                continue
            if not process.waitForFinished(250):
                process.kill()
                process.waitForFinished(250)
        return all(command.process.state() == QProcess.ProcessState.NotRunning for command in commands)
