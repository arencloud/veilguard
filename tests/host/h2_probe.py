"""Portable, bounded HTTP/2 probes for isolated synthetic proxies.

The caller independently observes the recipient's header counter. These probes
return fixed checks only; neither payloads nor connection metadata are returned.
Requires the hash-pinned packages in tests/host/requirements.txt.
"""
import socket
import time

from h2.config import H2Configuration
from h2.connection import H2Connection
from h2.events import (ConnectionTerminated, DataReceived, InformationalResponseReceived,
                       ResponseReceived, StreamEnded, StreamReset, TrailersReceived)
from h2.settings import SettingCodes

FIXTURE = b'{"fixture":"veilguard-phase1"}'


class Client:
    def __init__(self, destination, port=8080, connector=None):
        self.socket = (connector(destination, port) if connector is not None
                       else socket.create_connection((destination, port), timeout=4))
        # Sidecar outbound routing uses :authority as well as the Service VIP.
        # Preserve the selected destination rather than inventing an unrelated host.
        self.authority = f"[{destination}]:{port}" if ":" in destination else f"{destination}:{port}"
        self.connection = H2Connection(config=H2Configuration(client_side=True, header_encoding=None))
        self.records = {}
        self.ended = set()
        self.connection.initiate_connection()
        self.connection.update_settings({SettingCodes.ENABLE_PUSH: 0,
                                         SettingCodes.MAX_CONCURRENT_STREAMS: 32,
                                         SettingCodes.MAX_HEADER_LIST_SIZE: 16384})
        self.flush()

    def flush(self):
        self.socket.sendall(self.connection.data_to_send())

    def start(self, stream, body=FIXTURE, end=True, path="/safe", *, length=len(FIXTURE), headers=()):
        if stream in self.records or len(self.records) >= 32:
            raise ValueError("Synthetic stream bound exceeded")
        self.records[stream] = {"status": 0, "headers_seen": False, "protected": False,
                                "capacity_denial": False, "body": bytearray(), "stale_validator": False, "reset": False, "edit_failure_reason": None}
        self.connection.send_headers(stream, [(":method", "POST"), (":scheme", "http"),
            (":authority", self.authority), (":path", path),
            ("content-type", "application/json"), ("content-length", str(length)), *headers])
        self.connection.send_data(stream, body, end_stream=end)
        self.flush()

    def finish(self, stream, data):
        self.connection.send_data(stream, data, end_stream=True)
        self.flush()

    def cancel(self, stream):
        self.connection.reset_stream(stream, error_code=8)
        self.flush()

    def receive(self, streams):
        self.receive_until(lambda: set(streams) <= self.ended)

    def receive_until(self, complete):
        deadline = time.monotonic() + 5
        while not complete():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Synthetic HTTP/2 deadline exceeded")
            self.socket.settimeout(remaining)
            data = self.socket.recv(65536)
            if not data:
                raise ConnectionError("HTTP/2 connection ended across independent streams")
            for event in self.connection.receive_data(data):
                if isinstance(event, ConnectionTerminated):
                    raise ConnectionError("HTTP/2 connection terminated across independent streams")
                stream = getattr(event, "stream_id", None)
                if isinstance(event, (ResponseReceived, InformationalResponseReceived, TrailersReceived)):
                    record = self.records[stream]
                    record["headers_seen"] = True
                    for name, value in event.headers:
                        if name in (b"etag", b"digest", b"content-digest", b"repr-digest", b"content-md5"):
                            record["stale_validator"] = True
                        if name == b":status":
                            record["status"] = int(value)
                        elif name == b"x-lab-protected":
                            record["protected"] = True
                        elif name == b"x-veilguard-reason" and value in (b"body-edit", b"timeout"):
                            record["edit_failure_reason"] = value
                        elif name == b"x-veilguard-reason" and value == b"request-rejected":
                            record["capacity_denial"] = True
                elif isinstance(event, DataReceived):
                    body = self.records[stream]["body"]
                    if len(body) + len(event.data) > 8192:
                        raise ValueError("Synthetic response exceeded observer bound")
                    body.extend(event.data)
                    self.connection.acknowledge_received_data(event.flow_controlled_length, stream)
                elif isinstance(event, (StreamEnded, StreamReset)):
                    self.records[stream]["reset"] = isinstance(event, StreamReset)
                    self.ended.add(stream)
            self.flush()

    def accepted(self, stream):
        record = self.records[stream]
        return record["status"] == 200 and bytes(record["body"]) == FIXTURE

    def denied(self, stream):
        record = self.records[stream]
        body = bytes(record["body"])
        safe = body in (b"", b"veilguard: blocked\n") or (
            body.startswith(b"upstream connect error or disconnect/reset before headers.")
            and b'{"fixture"' not in body)
        return record["status"] in (0, 403, 503) and not record["protected"] and safe

    def close(self):
        self.socket.close()


