"""Private, bounded, versioned local IPC between Qt, the desktop helper, and switches.

Every client failure is isolated to that client: a malformed, oversized, idle, or hostile peer is
dropped and the server keeps serving. The server stops only through :meth:`Bridge.close`.
"""

import contextlib
import json
import os
import queue
import selectors
import socket
import stat
import struct
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from eyecursor import paths

PROTOCOL = 1
MAX_PACKET = 262144
MAX_CLIENTS = 8
MAX_SOCKET_PATH = 107  # sun_path is 108 bytes on Linux, including the terminating NUL.
IDLE_TIMEOUT = 2.0  # Seconds a client may stay silent, or leave a line unfinished.
ACK_TIMEOUT = 1.0  # Seconds a command client waits for the server's acknowledgement.
OUTGOING_LIMIT = 64
# Commands a switch or the helper may send; everything else is rejected at the bridge.
COMMANDS = (
    'begin',
    'end',
    'cancel',
    'next',
    'previous',
    'up',
    'down',
    'pause',
    'settings',
    'start',
    'camera',
    'calibrate',
    'quit',
)
# Idempotent or short-lived messages: the newest supersedes an older queued one.
STALE_KINDS = frozenset({'preview', 'baseline_move'})
DEFAULT_SOCKET = paths.socket_path()

Message = dict[str, Any]


def packet(message: Message) -> bytes:
    """Encode one newline-terminated, versioned JSON message, bounded by MAX_PACKET."""
    data = json.dumps(dict(message, version=PROTOCOL), allow_nan=False).encode() + b'\n'
    if len(data) > MAX_PACKET:
        raise ValueError('Message too large')
    return data


def check_socket_path(path: str | os.PathLike[str]) -> None:
    """Raise ValueError when ``path`` cannot fit in a Unix socket address."""
    length = len(os.fsencode(path))
    if length > MAX_SOCKET_PATH:
        raise ValueError(
            f'Socket path is {length} bytes; Unix sockets allow {MAX_SOCKET_PATH}. '
            'Use a shorter XDG_RUNTIME_DIR or --socket path.'
        )


class _Reject(Exception):
    """A protocol violation: nack a command client with this reason, then drop it."""


class _Client:
    """Per-connection state; a plain class keeps ``eyecursor-ctl`` startup light."""

    __slots__ = ('buffer', 'helper', 'last_message', 'partial_since', 'sock')

    def __init__(self, sock: socket.socket, now: float) -> None:
        self.sock = sock
        self.last_message = now
        self.buffer = bytearray()
        self.partial_since: float | None = None
        self.helper = False


