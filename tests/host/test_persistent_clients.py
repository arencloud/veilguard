"""Benchmark clients must keep their original socket across the warmup/timing boundary."""

import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location(
    "bench", Path(__file__).resolve().parents[2] / "scripts/benchmark-host.py"
)
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


class PersistentClients(unittest.TestCase):
    def setUp(self):
        self.socket = Mock(session_reused=False)
        self.socket.fileno.return_value = 5
        self.conn = Mock(sock=None)
        self.conn.connect.side_effect = lambda: setattr(self.conn, "sock", self.socket)
        self.ctx = object()

    def test_warmup_and_timed_batches_share_one_socket(self):
        with patch.object(bench.http.client, "HTTPSConnection", return_value=self.conn), \
             patch.object(bench.host, "exchange", return_value=(200, {}, b"edited")) as exchange:
            with bench.persistent_clients(1234, [self.ctx]) as send:
                for count in (4, 64):
                    self.assertEqual(len(send(1234, self.ctx, "/bench", b"fixture", b"edited", count)), count)
            self.assertEqual(exchange.call_count, 68)
            self.conn.connect.assert_called_once()
            self.assertFalse(self.conn.auto_open)
            self.conn.close.assert_called_once()

    def test_socket_loss_fails_instead_of_counting_a_reconnection(self):
        def closed(*args):
            self.conn.sock = None
            return 200, {}, b"edited"

        with patch.object(bench.http.client, "HTTPSConnection", return_value=self.conn), \
             patch.object(bench.host, "exchange", side_effect=closed):
            with self.assertRaisesRegex(AssertionError, "socket closed"):
                with bench.persistent_clients(1234, [self.ctx]) as send:
                    send(1234, self.ctx, "/bench", b"fixture", b"edited", 4)
            self.conn.connect.assert_called_once()
            self.conn.close.assert_called_once()
