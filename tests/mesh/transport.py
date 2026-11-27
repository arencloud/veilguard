"""Private synthetic TLS/HBONE client for controlled connection and worker tests.

Uses only the probe workload's own rotating credentials, mounted in memory.
No credential, address, certificate, identity, or exception value is returned.
The caller supplies an expected namespace/service account; the peer URI must
match it in the same trust domain as the probe certificate. Chain validation
remains mandatory. These tools are not a production TLS or HBONE implementation.
"""

import http.client
import io
import socket
import ssl

from h2.config import H2Configuration
from h2.connection import H2Connection
from h2.events import (
    DataReceived,
    ResponseReceived,
    StreamEnded,
    StreamReset,
    ConnectionTerminated,
)


def context(protocol="http/1.1", client_certificate=True, version=None):
    ctx = ssl.create_default_context(cafile="/certs/root-cert.pem")
    # Istio authenticates URI SANs, not DNS hostnames. Check the exact URI below.
    ctx.check_hostname = False
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    if client_certificate:
        ctx.load_cert_chain("/certs/cert-chain.pem", "/certs/key.pem")
    ctx.set_alpn_protocols(
        ["h2"] if protocol == "h2" else ["istio-http/1.1", "http/1.1"]
    )
    if version is not None:
        ctx.minimum_version = version
        ctx.maximum_version = version
    return ctx


def connect(
    ctx, destination, port, expected_namespace, expected_service_account, session=None
):
    raw = socket.create_connection((destination, port), timeout=4)
    try:
        tls = ctx.wrap_socket(raw, session=session)
        # The own certificate is decoded only in this private pod. No key leaves
        # its memory-backed volume and no certificate material is reported.
        own = ssl._ssl._test_decode_cert("/certs/cert-chain.pem")
        own_uris = [
            v
            for k, v in own.get("subjectAltName", ())
            if k == "URI" and v.startswith("spiffe://")
        ]
        assert len(own_uris) == 1
        domain = own_uris[0].split("/ns/", 1)[0]
        expected = (
            domain + "/ns/" + expected_namespace + "/sa/" + expected_service_account
        )
        peer_uris = [
            v for k, v in tls.getpeercert().get("subjectAltName", ()) if k == "URI"
        ]
        if peer_uris != [expected]:
            tls.close()
            raise ValueError("Synthetic peer identity mismatch")
        return tls
    except Exception:
        raw.close()
        raise


class SessionSocket:
    def __init__(self, tls):
        self.tls = tls
        self.session = None
        self.reused = tls.session_reused

    def makefile(self, *args, **kwargs):
        return self.tls.makefile(*args, **kwargs)

    def sendall(self, data):
        self.tls.sendall(data)

    def recv(self, size):
        return self.tls.recv(size)

    def settimeout(self, timeout):
        self.tls.settimeout(timeout)

    def close(self):
        self.session = self.tls.session
        self.tls.close()


class TunnelReader(io.RawIOBase):
    def __init__(self, tunnel):
        self.tunnel = tunnel

    def readable(self):
        return True

    def readinto(self, output):
        data = self.tunnel.recv(len(output))
        output[: len(data)] = data
        return len(data)

    def close(self):
        if not self.closed:
            self.tunnel.readers -= 1
            if self.tunnel.closing and self.tunnel.readers == 0:
                SessionSocket.close(self.tunnel)
        super().close()


class Tunnel(SessionSocket):
    """One HTTP/1 request inside one authenticated HTTP/2 CONNECT stream."""

    def __init__(self, tls, target, port=8080):
        super().__init__(tls)
        self.h2 = H2Connection(
            config=H2Configuration(client_side=True, header_encoding=None)
        )
        self.pending = bytearray()
        self.ended = False
        self.status = None
        self.readers = 0
        self.closing = False
        self.h2.initiate_connection()
        authority = f"[{target}]:{port}" if ":" in target else f"{target}:{port}"
        self.h2.send_headers(1, [(":method", "CONNECT"), (":authority", authority)])
        self.tls.sendall(self.h2.data_to_send())
        while self.status is None and not self.ended:
            self.pump()
        if self.status != 200:
            self.close()
            raise ConnectionError("Synthetic CONNECT rejected")

    def pump(self):
        data = self.tls.recv(65536)
        if not data:
            self.ended = True
            return
        for event in self.h2.receive_data(data):
            if isinstance(event, ResponseReceived):
                self.status = int(dict(event.headers)[b":status"])
            elif isinstance(event, DataReceived):
                if len(self.pending) + len(event.data) > 65536:
                    raise ValueError("Synthetic tunnel receive bound exceeded")
                self.pending.extend(event.data)
                self.h2.acknowledge_received_data(
                    event.flow_controlled_length, event.stream_id
                )
            elif isinstance(event, (StreamEnded, StreamReset, ConnectionTerminated)):
                self.ended = True
        self.tls.sendall(self.h2.data_to_send())

    def recv(self, size):
        while not self.pending and not self.ended:
            self.pump()
        data = bytes(self.pending[:size])
        del self.pending[:size]
        return data

    def sendall(self, data):
        # Probe request bodies are bounded; split to the peer's current frame size.
        if len(data) > 65536:
            raise ValueError("Synthetic tunnel send bound exceeded")
        for offset in range(0, len(data), self.h2.max_outbound_frame_size):
            self.h2.send_data(
                1, data[offset : offset + self.h2.max_outbound_frame_size]
            )
        self.tls.sendall(self.h2.data_to_send())

    def makefile(self, *_args, **_kwargs):
        self.readers += 1
        return io.BufferedReader(TunnelReader(self), buffer_size=8192)

    def close(self):
        self.closing = True
        if not self.readers:
            super().close()


def connection(
    ctx,
    destination,
    port,
    expected_namespace,
    expected_service_account,
    target=None,
    session=None,
):
    tls = connect(
        ctx, destination, port, expected_namespace, expected_service_account, session
    )
    try:
        wire = Tunnel(tls, target) if target is not None else SessionSocket(tls)
    except Exception:
        tls.close()
        raise
    conn = http.client.HTTPConnection(target or destination, 8080, timeout=4)
    conn.sock = wire
    return conn, wire
