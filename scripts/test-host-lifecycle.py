#!/usr/bin/env python3
"""Synthetic HTTP/2, ECDS reload, and guest-memory tests against a real Envoy.

Requires the pinned test-only HTTP/2 stack in tests/host/requirements.txt.
No cluster credentials/configuration are read, and diagnostics stay in tmp/.
"""
import argparse
import http.client
import importlib.util
import json
from pathlib import Path
import socket
import time
import traceback

from h2.config import H2Configuration
from h2.connection import H2Connection
from h2.events import ConnectionTerminated, DataReceived, ResponseReceived, StreamEnded, StreamReset

spec = importlib.util.spec_from_file_location("host", Path(__file__).with_name("test-host.py"))
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


class H2Client:
    def __init__(self, port):
        self.socket = socket.create_connection(("127.0.0.1", port), timeout=4)
        self.connection = H2Connection(config=H2Configuration(client_side=True, header_encoding="utf-8"))
        self.connection.initiate_connection()
        self.results = {}
        self.ended = set()
        self.flush()

    def flush(self):
        self.socket.sendall(self.connection.data_to_send())

    def start(self, stream, path="/safe", body=host.FIXTURE, end=True):
        headers = [(":method", "GET" if body is None else "POST"), (":scheme", "http"),
                   (":authority", "lab"), (":path", path), ("content-type", "application/json")]
        if body is not None:
            headers.append(("content-length", str(len(host.FIXTURE))))
        self.connection.send_headers(stream, headers, end_stream=body is None)
        if body is not None:
            self.connection.send_data(stream, body, end_stream=end)
        self.flush()

    def receive_until(self, streams):
        deadline = time.monotonic() + 5
        while not set(streams) <= self.ended:
            if time.monotonic() >= deadline:
                raise AssertionError("HTTP/2 test stream timed out")
            data = self.socket.recv(65536)
            assert data, "HTTP/2 connection closed before expected streams ended"
            for event in self.connection.receive_data(data):
                if isinstance(event, ConnectionTerminated):
                    raise AssertionError("HTTP/2 connection terminated across independent streams")
                stream = getattr(event, "stream_id", None)
                if isinstance(event, ResponseReceived):
                    headers = dict(event.headers)
                    self.results[stream] = [int(headers.pop(":status")), headers, b""]
                elif isinstance(event, DataReceived):
                    self.results[stream][2] += event.data
                    assert len(self.results[stream][2]) <= 8192
                    self.connection.acknowledge_received_data(event.flow_controlled_length, stream)
                elif isinstance(event, StreamReset):
                    self.results.setdefault(stream, [0, {}, b""])
                    self.ended.add(stream)
                elif isinstance(event, StreamEnded):
                    self.ended.add(stream)
            self.flush()

    def close(self):
        self.socket.close()


def multiplex(lab, wasm):
    port = lab.proxy(host.config("request", buffer_timeout_ms=3000, max_active_streams=3), wasm)
    before = lab.received()
    client = H2Client(port)
    try:
        client.start(1, body=host.FIXTURE[:-1], end=False)
        client.start(3, body=host.FIXTURE[:-1] + b"!")
        client.start(5)
        client.receive_until([3, 5])
        host.denied(client.results[3])
        assert client.results[5][2] == host.FIXTURE
        assert 1 not in client.results, "Incomplete stream released response headers"
        assert lab.received() == before + 1, "Blocked/pending stream reached upstream"
        client.connection.send_data(1, b"!", end_stream=True)
        client.flush()
        client.receive_until([1])
        host.denied(client.results[1])
        for stream in (7, 9, 11):
            client.start(stream, body=host.FIXTURE[:1], end=False)
        client.start(13)
        client.receive_until([13])
        host.denied(client.results[13])
        assert client.results[13][1].get("x-veilguard-reason") == "request-rejected"
        client.connection.reset_stream(7, error_code=8)  # CANCEL
        client.flush()
        client.start(15)
        client.receive_until([15])
        assert client.results[15][2] == host.FIXTURE
        for stream in (9, 11):
            client.connection.reset_stream(stream, error_code=8)
        client.start(17, body=host.FIXTURE, end=False)
        client.connection.send_headers(17, [("x-lab-trailer", "synthetic")], end_stream=True)
        client.flush()
        client.receive_until([17])
        host.denied(client.results[17])
        assert lab.received() == before + 2
    finally:
        client.close()
    port = lab.proxy(host.config("response", buffer_timeout_ms=500), wasm)
    client = H2Client(port)
    try:
        for stream, path in [(1, "/slow"), (3, "/blocked"), (5, "/safe")]:
            client.start(stream, path, body=None)
        client.receive_until([1, 3, 5])
        host.denied(client.results[1])
        host.denied(client.results[3])
        assert client.results[5][2] == host.FIXTURE
    finally:
        client.close()


