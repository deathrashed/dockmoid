import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

from PySide6.QtCore import QLockFile


LAUNCH = """
import os
import sys
from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon, QGuiApplication
from dockmoid_app.artwork import BRAND_PATH
from dockmoid_app import main

class Window:
    def __init__(self, simulate=None, theme_override=None):
        if os.getenv('CHECK_IDENTITY'):
            icon = QGuiApplication.windowIcon().pixmap(64).toImage()
            expected = QIcon(str(BRAND_PATH)).pixmap(64).toImage()
            print(QGuiApplication.desktopFileName(), not icon.isNull() and icon == expected, flush=True)
        self.runner = self.tray = self
        self.start_minimized = os.environ['MINIMIZED'] == '1'
        print(simulate, theme_override, flush=True)
        QTimer.singleShot(0, lambda: print('ready', flush=True))

    def isVisible(self):
        return os.environ['TRAY'] == '1'

    def cancel_all(self):
        pass

    def show_window(self):
        print('show', flush=True)

    def show_quick_popup(self):
        print('quick', flush=True)

main.MainWindow = Window
sys.exit(main.main(sys.argv[1:]))
"""


class StartupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.instance = f'.test-{uuid4().hex}'
        self.endpoint = Path(directory.name) / f'dockmoid-{os.getuid()}{self.instance}'

    def launch(self, *args, tray=True, minimized=False, identity=False):
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', TMPDIR=str(self.endpoint.parent),
                   CHECK_IDENTITY='1' if identity else '',
                   DOCKMOID_INSTANCE=self.instance, TRAY=str(int(tray)), MINIMIZED=str(int(minimized)))
        process = subprocess.Popen([sys.executable, '-c', LAUNCH, *args], env=env,
                                   stdout=subprocess.PIPE, bufsize=0)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait, timeout=5)
        self.addCleanup(process.kill)
        return process

    def line(self, process):
        self.assertTrue(select.select([process.stdout], [], [], 5)[0], 'startup timed out')
        return process.stdout.readline().decode().strip()

    def test_application_identity_before_window_creation(self):
        self.assertEqual(self.line(self.launch(identity=True)), 'dockmoid True')

    def test_checkout_launcher_works_outside_the_repository(self):
        root = Path(__file__).resolve().parents[2]
        entry = subprocess.check_output([sys.executable, '-m', 'dockmoid_app', '--print-desktop-entry'],
                                        text=True, cwd=self.endpoint.parent,
                                        env=dict(os.environ, PYTHONPATH=str(root / 'app'))).splitlines()
        self.assertIn(f'Path={root}/app', entry)
        self.assertIn(f'Icon={root}/contents/icons/dockmoid.png', entry)
        self.assertIn(f'Exec="{sys.executable}" -m dockmoid_app', entry)

    def test_theme_reaches_constructor_and_normal_launch_shows_window(self):
        process = self.launch('--theme', 'system')
        self.assertEqual(self.line(process), 'None system')
        self.assertEqual(self.line(process), 'show')
        self.assertEqual(self.line(process), 'ready')

    def test_start_minimized_stays_hidden_with_tray(self):
        process = self.launch(minimized=True)
        self.assertEqual(self.line(process), 'None None')
        self.assertEqual(self.line(process), 'ready')

    def test_hidden_launch_without_tray_stays_accessible(self):
        process = self.launch('--hidden', tray=False, minimized=True)
        self.assertEqual(self.line(process), 'None None')
        self.assertEqual(self.line(process), 'show')

    def test_simulation_does_not_activate_live_inventory(self):
        live = self.launch()
        self.assertEqual(self.line(live), 'None None')
        simulation = self.launch('--simulate', '0')
        self.assertEqual(self.line(simulation), '0 None')

    def test_stale_recovery_keeps_lock_until_primary_exits(self):
        with socket.socket(socket.AF_UNIX) as stale:
            stale.bind(str(self.endpoint))
        primary = self.launch('--hidden')
        self.assertEqual(self.line(primary), 'None None')
        self.assertEqual(self.line(primary), 'ready')
        lock = QLockFile(str(self.endpoint) + '.lock')
        self.assertFalse(lock.tryLock(0))
        self.assertEqual(self.launch().wait(timeout=5), 0)
        self.assertEqual(self.line(primary), 'show')
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(5)
            client.connect(str(self.endpoint))
            client.sendall(b'quick')
            self.assertEqual(client.recv(1), b'1')
            self.assertEqual(self.line(primary), 'quick')
        primary.kill()
        primary.wait(timeout=5)
        self.assertTrue(lock.tryLock(0))
        lock.unlock()

    def test_non_owner_does_not_replace_stale_socket(self):
        with socket.socket(socket.AF_UNIX) as stale:
            stale.bind(str(self.endpoint))
        inode = self.endpoint.stat().st_ino
        lock = QLockFile(str(self.endpoint) + '.lock')
        self.assertTrue(lock.tryLock(0))
        self.addCleanup(lock.unlock)
        secondary = self.launch()
        self.assertEqual(self.line(secondary), '')
        self.assertEqual(secondary.wait(timeout=5), 1)
        self.assertEqual(self.endpoint.stat().st_ino, inode)

    def test_unacknowledged_request_fails_without_replacing_peer(self):
        with socket.socket(socket.AF_UNIX) as server:
            server.settimeout(5)
            server.bind(str(self.endpoint))
            server.listen()
            inode = self.endpoint.stat().st_ino
            secondary = self.launch()
            with server.accept()[0] as client:
                client.settimeout(5)
                self.assertEqual(client.recv(32), b'show')
            self.assertEqual(secondary.wait(timeout=5), 1)
            self.assertEqual(self.endpoint.stat().st_ino, inode)
