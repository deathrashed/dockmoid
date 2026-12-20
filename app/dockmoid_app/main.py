import argparse
import os
import sys
from pathlib import Path

from PySide6.QtCore import QDir, QLockFile, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from . import __version__
from .artwork import brand_icon
from .desktop import DESKTOP_ID, desktop_entry
from .window import MainWindow


def _instance_name(suffix=""):
    return f"dockmoid-{os.getuid()}{os.environ.get('DOCKMOID_INSTANCE', '')}{suffix}"


def _forward(name, command):
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(250):
        if socket.error() in (QLocalSocket.LocalSocketError.ServerNotFoundError,
                              QLocalSocket.LocalSocketError.ConnectionRefusedError):
            return None
        return False
    request = command.encode("ascii")
    if socket.write(request) != len(request):
        return False
    socket.flush()
    return socket.waitForReadyRead(1000) and bytes(socket.readAll()) == b"1"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dockmoid")
    parser.add_argument("--version", action="version", version=f"Dockmoid {__version__}")
    parser.add_argument("--simulate", type=int, help="show a simulated container inventory")
    parser.add_argument("--hidden", action="store_true", help="start hidden when a tray is available")
    parser.add_argument("--theme", choices=("system", "light", "dark"))
    parser.add_argument("--print-desktop-entry", action="store_true",
                        help="print a dockmoid.desktop launcher for this installation or checkout")
    parser.add_argument("--smoke", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.print_desktop_entry:
        print(desktop_entry(), end="")
        return 0
    if args.simulate is not None and args.simulate < 0:
        parser.error("--simulate must be zero or greater")

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Dockmoid")
    app.setOrganizationName("Dockmoid")
    app.setDesktopFileName(DESKTOP_ID)
    app.setWindowIcon(brand_icon())
    app.setQuitOnLastWindowClosed(False)
    suffix = ""
    if args.smoke:
        suffix = f".smoke-{os.getpid()}"
    elif args.simulate is not None:
        suffix = f".simulate-{args.simulate}"
    name = _instance_name(suffix)
    endpoint = Path(QDir.tempPath()) / name
    lock = QLockFile(f"{endpoint}.lock")
    lock.setStaleLockTime(0)
    owner = lock.tryLock(100)
    delivered = _forward(name, "show")
    if delivered:
        return 0
    if delivered is False or not owner:
        print("Dockmoid did not acknowledge the request.", file=sys.stderr)
        return 1

    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if endpoint.is_socket():
        QLocalServer.removeServer(name)
    if not server.listen(name):
        print(f"Could not create the Dockmoid single-instance socket: {server.errorString()}", file=sys.stderr)
        return 1
    try:
        return _run_window(app, server, args)
    finally:
        server.close()
        lock.unlock()


def _run_window(app, server, args):
    window = MainWindow(simulate=4 if args.smoke else args.simulate, theme_override=args.theme)
    if not (window.tray.isVisible() and (args.hidden or window.start_minimized)):
        window.show_window()

    def accept_connections():
        while server.hasPendingConnections():
            connection = server.nextPendingConnection()
            connection.disconnected.connect(connection.deleteLater)
            connection.readyRead.connect(lambda socket=connection: handle_message(socket))
            if connection.bytesAvailable():
                handle_message(connection)

    def handle_message(connection):
        message = bytes(connection.readAll()).decode("ascii", errors="ignore").strip()
        if message == "quick":
            window.show_quick_popup()
        else:
            window.show_window()
        connection.write(b"1")
        connection.disconnectFromServer()

    server.newConnection.connect(accept_connections)
    app.aboutToQuit.connect(server.close)
    app.aboutToQuit.connect(window.runner.cancel_all)
    if args.smoke:
        QTimer.singleShot(500, window.quit)
    return app.exec()