def reload_snapshot(lab, wasm):
    initial = host.config("request", buffer_timeout_ms=10000)
    port = lab.proxy(initial, wasm, dynamic=True)
    lab.wait_extension_version(port, "1")
    before = lab.received()
    pending = socket.create_connection(("127.0.0.1", port), timeout=4)
    try:
        pending.sendall(b"POST /safe HTTP/1.1\r\nHost: lab\r\nContent-Type: application/json\r\nContent-Length: 30\r\nConnection: close\r\n\r\n{")
        time.sleep(0.1)
        assert lab.received() == before
        lab.update_extension(port, host.config(mode="deny"), "2")
        lab.wait_extension_version(port, "2")
        result = host.request(port, body=host.FIXTURE)
        host.denied(result)
        assert result[1].get("x-veilguard-reason") == "deny-mode"
        assert lab.received() == before
        pending.sendall(host.FIXTURE[1:])
        response = http.client.HTTPResponse(pending)
        response.begin()
        assert response.status == 200 and response.read() == host.FIXTURE
    finally:
        pending.close()
    lab.update_extension(port, host.config(unrecognized=True), "3")
    lab.wait_extension_version(port, "3")
    result = host.request(port, body=host.FIXTURE)
    host.denied(result)
    assert result[1].get("x-veilguard-reason") == "request-rejected"
    lab.update_extension(port, initial, "4")
    lab.wait_extension_version(port, "4")
    assert host.request(port, body=host.FIXTURE)[2] == host.FIXTURE
    # A rejected ECDS resource keeps the last accepted configuration. This differs
    # from an accepted resource whose guest policy is invalid (the deny guard).
    lab.update_extension(port, host.config(mode="deny"), "5", module_path="/lab/missing.wasm")
    deadline = time.monotonic() + 5
    # Observe rejection via the ECDS update_rejected counter, not a guessed sleep.
    while time.monotonic() < deadline:
        if lab.extension_stat(port, "update_rejected") > 0:
            break
        time.sleep(0.05)
    else:
        raise AssertionError("Missing-module ECDS update was not observed as rejected")
    # In this host, config_dump can advertise the rejected version 5 while the
    # worker still serves version 4. Never use that dump alone as an ACK gate.
    assert host.request(port, body=host.FIXTURE)[2] == host.FIXTURE
    host.denied(host.request(port, body=host.FIXTURE[:-1] + b"!"))
    lab.update_extension(port, host.config(mode="deny"), "6")
    lab.wait_extension_version(port, "6")
    host.denied(host.request(port, body=host.FIXTURE))


def memory_fault(lab, wasm, fault_wasm):
    before = lab.received()
    port = lab.proxy(host.config(lab_fault="exhaust_memory_on_request"), fault_wasm)
    for _ in range(2):
        result = host.request(port, body=host.FIXTURE)
        host.denied(result)
        assert result[0] in (0, 503), "Expected a fatal guest allocation failure"
    assert lab.received() == before, "Exhausted guest forwarded request headers"
    lab.wait_ready(lab.admin_ports[port], "/ready")
    healthy = lab.proxy(host.config(), wasm)
    assert host.request(healthy, body=host.FIXTURE)[2] == host.FIXTURE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--wasm", type=Path, default=host.ROOT / "dist/veilguard.wasm")
    parser.add_argument("--fault-wasm", type=Path, required=True)
    args = parser.parse_args()
    (host.ROOT / "tmp").mkdir(exist_ok=True)
    lab = host.Lab(args.image)
    passed = []
    try:
        lab.start()
        multiplex(lab, args.wasm)
        passed.append("HTTP/2 concurrent streams, late mismatch, cancellation, trailers, and response timeout")
        print(passed[-1], flush=True)
        reload_snapshot(lab, args.wasm)
        passed.append("ECDS snapshots, invalid-policy deny guard, rollback, and rejected-update retention")
        print(passed[-1], flush=True)
        memory_fault(lab, args.wasm, args.fault_wasm)
        passed.append("guest memory exhaustion and subsequent requests fail closed; separate healthy proxy remains usable")
        print(passed[-1], flush=True)
        (lab.temp / "summary.json").write_text(json.dumps({"passed": passed}, indent=2))
    except Exception:
        (lab.temp / "failure.log").write_text(traceback.format_exc())
        raise
    finally:
        lab.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("Lifecycle host tests failed:", type(error).__name__, "(inspect local tmp/ host logs)")
        raise SystemExit(1) from None