class Bridge:
    """Unix-socket server. ``incoming`` receives decoded messages; ``send`` feeds the helper."""

    def __init__(
        self,
        path: str | os.PathLike[str] = DEFAULT_SOCKET,
        idle_timeout: float = IDLE_TIMEOUT,
    ) -> None:
        self.path = Path(path)
        self.idle_timeout = idle_timeout
        self.incoming: queue.Queue[Message] = queue.Queue(maxsize=128)
        self.outgoing: deque[tuple[str, bytes]] = deque()
        self.stop_event = threading.Event()
        self.connected = False
        self.thread: threading.Thread | None = None
        self.server: socket.socket | None = None
        self._out_lock = threading.Lock()
        self._selector: selectors.BaseSelector | None = None
        self._clients: dict[socket.socket, _Client] = {}
        self._helper: _Client | None = None

    def start(self) -> None:
        """Bind the private socket and serve on a daemon thread."""
        check_socket_path(self.path)
        paths.ensure_private_dir(self.path.parent)
        try:
            mode = self.path.lstat().st_mode
        except FileNotFoundError:
            mode = None
        if mode is not None:
            if not stat.S_ISSOCK(mode):
                raise ValueError('Control path exists and is not a socket')
            with socket.socket(socket.AF_UNIX) as probe:
                try:
                    probe.connect(str(self.path))
                except (ConnectionRefusedError, FileNotFoundError):
                    self.path.unlink(missing_ok=True)
                else:
                    raise RuntimeError('Eyecursor is already running')
        server = socket.socket(socket.AF_UNIX)
        try:
            server.bind(str(self.path))
            os.chmod(self.path, 0o600)
            server.listen(MAX_CLIENTS)
            server.setblocking(False)
        except OSError:
            server.close()
            self.path.unlink(missing_ok=True)
            raise
        self.server = server
        self.thread = threading.Thread(target=self._run, name='eyecursor-ipc', daemon=True)
        self.thread.start()

    def send(self, message: Message) -> bool:
        """Queue a message for the helper; False when it was not queued (never replayed later)."""
        if not self.connected:
            return False
        kind = str(message.get('kind', ''))
        data = packet(message)
        with self._out_lock:
            if len(self.outgoing) >= OUTGOING_LIMIT:
                stale = next((i for i, (k, _) in enumerate(self.outgoing) if k in STALE_KINDS), -1)
                if stale >= 0:
                    del self.outgoing[stale]  # The newer snapshot supersedes the oldest one.
                else:
                    return False
            self.outgoing.append((kind, data))
        return True

    def _post(self, message: Message, force: bool = False) -> bool:
        """Queue a message for the application; never stops the bridge, drops on overflow."""
        try:
            self.incoming.put_nowait(message)
        except queue.Full:
            if not force:
                return False
            with contextlib.suppress(queue.Empty, queue.Full):
                self.incoming.get_nowait()
                self.incoming.put_nowait(message)
        return True

    def _clear_outgoing(self) -> None:
        with self._out_lock:
            self.outgoing.clear()

    def _run(self) -> None:
        server = self.server
        if server is None:
            return
        selector = self._selector = selectors.DefaultSelector()
        selector.register(server, selectors.EVENT_READ)
        try:
            while not self.stop_event.is_set():
                try:
                    self._cycle(selector, server)
                except Exception:
                    import logging  # Deferred: only the failure path needs it.

                    logging.getLogger(__name__).exception('Unexpected IPC error; continuing')
                    self.stop_event.wait(0.02)
        finally:
            for client in list(self._clients.values()):
                self._drop(client)
            selector.close()
            server.close()
            self.path.unlink(missing_ok=True)

    def _cycle(self, selector: selectors.BaseSelector, server: socket.socket) -> None:
        for key, _ in selector.select(0.02):
            sock = key.fileobj
            if sock is server:
                self._accept(server, selector)
            elif isinstance(sock, socket.socket) and sock in self._clients:
                self._service(self._clients[sock])
        now = time.monotonic()
        for client in list(self._clients.values()):
            partial = client.partial_since is not None and now - client.partial_since > (
                self.idle_timeout
            )
            idle = not client.helper and now - client.last_message > self.idle_timeout
            if (partial or idle) and client.sock in self._clients:
                self._drop(client)
        # Packets for a disconnected helper are discarded, never replayed after a reconnect.
        while not self.stop_event.is_set():
            with self._out_lock:
                if not self.outgoing:
                    break
                _, outgoing = self.outgoing.popleft()
            helper = self._helper
            if helper is not None:
                try:
                    helper.sock.sendall(outgoing)
                except OSError:
                    self._drop(helper)

    def _accept(self, server: socket.socket, selector: selectors.BaseSelector) -> None:
        try:
            peer, _ = server.accept()
        except OSError:
            return  # Aborted handshake or descriptor exhaustion must not end the server.
        try:
            _, uid, _ = struct.unpack(
                '3i', peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            )
            if uid != os.getuid() or len(self._clients) >= MAX_CLIENTS:
                peer.close()
                return
            peer.setblocking(False)
            self._clients[peer] = _Client(peer, time.monotonic())
            selector.register(peer, selectors.EVENT_READ)
        except OSError:
            self._clients.pop(peer, None)
            peer.close()

    def _service(self, client: _Client) -> None:
        try:
            self._read(client)
        except _Reject as exc:
            if not client.helper:
                with contextlib.suppress(OSError):
                    self._ack(client, False, str(exc))
            self._drop(client)
        except Exception:  # One hostile or broken peer must never reach the server loop.
            self._drop(client)

    def _read(self, client: _Client) -> None:
        try:
            data = client.sock.recv(65536)
        except BlockingIOError:
            return
        if not data:
            self._drop(client)
            return
        client.buffer.extend(data)
        *lines, rest = bytes(client.buffer).split(b'\n')
        client.buffer[:] = rest
        if len(rest) > MAX_PACKET or any(len(line) > MAX_PACKET for line in lines):
            raise _Reject('Message too large')
        if not rest:
            client.partial_since = None
        elif lines or client.partial_since is None:
            client.partial_since = time.monotonic()
        for raw in lines:
            self._handle(client, raw)

    def _handle(self, client: _Client, raw: bytes) -> None:
        message = json.loads(raw)
        if not isinstance(message, dict) or message.get('version') != PROTOCOL:
            raise _Reject('Protocol mismatch')
        client.last_message = time.monotonic()
        kind = message.get('kind')
        if kind == 'hello' and message.get('role') == 'desktop':
            if client is self._helper:
                return
            if self._helper is not None:
                raise _Reject('Desktop helper already connected')
            self._clear_outgoing()
            self._helper, client.helper = client, True
            self.connected = True
        elif kind == 'command':
            name = message.get('name')
            valid = isinstance(name, str) and name in COMMANDS
            posted = valid and self._post(message)
            if not client.helper:
                reason = None if posted else ('Busy' if valid else f'Unknown command: {name!r:.40}')
                self._ack(client, posted, reason)
        elif client.helper:
            self._post(message)
        else:
            raise _Reject('Unsupported peer message')

    def _ack(self, client: _Client, ok: bool, reason: str | None = None) -> None:
        reply: Message = {'kind': 'ack', 'ok': ok}
        if reason:
            reply['reason'] = reason
        data = packet(reply)
        if client.sock.send(data) != len(data):
            raise OSError('Client is not reading acknowledgements')

    def _drop(self, client: _Client) -> None:
        if client is self._helper:
            self._helper = None
            self.connected = False
            self._clear_outgoing()
            self._post({'kind': 'disconnected'}, force=True)
        if self._selector is not None:
            with contextlib.suppress(KeyError, ValueError):
                self._selector.unregister(client.sock)
        self._clients.pop(client.sock, None)
        client.sock.close()

    def close(self) -> None:
        """Stop serving, close every client, and remove the socket file."""
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=2)


