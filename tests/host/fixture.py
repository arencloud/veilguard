"""Synthetic HTTP fixture for host tests, never a deployed application service.

Only fixed laboratory data is returned. Request values and server errors are not
logged. This Python standard-library tool is not part of the Rust application.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FIXTURE = b'{"fixture":"veilguard-phase1"}'
counts = {}
lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_POST(self):
        # Count on header arrival, before waiting for any request body.
        self.count_headers()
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

    def do_GET(self):
        self.count_headers()
        self.respond()

    def count_headers(self):
        if self.path.split("?")[0] != "/stats":
            with lock:
                counts["received_headers"] = counts.get("received_headers", 0) + 1

    def respond(self):
        path = self.path.split("?")[0]
        if path == "/stats":
            with lock:
                body = json.dumps(counts).encode()
        else:
            with lock:
                # Count fixed categories only; never store arbitrary request paths.
                counts["received"] = counts.get("received", 0) + 1
            body = FIXTURE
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


class Server(ThreadingHTTPServer):
    def handle_error(self, *_):
        pass


if __name__ == "__main__":
    Server(("0.0.0.0", 8080), Handler).serve_forever()
