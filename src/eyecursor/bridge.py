"""Private, bounded, versioned local IPC between Qt, the desktop helper, and switches."""

import json
import os
import queue
import selectors
import socket
import stat
import struct
import threading
from pathlib import Path

from eyecursor import paths

PROTOCOL = 1
MAX_PACKET = 262144
DEFAULT_SOCKET = paths.socket_path()


def packet(message):
    data = json.dumps(dict(message, version=PROTOCOL), allow_nan=False).encode() + b'\n'
    if len(data) > MAX_PACKET:
        raise ValueError('Message too large')
    return data


class Bridge:
    def __init__(self, path=DEFAULT_SOCKET):
        self.path = Path(path)
        self.incoming = queue.Queue(maxsize=128)
        self.outgoing = queue.Queue(maxsize=64)
        self.stop_event = threading.Event()
        self.connected = False
        self.thread = None
        self.server = None

    def start(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        info = self.path.parent.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('Socket directory must be owned by you and have mode 700')
        if self.path.exists():
            if not stat.S_ISSOCK(self.path.lstat().st_mode):
                raise ValueError('Control path exists and is not a socket')
            with socket.socket(socket.AF_UNIX) as probe:
                try:
                    probe.connect(str(self.path))
                except (ConnectionRefusedError, FileNotFoundError):
                    self.path.unlink(missing_ok=True)
                else:
                    raise RuntimeError('Eyecursor is already running')
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(self.path))
        os.chmod(self.path, 0o600)
        self.server.listen(8)
        self.server.setblocking(False)
        self.thread = threading.Thread(target=self._run, name='eyecursor-ipc', daemon=True)
        self.thread.start()

    def send(self, message):
        if not self.connected:
            return False
        try:
            self.outgoing.put_nowait(packet(message))
            return True
        except queue.Full:
            self.connected = False  # Fail closed: no command retry.
            self.stop_event.set()
            return False

    def _post(self, message):
        try:
            self.incoming.put_nowait(message)
        except queue.Full:
            self.connected = False
            self.stop_event.set()

    def _run(self):
        selector = selectors.DefaultSelector()
        selector.register(self.server, selectors.EVENT_READ)
        clients = {}
        helper = None

        def drop(client):
            nonlocal helper
            if client is helper:
                helper = None
                self.connected = False
                self._post({'kind': 'disconnected'})
            try:
                selector.unregister(client)
            except (KeyError, ValueError):
                pass
            clients.pop(client, None)
            client.close()

        try:
            while not self.stop_event.is_set():
                for key, _ in selector.select(0.02):
                    client = key.fileobj
                    if client is self.server:
                        peer, _ = self.server.accept()
                        _, uid, _ = struct.unpack(
                            '3i', peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                        )
                        if uid != os.getuid() or len(clients) >= 8:
                            peer.close()
                            continue
                        peer.setblocking(False)
                        clients[peer] = bytearray()
                        selector.register(peer, selectors.EVENT_READ)
                        continue
                    try:
                        data = client.recv(65536)
                        if not data:
                            drop(client)
                            continue
                        buffer = clients[client]
                        buffer.extend(data)
                        if len(buffer) > MAX_PACKET:
                            drop(client)
                            continue
                        while b'\n' in buffer:
                            raw, _, rest = buffer.partition(b'\n')
                            buffer[:] = rest
                            message = json.loads(raw)
                            if not isinstance(message, dict) or message.get('version') != PROTOCOL:
                                raise ValueError('Protocol mismatch')
                            if message.get('kind') == 'hello' and message.get('role') == 'desktop':
                                if helper is not None:
                                    raise ValueError('Desktop helper already connected')
                                helper = client
                                self.connected = True
                            elif client is helper or message.get('kind') == 'command':
                                self._post(message)
                            else:
                                raise ValueError('Unsupported peer message')
                    except (OSError, ValueError, TypeError):
                        drop(client)
                # All packets for a disconnected helper are discarded, never replayed after reconnect.
                while not self.outgoing.empty() and not self.stop_event.is_set():
                    outgoing = self.outgoing.get_nowait()
                    if helper is not None:
                        try:
                            helper.sendall(outgoing)
                        except OSError:
                            drop(helper)
        finally:
            for client in list(clients):
                drop(client)
            selector.close()
            self.server.close()
            self.path.unlink(missing_ok=True)

    def close(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=2)


def command(name, path=DEFAULT_SOCKET, **values):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(0.3)
        client.connect(str(path))
        client.sendall(packet({'kind': 'command', 'name': name, **values}))


class MemoryBridge:
    """Local playground/check transport; does not connect to desktop services."""

    def __init__(self):
        self.incoming = queue.Queue(maxsize=128)
        self.outgoing = queue.Queue(maxsize=64)
        self.connected = False

    def send(self, message):
        if not self.connected:
            return False
        try:
            self.outgoing.put_nowait(json.loads(packet(message)))
            return True
        except queue.Full:
            self.connected = False
            return False

    def close(self):
        self.connected = False
