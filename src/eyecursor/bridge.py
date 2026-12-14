# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Private, bounded, versioned local IPC between Qt, the desktop helper, and switches.

Every client failure is isolated to that client: a malformed, oversized, idle, or hostile peer is
dropped and the server keeps serving. The server stops only through :meth:`Bridge.close`.

Command clients get exactly one command per connection: the server acks (or nacks) it and closes.
When all client slots are taken, the oldest command connection is evicted so the desktop helper
and ``eyecursor-ctl`` can always connect. Queued switch commands have a bounded share of the
incoming queue, with a per-name quota, so they cannot starve helper messages.

Residual risk: any process of the same user can still connect, send valid commands (``quit``,
``pause``, ...), keep the command share full by flooding every command name, or hold the
helper slot by saying hello first. Unix permissions cannot separate processes of one user; the
bridge only guarantees that it keeps serving and that the helper is never starved of queue space.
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
from collections import Counter, deque
from pathlib import Path
from typing import Any

from eyecursor import paths

PROTOCOL = 1
MAX_PACKET = 262144
MAX_CLIENTS = 8
BACKLOG = 64  # Pending connections; a burst must not make the helper's connect fail.
ACCEPT_BATCH = 32
MAX_SOCKET_PATH = 107  # sun_path is 108 bytes on Linux, including the terminating NUL.
IDLE_TIMEOUT = 2.0  # Seconds a client may stay silent, or leave a line unfinished.
ACK_TIMEOUT = 1.0  # Seconds a command client waits for the server's acknowledgement.
OUTGOING_LIMIT = 64
INCOMING_LIMIT = 128
COMMAND_SHARE = 32  # Queue slots switch commands may occupy; the rest is for the helper.
COMMAND_QUOTA = 4  # Slots one command name may occupy, so one flooded name cannot hide others.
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


def valid_version(value: object) -> bool:
    """True only for the integer protocol number (not True or 1.0)."""
    return type(value) is int and value == PROTOCOL


def peer_uid(sock: socket.socket) -> int:
    """The user id of the process at the other end of a connected Unix socket."""
    _, uid, _ = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    return int(uid)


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


class _Incoming(queue.Queue[Message]):
    """Bounded queue where switch commands hold a limited share, with a per-name quota."""

    def __init__(self, maxsize: int) -> None:
        super().__init__(maxsize)
        self._tracked: dict[int, str] = {}
        self._names: Counter[str] = Counter()

    def put_command(self, message: Message, name: str) -> bool:
        """Queue a switch command unless the command share or its name quota is used up."""
        with self.mutex:
            if (
                self._qsize() >= self.maxsize
                or len(self._tracked) >= COMMAND_SHARE
                or self._names[name] >= COMMAND_QUOTA
            ):
                return False
            self._tracked[id(message)] = name
            self._names[name] += 1
            self._put(message)
            self.unfinished_tasks += 1
            self.not_empty.notify()
        return True

    def _get(self) -> Message:
        message = super()._get()
        name = self._tracked.pop(id(message), None)
        if name is not None:
            self._names[name] -= 1
        return message


class _Client:
    """Per-connection state; a plain class keeps ``eyecursor-ctl`` startup light."""

    __slots__ = ('born', 'buffer', 'helper', 'last_message', 'partial_since', 'sock')

    def __init__(self, sock: socket.socket, now: float) -> None:
        self.sock = sock
        self.born = now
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
        self.incoming: _Incoming = _Incoming(INCOMING_LIMIT)
        self.outgoing: deque[tuple[str, bytes]] = deque()
        self.stop_event = threading.Event()
        self.connected = False
        self.thread: threading.Thread | None = None
        self.server: socket.socket | None = None
        self._out_lock = threading.Lock()
        self._selector: selectors.BaseSelector | None = None
        self._clients: dict[socket.socket, _Client] = {}
        self._helper: _Client | None = None
        self._inode: int | None = None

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
        except OSError:
            server.close()
            raise  # The path belongs to someone else; never remove it.
        self._inode = self.path.lstat().st_ino
        try:
            os.chmod(self.path, 0o600)
            server.listen(BACKLOG)
            server.setblocking(False)
        except OSError:
            server.close()
            self._unlink_own()
            raise
        self.server = server
        self.thread = threading.Thread(target=self._run, name='eyecursor-ipc', daemon=True)
        self.thread.start()

    def _unlink_own(self) -> None:
        """Remove the socket file only if it is still the one this process bound."""
        with contextlib.suppress(OSError):
            info = self.path.lstat()
            if stat.S_ISSOCK(info.st_mode) and info.st_ino == self._inode:
                self.path.unlink()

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
            self._unlink_own()

    def _cycle(self, selector: selectors.BaseSelector, server: socket.socket) -> None:
        for key, _ in selector.select(0.02):
            sock = key.fileobj
            if sock is server:
                for _ in range(ACCEPT_BATCH):
                    if not self._accept(server, selector):
                        break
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

    def _accept(self, server: socket.socket, selector: selectors.BaseSelector) -> bool:
        """Accept one connection; False when none is pending."""
        try:
            peer, _ = server.accept()
        except OSError:
            return False  # Nothing pending, an aborted handshake, or descriptor exhaustion.
        try:
            if peer_uid(peer) != os.getuid():
                peer.close()
                return True
            if len(self._clients) >= MAX_CLIENTS:
                # Evict the oldest command connection so the helper and switches always get in.
                victims = [c for c in self._clients.values() if not c.helper]
                if not victims:
                    peer.close()
                    return True
                self._drop(min(victims, key=lambda c: c.born))
            peer.setblocking(False)
            client = self._clients[peer] = _Client(peer, time.monotonic())
            selector.register(peer, selectors.EVENT_READ)
        except OSError:
            self._clients.pop(peer, None)
            peer.close()
            return True
        self._service(client)  # A command is usually already waiting; serve it before any eviction.
        return True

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
            if client.sock not in self._clients:
                return  # A command connection is closed after its single command.

    def _handle(self, client: _Client, raw: bytes) -> None:
        message = json.loads(raw)
        if not isinstance(message, dict) or not valid_version(message.get('version')):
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
            if client.helper:
                if valid:
                    self._post(message)
                return
            posted = valid and self.incoming.put_command(message, str(name))
            reason = None if posted else ('Busy' if valid else f'Unknown command: {name!r:.40}')
            try:
                self._ack(client, posted, reason)
            finally:
                self._drop(client)  # Exactly one command per connection.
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
        deadline = time.monotonic() + ack_timeout
        while True:
            client.settimeout(0.3)
            try:
                client.connect(str(path))
                break
            except BlockingIOError:  # The server's listen backlog is momentarily full.
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.005)
        owner = peer_uid(client)
        if owner != os.getuid():
            raise PermissionError(f'Control socket belongs to user {owner}, not to you')
        client.sendall(data)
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
        or not valid_version(ack.get('version'))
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
