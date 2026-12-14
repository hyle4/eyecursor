# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Property tests for the bridge: framing, and a server that survives any client.

Each hostile payload and each valid command travels on its own connection: the server takes one
command per connection and may evict idle peers, so only survival is asserted, not peer state.
"""

import contextlib
import json
import queue
import shutil
import socket
import tempfile
import time
from pathlib import Path

import pytest

pytest.importorskip('hypothesis')
from hypothesis import example, given
from hypothesis import strategies as st

from eyecursor.bridge import (
    COMMANDS,
    MAX_PACKET,
    PROTOCOL,
    Bridge,
    CommandRejected,
    command,
    packet,
)

json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=20),
    lambda children: (
        st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=8), children, max_size=4)
    ),
    max_leaves=12,
)
messages = st.dictionaries(
    st.sampled_from(['kind', 'name', 'version', 'role', 'view', 'reason']),
    json_values,
    max_size=5,
)


@st.composite
def hostile_payloads(draw) -> bytes:
    """Arbitrary bytes, JSON lines of the wrong shape, and near-valid frames."""
    kind = draw(st.sampled_from(['bytes', 'lines', 'nearly', 'unterminated']))
    if kind == 'bytes':
        return draw(st.binary(max_size=3000))
    if kind == 'lines':
        lines = draw(
            st.lists(
                st.one_of(
                    st.binary(max_size=200).map(lambda b: b.replace(b'\n', b'')),
                    messages.map(json.dumps).map(str.encode),
                ),
                max_size=8,
            )
        )
        return b'\n'.join(lines) + b'\n'
    if kind == 'nearly':
        body = draw(messages)
        body.setdefault('kind', 'command')
        body.setdefault('version', draw(st.sampled_from([PROTOCOL, True, 1.0, '1', 2, None])))
        return json.dumps(body).encode() + draw(st.sampled_from([b'\n', b'\r\n', b'', b'\n\n']))
    return draw(st.binary(max_size=500).map(lambda b: b.replace(b'\n', b'')))


@pytest.fixture(scope='module')
def served():
    directory = Path(tempfile.mkdtemp(prefix='bp-'))
    bridge = Bridge(directory / 'control.sock', idle_timeout=0.3)
    bridge.start()
    yield bridge
    bridge.close()
    shutil.rmtree(directory, ignore_errors=True)


def drain(bridge: Bridge) -> None:
    while True:
        try:
            bridge.incoming.get_nowait()
        except queue.Empty:
            return


def hostile_session(bridge: Bridge, payload: bytes, half_close: bool) -> None:
    with contextlib.suppress(OSError), socket.socket(socket.AF_UNIX) as client:
        client.settimeout(0.5)
        client.connect(str(bridge.path))
        client.sendall(payload)
        if half_close:
            client.shutdown(socket.SHUT_WR)
            with contextlib.suppress(OSError):
                client.recv(4096)  # Wait for the verdict, or for the connection to be dropped.


def assert_server_acknowledges_a_valid_command(bridge: Bridge) -> None:
    drain(bridge)
    deadline = time.monotonic() + 1.0
    while True:
        try:
            ack = command('pause', bridge.path, ack_timeout=1.0)
            break
        except (OSError, CommandRejected):
            # Dropping the hostile peer is asynchronous; a live server settles within a moment.
            if time.monotonic() > deadline:
                raise
            time.sleep(0.02)
    assert ack['ok'] is True
    assert bridge.thread is not None
    assert bridge.thread.is_alive()
    drain(bridge)


@given(hostile_payloads(), st.booleans())
@example(b'[' * 200000 + b'\n', False)  # Nesting deep enough to exhaust the JSON parser.
@example(b'\xff\xfe\x00{"kind":"command"}\n', True)
@example(b'x' * (MAX_PACKET + 10), False)
@example(
    b'{"kind":"hello","role":"desktop","version":1}\n{"kind":"hello","role":"desktop"}\n', True
)
def test_no_client_input_stops_the_server(served, payload, half_close):
    hostile_session(served, payload, half_close)
    assert_server_acknowledges_a_valid_command(served)


@given(st.text(max_size=30))
def test_unknown_command_names_are_nacked_and_known_ones_acked(served, name):
    drain(served)
    try:
        ack = command(name, served.path, ack_timeout=1.0)
    except CommandRejected:
        assert name not in COMMANDS
    else:
        assert name in COMMANDS
        assert ack['ok'] is True
    drain(served)
    assert_server_acknowledges_a_valid_command(served)


@given(st.dictionaries(st.text(max_size=8), json_values, max_size=6))
def test_packets_are_one_versioned_line(message):
    try:
        data = packet(message)
    except ValueError:
        return  # Too large, or not representable (NaN is excluded from the strategy).
    assert data.endswith(b'\n')
    assert data.count(b'\n') == 1
    assert len(data) <= MAX_PACKET
    decoded = json.loads(data)
    assert decoded['version'] == PROTOCOL
    assert {k: v for k, v in decoded.items() if k != 'version'} == {
        k: v for k, v in message.items() if k != 'version'
    }


@given(st.sampled_from([float('nan'), float('inf'), float('-inf')]), st.text(max_size=5))
def test_packets_refuse_non_finite_numbers(value, key):
    with pytest.raises(ValueError, match='JSON'):
        packet({'kind': 'x', key: [value]})


@given(st.integers(MAX_PACKET, MAX_PACKET + 1000))
def test_packets_refuse_anything_over_the_limit(size):
    with pytest.raises(ValueError, match='too large'):
        packet({'blob': 'x' * size})
