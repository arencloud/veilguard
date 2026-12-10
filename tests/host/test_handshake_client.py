"""Resumption evidence must represent the negotiated session on the new socket."""
import ssl
import unittest
from unittest.mock import Mock

from handshake_client import HandshakeClient


class HandshakeTests(unittest.TestCase):
    def make_socket(self, resumed):
        sock = Mock(session_reused=resumed)
        sock.version.return_value = "TLSv1.3"
        sock.session.has_ticket = True
        return sock

    def test_seed_and_rotate_the_ticket_on_one_context_only(self):
        for mode in ("full", "resumed"):
            context = Mock()
            client = HandshakeClient(context, mode)
            self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_3)
            self.assertEqual(context.maximum_version, ssl.TLSVersion.TLSv1_3)
            previous = None
            for i in range(3):
                sock = self.make_socket(i > 0 and mode == "resumed")
                context.wrap_socket.return_value = sock
                client.wrap_socket(None, server_hostname="localhost")
                context.wrap_socket.assert_called_with(None, server_hostname="localhost", session=previous)
                client.finish()
                previous = sock.session if mode == "resumed" else None
            self.assertEqual(client.completed, 3)

    def test_reject_silent_full_handshake_fallback_and_missing_ticket(self):
        context = Mock()
        client = HandshakeClient(context, "resumed")
        context.wrap_socket.return_value = self.make_socket(False)
        client.wrap_socket(None, server_hostname="localhost")
        client.finish()
        with self.assertRaises(AssertionError):
            client.wrap_socket(None, server_hostname="localhost")
        full = HandshakeClient(context, "full")
        full.wrap_socket(None, server_hostname="localhost")
        context.wrap_socket.return_value.session.has_ticket = False
        with self.assertRaises(AssertionError):
            full.finish()
