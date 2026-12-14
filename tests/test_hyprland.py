# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import json
import os
import shutil
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from eyecursor.hyprland import Hyprland

SIGNATURE = 'testsig'


class FakeCompositor:
    """A threaded AF_UNIX server speaking the one-request-per-connection Hyprland protocol."""

    def __init__(self, root: Path, reply: bytes = b'ok', reply_size: int | None = None) -> None:
        directory = root / 'hypr' / SIGNATURE
        directory.mkdir(parents=True)
        self.path = directory / '.socket.sock'
        self.reply = reply
        self.reply_size = reply_size
        self.requests: list[str] = []
        self.silent = False
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(self.path))
        self.server.listen(4)
        self.server.settimeout(0.1)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self) -> None:
        while not self.stop.is_set():
            try:
                peer, _ = self.server.accept()
            except (TimeoutError, OSError):
                continue
            with peer:
                try:
                    peer.settimeout(0.2)
                    self.requests.append(peer.recv(65536).decode())
                    if self.silent:
                        self.stop.wait(0.4)
                    elif self.reply_size is not None:
                        peer.sendall(b'x' * self.reply_size)
                    else:
                        peer.sendall(self.reply)
                except OSError:
                    pass

    def close(self) -> None:
        self.stop.set()
        self.thread.join(timeout=2)
        self.server.close()


class HyprlandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix='hy-'))
        self.addCleanup(shutil.rmtree, self.root, True)
        environment = patch.dict(
            os.environ,
            {'XDG_RUNTIME_DIR': str(self.root), 'HYPRLAND_INSTANCE_SIGNATURE': SIGNATURE},
        )
        environment.start()
        self.addCleanup(environment.stop)
        self.compositor: FakeCompositor | None = None

    def serve(self, **options: object) -> FakeCompositor:
        self.compositor = FakeCompositor(self.root, **options)  # type: ignore[arg-type]
        self.addCleanup(self.compositor.close)
        return self.compositor

    def test_session_signature_is_required(self) -> None:
        with (
            patch.dict(os.environ, {'HYPRLAND_INSTANCE_SIGNATURE': ''}),
            self.assertRaisesRegex(RuntimeError, 'No Hyprland session'),
        ):
            Hyprland()
        with patch.dict(os.environ):
            os.environ.pop('HYPRLAND_INSTANCE_SIGNATURE')
            with self.assertRaises(RuntimeError):
                Hyprland()

    def test_socket_path_follows_the_runtime_directory(self) -> None:
        self.assertEqual(Hyprland().path, self.root / 'hypr' / SIGNATURE / '.socket.sock')

    def test_default_runtime_directory_uses_the_user_id(self) -> None:
        with patch.dict(os.environ):
            os.environ.pop('XDG_RUNTIME_DIR')
            self.assertEqual(
                Hyprland().path,
                Path(f'/run/user/{os.getuid()}') / 'hypr' / SIGNATURE / '.socket.sock',
            )

    def test_request_returns_the_reply_text(self) -> None:
        compositor = self.serve(reply='héllo'.encode())
        self.assertEqual(Hyprland().request('dispatch x'), 'héllo')
        self.assertEqual(compositor.requests, ['dispatch x'])

    def test_query_decodes_json_with_the_json_prefix(self) -> None:
        compositor = self.serve(reply=json.dumps({'address': '0x1', 'class': 'firefox'}).encode())
        self.assertEqual(Hyprland().query('activewindow')['class'], 'firefox')
        self.assertEqual(compositor.requests, ['j/activewindow'])

    def test_query_rejects_non_json(self) -> None:
        self.serve(reply=b'not json')
        with self.assertRaises(ValueError):
            Hyprland().query('monitors')

    def test_oversized_reply_is_refused(self) -> None:
        self.serve(reply_size=1048576 + 70000)
        with self.assertRaisesRegex(ValueError, 'too large'):
            Hyprland().request('j/clients')

    def test_silent_compositor_times_out_quickly(self) -> None:
        compositor = self.serve()
        compositor.silent = True
        with self.assertRaises(TimeoutError):
            Hyprland().request('j/monitors')

    def test_missing_socket_is_an_oserror(self) -> None:
        with self.assertRaises(OSError):
            Hyprland().request('j/monitors')

    def test_reset_submap_only_leaves_the_eyecursor_preview_submap(self) -> None:
        compositor = self.serve()
        Hyprland().reset_submap()
        (request,) = compositor.requests
        self.assertTrue(request.startswith('eval '))
        self.assertIn('hl.get_current_submap() == "eyecursor-preview"', request)
        self.assertIn('hl.dsp.submap("reset")', request)

    def test_scroll_page_direction_and_target_window(self) -> None:
        compositor = self.serve()
        client = Hyprland()
        window = {'class': 'Chromium-browser', 'address': '0xabc'}
        self.assertTrue(client.scroll_page(1, window))
        self.assertTrue(client.scroll_page(-1, window))
        self.assertTrue(client.scroll_page(0, {'class': 'FIREFOX', 'address': '0xdef'}))
        self.assertEqual(
            compositor.requests,
            [
                'dispatch sendshortcut ,Next,address:0xabc',
                'dispatch sendshortcut ,Prior,address:0xabc',
                'dispatch sendshortcut ,Prior,address:0xdef',
            ],
        )

    def test_scroll_page_ignores_other_applications_without_sending(self) -> None:
        compositor = self.serve()
        for window in ({'class': 'kitty', 'address': '0x1'}, {}):
            self.assertFalse(Hyprland().scroll_page(1, window))
        self.assertEqual(compositor.requests, [])

    def test_scroll_page_reports_a_rejected_dispatch(self) -> None:
        self.serve(reply=b'invalid dispatcher')
        self.assertFalse(Hyprland().scroll_page(1, {'class': 'firefox', 'address': '0x1'}))

    def test_move_truncates_to_integer_logical_coordinates(self) -> None:
        compositor = self.serve(reply=b'ok\n')
        self.assertTrue(Hyprland().move(12.9, 40.2))
        self.assertTrue(Hyprland().move(-3.7, 0))
        self.assertEqual(
            compositor.requests, ['dispatch movecursor 12 40', 'dispatch movecursor -3 0']
        )

    def test_move_is_false_when_the_compositor_refuses(self) -> None:
        self.serve(reply=b'err')
        self.assertFalse(Hyprland().move(1, 1))


if __name__ == '__main__':
    unittest.main()
