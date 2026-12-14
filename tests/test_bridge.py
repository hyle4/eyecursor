import json
import tempfile
import unittest
from pathlib import Path

from eyecursor.bridge import Bridge, MemoryBridge, packet


class TransportTests(unittest.TestCase):
    def test_private_directory_required_without_modifying_shared_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            path.chmod(0o755)
            with self.assertRaises(ValueError):
                Bridge(path / 'control.sock').start()
            self.assertEqual(path.stat().st_mode & 0o777, 0o755)

    def test_packets_are_versioned_and_bounded(self):
        self.assertEqual(json.loads(packet({'kind': 'command'}))['version'], 1)
        with self.assertRaises(ValueError):
            packet({'data': 'x' * 300000})
        with self.assertRaises(ValueError):
            packet({'data': float('nan')})

    def test_slow_consumer_disables_transport(self):
        bridge = MemoryBridge()
        bridge.connected = True
        for _ in range(64):
            self.assertTrue(bridge.send({'kind': 'preview'}))
        self.assertFalse(bridge.send({'kind': 'execute'}))
        self.assertFalse(bridge.connected)


if __name__ == '__main__':
    unittest.main()
