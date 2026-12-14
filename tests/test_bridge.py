# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import contextlib
import json
import os
import socket
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from eyecursor.bridge import (
    COMMAND_QUOTA,
    COMMAND_SHARE,
    COMMANDS,
    MAX_PACKET,
    Bridge,
    CommandRejected,
    MemoryBridge,
    command,
    packet,
    valid_version,
)


def read_line(client: socket.socket, timeout: float = 2.0) -> dict[str, Any]:
    client.settimeout(timeout)
    data = b''
    while b'\n' not in data:
        block = client.recv(4096)
        if not block:
            raise EOFError('connection closed')
        data += block
    reply: dict[str, Any] = json.loads(data.partition(b'\n')[0])
    return reply


def closed_by_peer(client: socket.socket, timeout: float = 3.0) -> bool:
    client.settimeout(timeout)
    try:
        while client.recv(4096):
            pass
    except TimeoutError:
        return False
    except OSError:
        return True
    return True


def wait_for(condition: Any, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


class TransportTests(unittest.TestCase):
    def test_private_directory_required_without_modifying_shared_parent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            path.chmod(0o755)
            with self.assertRaises(PermissionError):
                Bridge(path / 'control.sock').start()
            self.assertEqual(path.stat().st_mode & 0o777, 0o755)

    def test_packets_are_versioned_and_bounded(self) -> None:
        self.assertEqual(json.loads(packet({'kind': 'command'}))['version'], 1)
        with self.assertRaises(ValueError):
            packet({'data': 'x' * 300000})
        with self.assertRaises(ValueError):
            packet({'data': float('nan')})

    def test_slow_consumer_disables_transport(self) -> None:
        bridge = MemoryBridge()
        bridge.connected = True
        for _ in range(64):
            self.assertTrue(bridge.send({'kind': 'preview'}))
        self.assertFalse(bridge.send({'kind': 'execute'}))
        self.assertFalse(bridge.connected)

    def test_overlong_socket_path_is_a_clear_error(self) -> None:
        path = Path(tempfile.gettempdir()) / ('d' * 120) / 'control.sock'
        with self.assertRaisesRegex(ValueError, 'Socket path is .* bytes'):
            Bridge(path).start()
        with self.assertRaisesRegex(ValueError, 'Socket path is .* bytes'):
            command('begin', path)


class OutgoingQueueTests(unittest.TestCase):
    """The send queue drops stale snapshots instead of killing the bridge."""

    def setUp(self) -> None:
        self.bridge = Bridge('/nonexistent/control.sock')
        self.bridge.connected = True

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.bridge.outgoing]

    def test_new_snapshot_replaces_oldest_snapshot(self) -> None:
        self.assertTrue(self.bridge.send({'kind': 'reset'}))
        for number in range(63):
            self.assertTrue(self.bridge.send({'kind': 'preview', 'n': number}))
        self.assertTrue(self.bridge.send({'kind': 'preview', 'n': 63}))
        self.assertEqual(len(self.bridge.outgoing), 64)
        self.assertEqual(self.kinds()[0], 'reset')
        self.assertNotIn(b'"n": 0,', b''.join(data for _, data in self.bridge.outgoing))
        self.assertTrue(self.bridge.connected)
        self.assertFalse(self.bridge.stop_event.is_set())

    def test_full_queue_of_commands_drops_new_message_not_the_bridge(self) -> None:
        for _ in range(64):
            self.assertTrue(self.bridge.send({'kind': 'execute'}))
        self.assertFalse(self.bridge.send({'kind': 'execute'}))
        self.assertFalse(self.bridge.send({'kind': 'preview'}))
        self.assertTrue(self.bridge.connected)
        self.assertFalse(self.bridge.stop_event.is_set())
        self.assertEqual(len(self.bridge.outgoing), 64)

    def test_nothing_is_queued_while_disconnected(self) -> None:
        self.bridge.connected = False
        self.assertFalse(self.bridge.send({'kind': 'execute'}))
        self.assertFalse(self.bridge.outgoing)


class ServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'control.sock'
        self.bridge = Bridge(self.path, idle_timeout=0.3)
        self.bridge.start()
        self.addCleanup(self.bridge.close)
        self.sockets: list[socket.socket] = []
        self.addCleanup(self.close_sockets)

    def close_sockets(self) -> None:
        for client in self.sockets:
            client.close()

    def connect(self) -> socket.socket:
        client = socket.socket(socket.AF_UNIX)
        client.settimeout(2)
        client.connect(str(self.path))
        self.sockets.append(client)
        return client

    def flood(self, name: str) -> None:
        """Send one command on a fresh connection without reading the reply."""
        for _ in range(200):
            client = socket.socket(socket.AF_UNIX)
            client.settimeout(2)
            try:
                client.connect(str(self.path))
            except BlockingIOError:
                client.close()
                time.sleep(0.002)  # Listen backlog momentarily full.
                continue
            with contextlib.closing(client):
                client.sendall(packet({'kind': 'command', 'name': name}))
            return
        self.fail('could not connect')

    def helper(self) -> socket.socket:
        client = self.connect()
        client.sendall(packet({'kind': 'hello', 'role': 'desktop'}))
        self.assertTrue(wait_for(lambda: self.bridge.connected))
        return client

    def assert_serving(self, name: str = 'begin') -> None:
        self.assertIsNotNone(self.bridge.thread)
        assert self.bridge.thread is not None
        self.assertTrue(self.bridge.thread.is_alive())
        self.assertTrue(self.path.exists())
        self.assertTrue(command(name, self.path)['ok'])

    def drain(self) -> list[dict[str, Any]]:
        messages = []
        while not self.bridge.incoming.empty():
            messages.append(self.bridge.incoming.get_nowait())
        return messages

    def test_command_is_acknowledged_and_delivered(self) -> None:
        ack = command('begin', self.path)
        self.assertEqual((ack['ok'], ack['version']), (True, 1))
        self.assertEqual(self.bridge.incoming.get(timeout=1)['name'], 'begin')

    def test_every_allowed_command_is_accepted(self) -> None:
        for name in COMMANDS:
            self.assertTrue(command(name, self.path)['ok'], name)
        self.assertEqual([m['name'] for m in self.drain()], list(COMMANDS))

    def test_unknown_command_is_nacked_and_not_delivered(self) -> None:
        for bad in ('rm', 'BEGIN', '', 'begin ', None, 7, ['begin'], {'x': 1}):
            with self.subTest(name=bad):
                client = self.connect()
                client.sendall(packet({'kind': 'command', 'name': bad}))
                reply = read_line(client)
                self.assertFalse(reply['ok'])
                self.assertEqual(reply['kind'], 'ack')
                self.assertIn('Unknown command', reply['reason'])
                client.close()
        with self.assertRaises(CommandRejected):
            command('exec', self.path)
        self.assertEqual(self.drain(), [])
        self.assert_serving()

    def test_malformed_client_gets_nack_and_server_survives(self) -> None:
        for payload in (
            b'not json\n',
            b'[1, 2]\n',
            b'{"kind": "command", "name": "begin", "version": 99}\n',
            b'{"kind": "mystery", "version": 1}\n',
            b'\xff\xfe\n',
            b'\n',
        ):
            with self.subTest(payload=payload):
                client = self.connect()
                client.sendall(payload)
                self.assertTrue(closed_by_peer(client))
                client.close()
        self.assert_serving()

    def test_nested_json_bomb_drops_only_that_client(self) -> None:
        bomb = self.connect()
        bomb.sendall(b'[' * (MAX_PACKET - 1) + b'\n')
        self.assertTrue(closed_by_peer(bomb))
        deep = self.connect()
        deep.sendall(b'{"a":' * 20000 + b'1' + b'}' * 20000 + b'\n')
        self.assertTrue(closed_by_peer(deep))
        self.assert_serving()
        self.assertEqual(self.drain()[-1]['name'], 'begin')

    def test_bomb_cannot_kill_an_established_helper_session(self) -> None:
        helper = self.helper()
        bomb = self.connect()
        bomb.sendall(b'[' * 200000 + b'\n')
        self.assertTrue(closed_by_peer(bomb))
        self.assertTrue(self.bridge.connected)
        self.assertTrue(self.bridge.send({'kind': 'preview', 'view': {}}))
        self.assertEqual(read_line(helper)['kind'], 'preview')

    def test_oversized_line_is_dropped(self) -> None:
        client = self.connect()
        client.sendall(b'x' * (MAX_PACKET + 10))
        self.assertTrue(closed_by_peer(client))
        self.assert_serving()

    def test_one_command_per_connection_then_closed(self) -> None:
        client = self.connect()
        client.sendall(packet({'kind': 'command', 'name': 'begin'}) * 500)
        self.assertTrue(read_line(client)['ok'])
        self.assertTrue(closed_by_peer(client))
        self.assertEqual([m['name'] for m in self.drain()], ['begin'])
        second = self.connect()
        second.sendall(packet({'kind': 'command', 'name': 'end'}))
        self.assertTrue(read_line(second)['ok'])
        self.assertTrue(closed_by_peer(second))
        self.assert_serving()

    def test_command_flood_leaves_server_alive(self) -> None:
        for _ in range(500):
            self.flood('cancel')
        self.assertTrue(wait_for(lambda: self.bridge.incoming.qsize() == COMMAND_QUOTA))
        self.assertIsNotNone(self.bridge.thread)
        assert self.bridge.thread is not None
        self.assertTrue(self.bridge.thread.is_alive())
        self.assertFalse(self.bridge.stop_event.is_set())
        time.sleep(0.2)  # Let queued connections finish.
        self.drain()
        self.assert_serving('begin')

    def test_command_flood_cannot_starve_other_commands_or_the_helper(self) -> None:
        helper = self.helper()
        for _ in range(300):
            self.flood('cancel')
        self.assertTrue(wait_for(lambda: self.bridge.incoming.qsize() >= COMMAND_QUOTA))
        self.assertTrue(command('begin', self.path)['ok'])  # Another name still gets in.
        helper.sendall(packet({'kind': 'targets', 'targets': []}) * 100)
        self.assertTrue(wait_for(lambda: self.bridge.incoming.qsize() >= 100 + COMMAND_QUOTA))
        kinds = [m['kind'] for m in self.drain()]
        self.assertEqual(kinds.count('targets'), 100)
        self.assertLessEqual(kinds.count('command'), COMMAND_QUOTA + 1)
        self.assertTrue(self.bridge.connected)

    def test_command_share_leaves_room_for_the_helper(self) -> None:
        for name in COMMANDS * 12:
            self.flood(name)
        self.assertTrue(wait_for(lambda: self.bridge.incoming.qsize() >= COMMAND_SHARE))
        time.sleep(0.2)
        self.assertLessEqual(self.bridge.incoming.qsize(), COMMAND_SHARE)
        self.assertTrue(self.bridge._post({'kind': 'targets'}))

    def test_helper_message_flood_does_not_disconnect_helper(self) -> None:
        helper = self.helper()
        helper.sendall(packet({'kind': 'targets', 'targets': []}) * 400)
        self.assertTrue(wait_for(lambda: self.bridge.incoming.full()))
        time.sleep(0.1)
        self.assertTrue(self.bridge.connected)
        self.assertFalse(self.bridge.stop_event.is_set())
        self.drain()
        self.assert_serving()

    def test_idle_clients_cannot_starve_the_cap(self) -> None:
        idle = [self.connect() for _ in range(8)]
        self.assertTrue(all(closed_by_peer(s) for s in idle))
        self.assertEqual(command('begin', self.path)['ok'], True)

    def test_full_cap_evicts_oldest_command_connection_for_the_newcomer(self) -> None:
        idle = [self.connect() for _ in range(8)]
        time.sleep(0.05)
        ninth = self.connect()
        ninth.sendall(packet({'kind': 'command', 'name': 'begin'}))
        self.assertTrue(read_line(ninth)['ok'])
        self.assertTrue(closed_by_peer(idle[0], timeout=0.25))
        self.assertTrue(all(closed_by_peer(s) for s in idle))

    def test_saturating_connections_cannot_keep_the_helper_out(self) -> None:
        self.bridge.idle_timeout = 30
        for _ in range(8):
            self.connect().sendall(b'{"kind":')  # Partial lines, kept alive by a long timeout.
        time.sleep(0.05)
        helper = self.helper()
        self.assertTrue(self.bridge.send({'kind': 'preview'}))
        self.assertEqual(read_line(helper)['kind'], 'preview')
        for _ in range(12):  # Newcomers keep evicting the oldest command connections only.
            self.connect()
        time.sleep(0.1)
        self.assertTrue(self.bridge.connected)
        self.assertTrue(command('begin', self.path)['ok'])

    def test_protocol_version_must_be_the_integer_one(self) -> None:
        for version in ('true', '1.0', '"1"', 'null', '[1]'):
            with self.subTest(version=version):
                client = self.connect()
                client.sendall(
                    b'{"kind": "command", "name": "begin", "version": ' + version.encode() + b'}\n'
                )
                self.assertFalse(read_line(client)['ok'])
                self.assertTrue(closed_by_peer(client))
                client.close()
        self.assertEqual(self.drain(), [])
        self.assertTrue(valid_version(1))
        self.assertFalse(any(valid_version(v) for v in (True, 1.0, '1', None)))
        self.assert_serving()

    def test_closing_never_removes_a_socket_it_did_not_bind(self) -> None:
        self.path.unlink()  # Someone else replaces the path with their own live socket.
        other = socket.socket(socket.AF_UNIX)
        other.bind(str(self.path))
        other.listen(1)
        self.addCleanup(other.close)
        inode = self.path.stat().st_ino
        self.bridge.close()
        self.assertTrue(self.path.exists())
        self.assertEqual(self.path.stat().st_ino, inode)

    def test_failed_start_leaves_the_running_instance_socket(self) -> None:
        inode = self.path.stat().st_ino
        with self.assertRaises(RuntimeError):
            Bridge(self.path).start()
        self.assertEqual(self.path.stat().st_ino, inode)
        with mock.patch('eyecursor.bridge.os.chmod', side_effect=OSError('boom')):
            other = Bridge(Path(self.directory.name) / 'second.sock')
            with self.assertRaises(OSError):
                other.start()
        self.assertFalse(Path(self.directory.name, 'second.sock').exists())
        self.assert_serving()

    def test_partial_line_is_dropped_after_timeout(self) -> None:
        client = self.connect()
        for _ in range(3):  # Dribbling bytes does not extend the deadline of a partial line.
            client.sendall(b'{"kind"')
            time.sleep(0.05)
        self.assertTrue(closed_by_peer(client))
        self.assert_serving()

    def test_partial_line_from_helper_drops_helper_only(self) -> None:
        helper = self.helper()
        helper.sendall(b'{"kind": "context"')
        self.assertTrue(closed_by_peer(helper))
        self.assertTrue(wait_for(lambda: not self.bridge.connected))
        self.assertEqual(self.drain()[-1]['kind'], 'disconnected')
        self.assert_serving()

    def test_silent_connected_helper_is_not_idle_dropped(self) -> None:
        self.helper()
        time.sleep(0.8)
        self.assertTrue(self.bridge.connected)

    def test_helper_roundtrip(self) -> None:
        helper = self.helper()
        self.assertTrue(self.bridge.send({'kind': 'preview', 'view': {'active': True}}))
        self.assertTrue(read_line(helper)['view']['active'])
        helper.sendall(packet({'kind': 'targets', 'window': 'w', 'targets': []}))
        self.assertEqual(self.bridge.incoming.get(timeout=1)['kind'], 'targets')
        helper.sendall(packet({'kind': 'command', 'name': 'cancel', 'reason': 'Moved'}))
        self.assertEqual(self.bridge.incoming.get(timeout=1)['reason'], 'Moved')
        helper.sendall(packet({'kind': 'command', 'name': 'exec'}))
        self.assertTrue(command('end', self.path)['ok'])
        self.assertEqual([m['name'] for m in self.drain()], ['end'])

    def test_second_helper_is_refused(self) -> None:
        self.helper()
        second = self.connect()
        second.sendall(packet({'kind': 'hello', 'role': 'desktop'}))
        reply = read_line(second)
        self.assertFalse(reply['ok'])
        self.assertTrue(closed_by_peer(second))
        self.assertTrue(self.bridge.connected)

    def test_queued_commands_are_never_replayed_to_a_new_helper(self) -> None:
        first = self.helper()
        first.close()
        self.assertTrue(wait_for(lambda: not self.bridge.connected))
        self.assertFalse(self.bridge.send({'kind': 'execute'}))
        self.bridge.outgoing.append(('execute', packet({'kind': 'execute', 'stale': True})))
        second = self.helper()
        self.assertFalse(self.bridge.outgoing)
        second.settimeout(0.3)
        with self.assertRaises(TimeoutError):
            second.recv(4096)

    def test_peer_uid_is_checked_by_socket_permissions(self) -> None:
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.path.parent.stat().st_mode & 0o077, 0)

    def test_second_server_refuses_to_replace_a_live_one(self) -> None:
        with self.assertRaisesRegex(RuntimeError, 'already running'):
            Bridge(self.path).start()
        self.assert_serving()

    def test_stale_socket_is_replaced_and_non_socket_is_protected(self) -> None:
        self.bridge.close()
        self.assertFalse(self.path.exists())
        stale = socket.socket(socket.AF_UNIX)
        stale.bind(str(self.path))
        stale.close()
        replacement = Bridge(self.path)
        replacement.start()
        self.addCleanup(replacement.close)
        self.assertTrue(command('begin', self.path)['ok'])
        replacement.close()
        self.path.write_text('precious')
        with self.assertRaisesRegex(ValueError, 'not a socket'):
            Bridge(self.path).start()
        self.assertEqual(self.path.read_text(), 'precious')

    def test_runtime_directory_environment_is_private(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            os.chmod(root, 0o700)
            old = os.environ.get('XDG_RUNTIME_DIR')
            os.environ['XDG_RUNTIME_DIR'] = root
            try:
                from eyecursor import paths

                bridge = Bridge(paths.socket_path())
                bridge.start()
            finally:
                if old is None:
                    del os.environ['XDG_RUNTIME_DIR']
                else:
                    os.environ['XDG_RUNTIME_DIR'] = old
            try:
                self.assertEqual(Path(root, 'eyecursor').stat().st_mode & 0o777, 0o700)
                self.assertTrue(command('begin', bridge.path)['ok'])
            finally:
                bridge.close()


if __name__ == '__main__':
    unittest.main()