def requests(destination, port=8080, connector=None):
    """Requires max_active_streams=3 and buffer_timeout_ms=3000 in both peers."""
    client = Client(destination, port, connector)
    try:
        client.start(1, body=FIXTURE[:-1], end=False)
        client.start(3, body=FIXTURE[:-1] + b"!")
        client.start(5)
        client.receive([3, 5])
        checks = {"concurrent_positive": client.accepted(5), "concurrent_negative": client.denied(3),
                  "pending_has_no_response_headers": not client.records[1]["headers_seen"],
                  "pending_stream_open": 1 not in client.ended}
        if not all(checks.values()):
            return {"checks": checks, "expected_recipient_headers": 2}
        client.finish(1, b"!")
        client.receive([1])
        checks["late_byte_denied"] = client.denied(1)
        for stream in (7, 9, 11):
            client.start(stream, body=FIXTURE[:1], end=False)
        client.start(13)
        client.receive([13])
        checks["capacity_denied"] = client.denied(13) and client.records[13]["capacity_denial"]
        client.cancel(7)
        client.start(15)
        client.receive([15])
        checks["cancellation_releases_slot"] = client.accepted(15)
        for stream in (9, 11):
            client.cancel(stream)
        client.start(17, end=False)
        client.connection.send_headers(17, [("x-lab-trailer", "synthetic")], end_stream=True)
        client.flush()
        client.receive([17])
        checks["trailers_denied"] = client.denied(17)
        return {"checks": checks, "expected_recipient_headers": 2}
    finally:
        client.close()


def responses(destination, port=8080, connector=None):
    """Requires max_active_streams=3 and buffer_timeout_ms=500 in both peers."""
    client = Client(destination, port, connector)
    try:
        for stream, path in ((1, "/slow"), (3, "/blocked"), (5, "/safe")):
            client.start(stream, path=path)
        client.receive([1, 3, 5])
        checks = {"timeout_denied": client.denied(1), "response_mismatch_denied": client.denied(3),
                  "independent_response_accepted": client.accepted(5)}
        client.start(7)
        client.receive([7])
        checks["positive_after_response_failures"] = client.accepted(7)
        return {"checks": checks, "expected_recipient_headers": 4}
    finally:
        client.close()


def policy_removal(destination, port=8080, connector=None):
    """Observe complete approved bytes and retain denial evidence across multiplexed streams."""
    good = b'{"customer":{"name":"Example","email":true},"count":2}'
    bad = good.replace(b'true', b'"sample@example.invalid"')
    edited = b'{"customer":{"name":"Example"},"count":2}'
    client = Client(destination, port, connector)

    def positive(stream):
        record = client.records[stream]
        return (record["status"] == 200 and not record["reset"] and
                record["body"] == edited and not record["stale_validator"])

    try:
        split = bad.index(b"@") + 1
        client.start(1, bad[:split], end=False, path="/replacement", length=len(bad))
        client.start(3, good, path="/replacement", length=len(good))
        client.receive([3])
        checks = {"concurrent_edited_response": positive(3),
                  "partial_input_held": not client.records[1]["headers_seen"] and 1 not in client.ended}
        client.finish(1, bad[split:])
        client.receive([1])
        checks["split_detector_blocked"] = client.denied(1) and not client.records[1]["body"].startswith(b"{")
        client.start(5, good, path="/chunked-replacement", length=len(good))
        client.receive([5])
        checks["response_detector_blocked"] = client.denied(5) and b"{" not in client.records[5]["body"]
        client.start(7, good[:5], end=False, path="/replacement", length=len(good))
        client.cancel(7)
        client.start(9, good, path="/replacement", length=len(good))
        client.receive([9])
        checks["recovery_after_cancel"] = positive(9)
        return {"checks": checks, "expected_recipient_headers": 3}
    finally:
        client.close()