class CommandRejected(RuntimeError):
    """The bridge answered a command with a negative acknowledgement."""


def command(
    name: str,
    path: str | os.PathLike[str] = DEFAULT_SOCKET,
    ack_timeout: float = ACK_TIMEOUT,
    **values: Any,
) -> Message:
    """Send one command and wait for its acknowledgement.

    Returns the ack on success. Raises ``CommandRejected`` on a nack, ``OSError`` (including
    ``TimeoutError``) when the bridge is unreachable or silent, and ``ValueError`` for a bad reply.
    """
    check_socket_path(path)
    data = packet({'kind': 'command', 'name': name, **values})
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(0.3)
        client.connect(str(path))
        client.sendall(data)
        deadline = time.monotonic() + ack_timeout
        reply = b''
        while b'\n' not in reply:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f'No acknowledgement within {ack_timeout:g} s')
            client.settimeout(remaining)
            try:
                block = client.recv(4096)
            except TimeoutError:
                raise TimeoutError(f'No acknowledgement within {ack_timeout:g} s') from None
            if not block:
                raise ConnectionError('Connection closed without an acknowledgement')
            reply += block
            if len(reply) > MAX_PACKET:
                raise ValueError('Acknowledgement too large')
    try:
        ack = json.loads(reply.partition(b'\n')[0])
    except (ValueError, RecursionError):
        raise ValueError('Malformed acknowledgement') from None
    if (
        not isinstance(ack, dict)
        or ack.get('kind') != 'ack'
        or ack.get('version') != PROTOCOL
        or not isinstance(ack.get('ok'), bool)
    ):
        raise ValueError('Unexpected reply from the bridge')
    if not ack['ok']:
        raise CommandRejected(str(ack.get('reason') or 'rejected'))
    return ack


class MemoryBridge:
    """Local playground/check transport; does not connect to desktop services."""

    def __init__(self) -> None:
        self.incoming: queue.Queue[Message] = queue.Queue(maxsize=128)
        self.outgoing: queue.Queue[Message] = queue.Queue(maxsize=64)
        self.connected = False

    def start(self) -> None:
        """No-op; there is nothing to bind."""

    def send(self, message: Message) -> bool:
        """Queue a message; a full queue disconnects the playground transport."""
        if not self.connected:
            return False
        try:
            self.outgoing.put_nowait(json.loads(packet(message)))
            return True
        except queue.Full:
            self.connected = False
            return False

    def close(self) -> None:
        """Disconnect."""
        self.connected = False
