"""Synthetic HTTP fixture for host tests, never a deployed application service.

Only fixed laboratory data is returned. Request values and server errors are not
logged. This Python standard-library tool is not part of the Rust application.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import re
import socket
import threading
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FIXTURE = b'{"fixture":"veilguard-phase1"}'
REPLACEMENT_INPUT = b'{"customer":{"name":"Example","email":"demo@example.invalid"},"count":2}'
REPLACEMENT_OUTPUT = b'{"customer":{"name":"Example"},"count":2}'
VALIDATORS = ("ETag", "Digest", "Content-Digest", "Repr-Digest", "Content-MD5")
split_sent = threading.Event()
split_release = threading.Event()
counts = {}
lock = threading.Lock()


def marker_case(body, label):
    # Generate only a public opening boundary at test time. Exercise JSON
    # decoding of the space in the label. No key material is required.
    boundary = "-" * 5 + "BEGIN " + label.replace(" KEY", r"\u0020KEY") + "-" * 5
    return body.replace("{opening_boundary}", boundary)


def benchmark_messages(size):
    if size == len(FIXTURE):
        return FIXTURE, b"{}"
    if size not in (8192, 65536):
        raise ValueError("Unsupported synthetic size")
    suffix = b'","fixture":true}'
    prefix = b'{"padding":"'
    content = b"x" * (size - len(prefix) - len(suffix))
    return prefix + content + suffix, prefix + content + b'"}'


def decoder_messages(case):
    messages = benchmark_messages(8192)
    if case == "escaped_value":
        return tuple(body.replace(b"x" * 6, br"\u0078", 1) for body in messages)
    if case == "escaped_keys":
        return tuple(
            body.replace(b"padding", br"p\u0061dding")
            .replace(b"fixture", br"f\u0069xture")
            .replace(b"x" * 10, b"", 1)
            for body in messages
        )
    raise ValueError("Unknown decoder fixture")


def lab_fields_match(headers, expected):
    received = sorted((name.lower(), value) for name, value in headers.items()
                      if name.lower().startswith("x-lab-field-"))
    return received == expected


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path == "/bench-split-release":
            split_release.set()
            self.send_response(204)
            self.end_headers()
            return
        # Count on header arrival, before waiting for any request body.
        self.count_headers()
        if self.path.partition("?")[0] in ("/bench-plain", "/bench-edited"):
            self.benchmark()
            return
        if self.path in ("/replacement", "/replacement?repeated", "/chunked-replacement", "/replacement-invalid"):
            self.replacement()
            return
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            while True:
                size = int(self.rfile.readline(128).strip().split(b";")[0], 16)
                if not size:
                    self.rfile.readline(128)
                    break
                if size > 65536:
                    return
                self.rfile.read(size + 2)
        else:
            self.rfile.read(min(int(self.headers.get("Content-Length", "0")), 65536))
        self.respond()

    def benchmark(self):
        path, _, size = self.path.partition("?")
        alternate = path == "/bench-edited" and size == "8192-alternate"
        split = path == "/bench-edited" and size == "8192-split"
        if alternate or split:
            size = "8192"
        if size in ("30", "8192", "65536"):
            original, edited = benchmark_messages(int(size))
        elif path == "/bench-edited" and size in ("escaped_value", "escaped_keys"):
            original, edited = decoder_messages(size)
        else:
            self.send_error(400)
            return
        expected = edited if path == "/bench-edited" else original
        valid = self.read_bounded_body(65536) == expected
        if self.server.expected_lab_fields is not None:
            valid = valid and lab_fields_match(self.headers, self.server.expected_lab_fields)
        response = original if valid else b"{}"
        if alternate and valid:
            response = original.replace(b'"fixture":true', b'"fixture":null')
        self.send_response(200 if valid else 400)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        if split and valid:
            split_release.clear()
            self.wfile.write(response[:-1])
            self.wfile.flush()
            split_sent.set()
            try:
                if split_release.wait(4):
                    self.wfile.write(response[-1:])
            finally:
                split_sent.clear()
        else:
            self.wfile.write(response)

    def read_bounded_body(self, limit):
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            body = bytearray()
            while True:
                size = int(self.rfile.readline(128).strip(), 16)
                if size < 0 or size > limit - len(body):
                    return
                if size == 0:
                    if self.rfile.readline(128) != b"\r\n":
                        return
                    break
                body.extend(self.rfile.read(size))
                if self.rfile.read(2) != b"\r\n":
                    return
        else:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= limit:
                return
            body = self.rfile.read(size)
        return body

    def replacement(self):
        body = self.read_bounded_body(128)
        valid = body == REPLACEMENT_OUTPUT and all(k not in self.headers for k in VALIDATORS)
        valid = valid and all(length == str(len(REPLACEMENT_OUTPUT))
                              for length in self.headers.get_all("Content-Length", []))
        if self.path == "/replacement?repeated":
            valid = valid and self.headers.get("X-Lab-Retain") == "synthetic-keep"
        response = REPLACEMENT_INPUT if valid and self.path != "/replacement-invalid" else b"{}"
        self.send_response(200 if valid else 400)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-Lab-Protected", "synthetic-header-sentinel")
        for key in VALIDATORS:
            self.send_header(key, "synthetic-stale")
            if self.path == "/replacement?repeated":
                self.send_header(key.swapcase(), "synthetic-second")
        if self.path == "/replacement?repeated":
            self.send_header("Cache-Control", "public, max-age=60")
        chunked = self.path == "/chunked-replacement"
        self.send_header("Transfer-Encoding" if chunked else "Content-Length",
                         "chunked" if chunked else str(len(response)))
        self.end_headers()
        if chunked:
            for part in (response[:5], response[5:]):
                self.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
                self.wfile.flush()
                time.sleep(0.03)
            self.wfile.write(b"0\r\n\r\n")
        else:
            self.wfile.write(response)

    def do_GET(self):
        if self.path == "/bench-split-status":
            self.send_response(200 if split_sent.is_set() else 204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.count_headers()
        self.respond()

    def count_headers(self):
        path = self.path.split("?")[0]
        if path in ("/module.wasm", "/missing.wasm"):
            with lock:
                counts["artifact_requests"] = counts.get("artifact_requests", 0) + 1
        elif path != "/stats":
            with lock:
                counts["received_headers"] = counts.get("received_headers", 0) + 1
                if path == "/probe":
                    counts["probe_headers"] = counts.get("probe_headers", 0) + 1

    def respond(self):
        path = self.path.split("?")[0]
        if path in ("/module.wasm", "/missing.wasm"):
            self.artifact(path)
            return
        if path == "/stats":
            with lock:
                body = json.dumps(counts).encode()
        else:
            with lock:
                # Count fixed categories only; never store arbitrary request paths.
                counts["received"] = counts.get("received", 0) + 1
            body = FIXTURE
        if path == "/demo":
            if self.path == "/demo?duplicate":
                body = br'{"customer":{"email":"synthetic-private","\u0065mail":"synthetic-private"}}'
            elif self.path == "/demo?marker":
                body = marker_case('{"customer":{"email":"synthetic-canary {opening_boundary}"}}',
                                   "PRIVATE KEY").encode()
            else:
                body = br'{"customer":{"name":"Example","\u0065mail":{"value":"synthetic-private"}},"count":9007199254740993}'
        if path in ("/blocked", "/chunked-blocked"):
            body = FIXTURE[:-1] + b"!"
        elif path == "/oversized":
            body = b"Z" * 4096
        elif path == "/empty":
            body = b""
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-Lab-Protected", "synthetic-header-sentinel")
        chunked = path.startswith("/chunked") or path == "/slow"
        self.send_header("Connection", "close")
        self.send_header("Transfer-Encoding" if chunked else "Content-Length",
                         "chunked" if chunked else str(len(body)))
        self.end_headers()
        try:
            if chunked:
                for part in (body[:1], body[1:]):
                    self.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
                    self.wfile.flush()
                    time.sleep(2 if path == "/slow" else 0.03)
                self.wfile.write(b"0\r\n\r\n")
            else:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True

    def artifact(self, path):
        # One explicitly mounted build artifact; never resolve a request path.
        module = Path("/module.wasm")
        available = path == "/module.wasm" and module.is_file()
        body = module.read_bytes() if available else b""
        with lock:
            key = "artifact_ok" if available else "artifact_missing"
            counts[key] = counts.get(key, 0) + 1
        self.send_response(200 if available else 404)
        self.send_header("Content-Type", "application/wasm")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True


class TimedBenchmarkHandler(Handler):
    """Local opt-in fixture. Publish only bounded slot durations on a separate control request."""

    def do_POST(self):
        if self.path == "/bench-take-handling":
            with lock:
                samples = self.server.handling_ns
                self.server.handling_ns = [None] * 256
            body = json.dumps(samples).encode("ascii")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        slots = self.headers.get_all("x-veilguard-lab-slot")
        if slots:
            if (self.path not in ("/bench-plain?8192", "/bench-edited?8192") or len(slots) != 1
                    or not re.fullmatch(r"0|[1-9][0-9]{0,2}", slots[0]) or int(slots[0]) >= 256):
                self.send_error(400)
                return
            self.handling_slot = int(slots[0])
            self.handling_start = time.perf_counter_ns()
        super().do_POST()

    def end_headers(self):
        slot = getattr(self, "handling_slot", None)
        if slot is None:
            super().end_headers()
            return
        elapsed = time.perf_counter_ns() - self.handling_start
        super().end_headers()
        # The response headers have been written and the body has yet to be sent.
        with lock:
            samples = self.server.handling_ns
            samples[slot] = elapsed if samples[slot] is None else -1
        self.handling_slot = None


class Server(ThreadingHTTPServer):
    expected_lab_fields = None

    def handle_error(self, *_):
        pass


class PrestartedServer(Server):
    """Serve the four-client experiment with four workers ready before the first accept."""

    worker_count = 4

    def __init__(self, address, handler):
        self.pool = ThreadPoolExecutor(max_workers=self.worker_count)
        super().__init__(address, handler)
        ready = threading.Barrier(self.worker_count + 1, timeout=10)
        try:
            for _ in range(self.worker_count):
                self.pool.submit(ready.wait)
            ready.wait()
        except BaseException:
            self.server_close()
            raise

    def process_request(self, request, client_address):
        self.pool.submit(self.process_request_thread, request, client_address)

    def server_close(self):
        super().server_close()
        self.pool.shutdown(wait=True)


class DualStackServer(Server):
    """Opt-in IPv6 listener, also accepting IPv4 loopback diagnostic requests."""
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prestarted", action="store_true", help="use four prestarted benchmark workers")
    mode.add_argument("--ipv6", action="store_true", help="listen on IPv6 and IPv4")
    parser.add_argument("--bench-handling", action="store_true", help="time tagged synthetic benchmark requests")
    parser.add_argument("--field-value-bytes", type=int, choices=(16, 128, 1024),
                        help="verify the eight synthetic fields on each benchmark request")
    args = parser.parse_args()
    server, address = (DualStackServer, "::") if args.ipv6 else (Server, "0.0.0.0")
    if args.prestarted:
        server = PrestartedServer
    instance = server((address, 8080), TimedBenchmarkHandler if args.bench_handling else Handler)
    if args.bench_handling:
        instance.handling_ns = [None] * 256
    if args.field_value_bytes:
        value = "synthetic-canary" * (args.field_value_bytes // 16)
        instance.expected_lab_fields = [(f"x-lab-field-{i:02}", value) for i in range(8)]
    instance.serve_forever()
