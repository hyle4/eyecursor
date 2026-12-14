# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import contextlib
import io
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from eyecursor import ctl
from eyecursor.bridge import Bridge, packet

SRC = str(Path(__file__).resolve().parents[1] / 'src')


class FakeServer:
    """One-shot server that reads a command line and then runs ``reply``."""

    def __init__(self, path: Path, reply: Callable[[socket.socket], None]) -> None:
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(path))
        self.server.listen(1)
        self.reply = reply
        self.received = b''
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self) -> None:
        client, _ = self.server.accept()
        with client:
            client.settimeout(2)
            self.received = client.recv(4096)
            with contextlib.suppress(OSError):
                self.reply(client)

    def close(self) -> None:
        self.server.close()
        self.thread.join(timeout=3)


class CtlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'control.sock'

    def run_ctl(self, *args: str) -> tuple[int, str]:
        errors = io.StringIO()
        with redirect_stderr(errors):
            code = ctl.main([*args, '--socket', str(self.path)])
        return code, errors.getvalue()

    def test_success_exits_zero_only_after_ack(self) -> None:
        bridge = Bridge(self.path)
        bridge.start()
        self.addCleanup(bridge.close)
        code, errors = self.run_ctl('begin')
        self.assertEqual((code, errors), (0, ''))
        self.assertEqual(bridge.incoming.get(timeout=1)['name'], 'begin')

    def test_nothing_listening_exits_nonzero_with_message(self) -> None:
        code, errors = self.run_ctl('begin')
        self.assertEqual(code, 1)
        self.assertIn('Eyecursor unavailable', errors)
        self.assertIn('not running', errors)

    def test_nack_exits_nonzero_with_reason(self) -> None:
        def nack(client: socket.socket) -> None:
            client.sendall(packet({'kind': 'ack', 'ok': False, 'reason': 'Busy'}))

        server = FakeServer(self.path, nack)
        self.addCleanup(server.close)
        code, errors = self.run_ctl('end')
        self.assertEqual(code, 1)
        self.assertIn("rejected 'end': Busy", errors)

    def test_missing_ack_times_out_nonzero(self) -> None:
        server = FakeServer(self.path, lambda client: time.sleep(1.6))
        self.addCleanup(server.close)
        started = time.monotonic()
        code, errors = self.run_ctl('begin')
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual(code, 1)
        self.assertIn('No acknowledgement', errors)

    def test_connection_closed_without_ack_is_failure(self) -> None:
        server = FakeServer(self.path, lambda client: None)
        self.addCleanup(server.close)
        code, errors = self.run_ctl('begin')
        self.assertEqual(code, 1)
        self.assertIn('without an acknowledgement', errors)

    @staticmethod
    def sender(reply: bytes) -> Callable[[socket.socket], None]:
        def send(client: socket.socket) -> None:
            client.sendall(reply)

        return send

    def test_garbage_reply_is_failure(self) -> None:
        for reply in (b'nonsense\n', b'[1]\n', b'{"kind":"ack","ok":"yes","version":1}\n'):
            with self.subTest(reply=reply):
                self.path.unlink(missing_ok=True)
                server = FakeServer(self.path, self.sender(reply))
                code, errors = self.run_ctl('begin')
                server.close()
                self.assertEqual(code, 1)
                self.assertIn('Eyecursor unavailable', errors)

    def test_server_of_another_user_is_refused_before_anything_is_sent(self) -> None:
        server = FakeServer(
            self.path, lambda client: client.sendall(packet({'kind': 'ack', 'ok': True}))
        )
        self.addCleanup(server.close)
        with mock.patch('eyecursor.bridge.peer_uid', return_value=os.getuid() + 1):
            code, errors = self.run_ctl('quit')
        self.assertEqual(code, 1)
        self.assertIn('not to you', errors)
        server.server.close()
        server.thread.join(timeout=3)
        self.assertEqual(server.received, b'')

    def test_ack_with_non_integer_version_is_failure(self) -> None:
        for reply in (
            b'{"kind":"ack","ok":true,"version":true}\n',
            b'{"kind":"ack","ok":true,"version":1.0}\n',
        ):
            with self.subTest(reply=reply):
                self.path.unlink(missing_ok=True)
                server = FakeServer(self.path, self.sender(reply))
                code, _ = self.run_ctl('begin')
                server.close()
                self.assertEqual(code, 1)

    def test_unknown_command_is_a_usage_error(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            ctl.main(['shutdown', '--socket', str(self.path)])
        self.assertEqual(caught.exception.code, 2)

    def test_overlong_socket_path_fails_clearly(self) -> None:
        errors = io.StringIO()
        with redirect_stderr(errors):
            code = ctl.main(['begin', '--socket', '/tmp/' + 'x' * 150 + '/control.sock'])
        self.assertEqual(code, 1)
        self.assertIn('Socket path is', errors.getvalue())

    @staticmethod
    def restore_runtime_dir(old: str | None) -> None:
        if old is None:
            os.environ.pop('XDG_RUNTIME_DIR', None)
        else:
            os.environ['XDG_RUNTIME_DIR'] = old

    def test_default_socket_follows_runtime_directory(self) -> None:
        old = os.environ.get('XDG_RUNTIME_DIR')
        os.environ['XDG_RUNTIME_DIR'] = self.directory.name
        self.addCleanup(
            lambda: (
                os.environ.__setitem__('XDG_RUNTIME_DIR', old)
                if old is not None
                else os.environ.pop('XDG_RUNTIME_DIR', None)
            )
        )
        errors = io.StringIO()
        with redirect_stderr(errors):
            self.assertEqual(ctl.main(['begin']), 1)
        self.assertIn('Eyecursor unavailable', errors.getvalue())

    def test_entry_point_stays_standard_library_only(self) -> None:
        code = (
            'import sys, eyecursor.ctl; '
            "heavy = {'numpy', 'PySide6', 'cv2', 'mediapipe', 'sklearn'} & set(sys.modules); "
            'sys.exit(1 if heavy else 0)'
        )
        result = subprocess.run(
            [sys.executable, '-S', '-c', code],
            env={'PYTHONPATH': SRC, 'PATH': os.environ.get('PATH', '')},
            capture_output=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_command_line_exit_status(self) -> None:
        env = {'PYTHONPATH': SRC, 'PATH': os.environ.get('PATH', '')}
        argv = [sys.executable, '-S', '-m', 'eyecursor.ctl', 'begin', '--socket', str(self.path)]
        failed = subprocess.run(argv, env=env, capture_output=True, timeout=20, check=False)
        self.assertEqual(failed.returncode, 1)
        self.assertIn(b'Eyecursor unavailable', failed.stderr)
        bridge = Bridge(self.path)
        bridge.start()
        self.addCleanup(bridge.close)
        worked = subprocess.run(argv, env=env, capture_output=True, timeout=20, check=False)
        self.assertEqual(worked.returncode, 0, worked.stderr)


if __name__ == '__main__':
    unittest.main()
