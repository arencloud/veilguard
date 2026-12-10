"""Private per-client TLS 1.3 session state for the synthetic fresh-socket benchmark."""
import ssl


class HandshakeClient:
    def __init__(self, context, mode):
        if mode not in ("full", "resumed"):
            raise ValueError("Unexpected handshake mode")
        context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_3
        self.context = context
        # Older HTTPSConnection versions also inspect these SSLContext attributes.
        self.verify_mode = context.verify_mode
        self.check_hostname = context.check_hostname
        self.mode = mode
        self.ticket = None
        self.socket = None
        self.completed = 0

    def wrap_socket(self, raw, *, server_hostname):
        assert self.socket is None, "Concurrent use of a synthetic TLS client"
        expected = self.mode == "resumed" and self.completed > 0
        assert (self.ticket is not None) == expected
        self.socket = self.context.wrap_socket(raw, server_hostname=server_hostname, session=self.ticket)
        assert self.socket.version() == "TLSv1.3" and self.socket.session_reused == expected, "Unexpected TLS handshake"
        return self.socket

    def finish(self):
        # TLS 1.3 sends tickets after the handshake. Read after the HTTP body
        # and before closing the socket. Only the next session on this client uses it.
        ticket = self.socket.session
        assert ticket is not None and ticket.has_ticket, "Missing synthetic TLS session ticket"
        self.ticket = ticket if self.mode == "resumed" else None
        self.socket = None
        self.completed += 1
