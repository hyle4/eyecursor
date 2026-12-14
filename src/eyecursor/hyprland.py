# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Small Hyprland IPC client. No subprocess is started per gaze frame."""

import json
import os
import socket
from pathlib import Path
from typing import Any


class Hyprland:
    """Client for the compositor's request socket."""

    def __init__(self) -> None:
        signature = os.environ.get('HYPRLAND_INSTANCE_SIGNATURE', '')
        root = Path(os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}'))
        self.path = root / 'hypr' / signature / '.socket.sock'
        if not signature:
            raise RuntimeError('No Hyprland session found')

    def request(self, request: str) -> str:
        """Send one raw request; returns the reply text."""
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(0.15)
            client.connect(str(self.path))
            client.sendall(request.encode())
            chunks, size = [], 0
            while True:
                block = client.recv(65536)
                if not block:
                    break
                size += len(block)
                if size > 1048576:
                    raise ValueError('Compositor reply too large')
                chunks.append(block)
            return b''.join(chunks).decode()

    def query(self, name: str) -> Any:
        """Run a JSON query such as ``activewindow``."""
        return json.loads(self.request(f'j/{name}'))

    def reset_submap(self) -> None:
        """Leave the preview submap if (and only if) it is active."""
        # Only release our own input scope, preserving unrelated user submaps.
        self.request(
            'eval if hl.get_current_submap() == "eyecursor-preview" then '
            'hl.dispatch(hl.dsp.submap("reset")) end'
        )

    def scroll_page(self, direction: int, window: dict[str, Any]) -> bool:
        """Send Page Up/Down to a Chromium or Firefox window."""
        if (
            'chromium' not in window.get('class', '').lower()
            and 'firefox' not in window.get('class', '').lower()
        ):
            return False
        key = 'Next' if direction > 0 else 'Prior'
        # sendshortcut is the installed compositor IPC dispatcher (not shell syntax).
        return (
            self.request(f'dispatch sendshortcut ,{key},address:{window["address"]}').strip()
            == 'ok'
        )

    def move(self, x: float, y: float) -> bool:
        """Move the pointer to logical desktop coordinates."""
        return self.request(f'dispatch movecursor {int(x)} {int(y)}').strip() == 'ok'
