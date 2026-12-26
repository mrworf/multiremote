import io
import unittest
from unittest.mock import Mock, patch

from drivers.googleremote import GoogleRemote, pairing_status


class PairingTests(unittest.TestCase):
    def setUp(self):
        with patch.object(GoogleRemote, 'generate_cert'):
            self.remote = GoogleRemote('test-tv')
        self.sock = Mock()
        self.remote.create_ssl_connection = Mock(return_value=self.sock)
        self.sent = []

        def send(frame):
            self.sent.append(bytes(frame))
            return len(frame)

        self.sock.send.side_effect = send

    def replies(self, *messages):
        frames = bytearray()
        for message in messages:
            payload = bytes.fromhex(message)
            frames.append(len(payload))
            frames.extend(payload)
        self.sock.recv.side_effect = io.BytesIO(frames).read

    def test_request(self):
        self.remote.ssock = self.sock
        self.remote.cmd_pair_remote('multiremote', 'multiremote')
        self.assertEqual(self.sent, [
            bytes.fromhex('21 08 02 10 c8 01 52 1a 0a 0b') +
            b'multiremote\x12\x0bmultiremote'
        ])

    def test_pair(self):
        self.replies('08 02 10 c8 01 5a 00', '08 02 10 c8 01 a2 01 00',
                     '08 02 10 c8 01 fa 01 00', '08 02 10 c8 01 ca 02 00')
        with patch('builtins.input', side_effect=['123', 'zzzzzz', 'aBc123']), \
                patch('builtins.print'), patch.object(self.remote, 'cmd_send_secret') as secret:
            self.assertTrue(self.remote.pair())
        secret.assert_called_once_with('aBc123')
        self.assertEqual(len(self.sent), 3)
        self.sock.close.assert_called_once()

    def test_rejection(self):
        self.replies('08 02 10 90 03')
        with self.assertLogs(level='ERROR') as logs:
            self.assertFalse(self.remote.pair())
        self.assertEqual(len(logs.output), 1)
        self.assertIn('initial request: status 400 (protocol error)', logs.output[0])
        self.assertEqual(len(self.sent), 1)
        self.sock.close.assert_called_once()

    def test_other_errors(self):
        for byte, expected in [('91', '401 (bad configuration)'),
                               ('92', '402 (incorrect pairing code)')]:
            with self.subTest(byte=byte):
                self.replies('08 02 10 c8 01', f'08 02 10 {byte} 03')
                with self.assertLogs(level='ERROR') as logs:
                    self.assertFalse(self.remote.pair())
                self.assertIn('options: status ' + expected, logs.output[0])

    def test_invalid_replies(self):
        for message in ['', '08 02', '10 90', '10 c8 01 5a 02 ff', '10 ' + 'ff ' * 10]:
            with self.subTest(message=message), self.assertRaises(ValueError):
                pairing_status(bytes.fromhex(message))

    def test_disconnect(self):
        self.sock.recv.side_effect = [b'\x05', b'\x08', b'']
        with self.assertLogs(level='ERROR') as logs:
            self.assertFalse(self.remote.pair())
        self.assertIn('closed prematurely', logs.output[0])
        self.sock.close.assert_called_once()

    def test_control_handshake_and_clean_exit(self):
        self.remote.ssock = self.sock
        self.replies('0a 00', '12 00', 'c2 02 02 08 01', 'a2 01 00', '92 00')
        self.remote.queue.put({'cmd': 'exit'})
        with patch('drivers.googleremote.select.select', return_value=([], [], [])), \
                patch('builtins.print'):
            self.assertFalse(self.remote.state_machine(5))
        self.assertEqual([frame[1] for frame in self.sent], [10, 18])

    def test_cancel_at_prompt(self):
        self.replies(*['08 02 10 c8 01'] * 3)
        with patch('builtins.input', side_effect=EOFError), self.assertLogs(level='ERROR') as logs:
            self.assertFalse(self.remote.pair())
        self.assertIn('Pairing cancelled', logs.output[0])
        self.sock.close.assert_called_once()
