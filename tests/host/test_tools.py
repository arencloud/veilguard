"""Synthetic tests for private dump review and the optional dual-stack fixture."""
import copy
import http.client
import importlib.util
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
PRIVATE = "SYNTHETIC_PRIVATE_CONFIGURATION"


def envelope():
    extensions = []
    for role in ("front", "back"):
        typed = json.loads((ROOT / "tests/host/fixtures/host-contract.json").read_text())
        typed["config"].pop("allow_on_headers_stop_iteration", None)
        typed["config"]["configuration"] = {
            "@type": "type.googleapis.com/google.protobuf.StringValue",
            "value": json.dumps({"schema_version": "phase1.v1alpha2", "mode": "deny",
                                 "direction": "both", "max_body_bytes": 64,
                                 "max_active_streams": 8, "buffer_timeout_ms": 1500,
                                 "acknowledge_lab_only": True,
                                 "pair": {"role": role, "revision": "lab-1"}})}
        extensions.append({"ecds_filter": {"name": role, "typed_config": typed}})
    listener = {"filter_chains": [{"filters": [{"typed_config": {
        "http_filters": [{"name": r, "config_discovery": {}} for r in ("front", "back")]
    }}]}]}
    return {"pair_names": ["front", "back"], "config_dump": {"configs": [
        {"@type": "type.googleapis.com/envoy.admin.v3.EcdsConfigDump", "ecds_filters": extensions},
        {"@type": "type.googleapis.com/envoy.admin.v3.ListenersConfigDump",
         "dynamic_listeners": [{"name": PRIVATE, "active_state": {"listener": listener}}]}
    ]}}


class SyntheticCertificates(unittest.TestCase):
    def test_clock_skew_expiry_and_tls_purpose(self):
        spec = importlib.util.spec_from_file_location("host", ROOT / "scripts/test-host.py")
        host = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(host)
        with tempfile.TemporaryDirectory() as work:
            host.ROOT = Path(work)
            (host.ROOT / "tmp").mkdir()
            lab = host.Lab("")
            lab.certificates()
            now = int(time.time())
            for name, purpose in (("client", "sslclient"), ("server", "sslserver"), ("no-spiffe", "sslclient")):
                for offset, valid in ((-360, False), (-120, True), (0, True), (86400, False)):
                    with self.subTest(name=name, offset=offset):
                        result = subprocess.run(["openssl", "verify", "-attime", str(now + offset), "-purpose", purpose,
                                                 "-CAfile", "ca.pem", name + ".pem"], cwd=lab.tls, capture_output=True)
                        self.assertEqual(result.returncode == 0, valid)


class DumpReview(unittest.TestCase):
    def run_check(self, document, code):
        raw = document if isinstance(document, str) else json.dumps(document)
        result = subprocess.run(["python3", str(ROOT / "scripts/check-pair-dump.py")],
                                input=raw, text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, code)
        self.assertNotIn(PRIVATE, result.stdout + result.stderr)
        return result

    def test_active_chain_required_and_warming_chain_cannot_substitute(self):
        doc = envelope()
        self.run_check(doc, 0)
        listener = doc["config_dump"]["configs"][1]["dynamic_listeners"][0]
        listener["warming_state"] = listener.pop("active_state")
        result = self.run_check(doc, 3)
        self.assertEqual(json.loads(result.stdout)["active_chains_checked"], 0)

    def test_every_selected_active_chain_is_checked(self):
        doc = envelope()
        listeners = doc["config_dump"]["configs"][1]["dynamic_listeners"]
        broken = copy.deepcopy(listeners[0])
        broken["active_state"]["listener"]["filter_chains"][0]["filters"][0]["typed_config"]["http_filters"].pop()
        listeners.append(broken)
        self.run_check(doc, 3)

    def test_ambiguous_and_malformed_inputs_never_echo_values(self):
        for raw in (PRIVATE, json.dumps(envelope()).replace('"pair_names":', '"pair_names":[],"pair_names":'),
                    json.dumps({"pair_names": [[], {}], "config_dump": {}})):
            self.run_check(raw, 2)


class FixtureFamilies(unittest.TestCase):
    @unittest.skipUnless(socket.has_dualstack_ipv6(), "dual-stack socket unavailable")
    def test_same_synthetic_server_responds_on_both_loopback_families(self):
        spec = importlib.util.spec_from_file_location("fixture", ROOT / "tests/host/fixture.py")
        fixture = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixture)
        server = fixture.DualStackServer(("::", 0), fixture.Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            for host in ("127.0.0.1", "::1"):
                client = http.client.HTTPConnection(host, server.server_port, timeout=2)
                client.request("POST", "/safe", body=fixture.FIXTURE)
                response = client.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), fixture.FIXTURE)
                client.close()
        finally:
            server.shutdown()
            server.server_close()
            worker.join()


class PartialResponseEvidence(unittest.TestCase):
    def test_reset_cannot_erase_already_observed_headers_or_body(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        spec = importlib.util.spec_from_file_location("probe", ROOT / "tests/host/probe.py")
        probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(probe)

        class Partial(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                self.send_response(200)
                self.send_header("X-Lab-Protected", "synthetic")
                self.send_header("Content-Length", str(len(probe.FIXTURE)))
                self.end_headers()
                self.wfile.write(probe.FIXTURE[:7])
                self.close_connection = True

        server = ThreadingHTTPServer(("127.0.0.1", 0), Partial)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            result = probe.observe("127.0.0.1", port=server.server_port)
            self.assertEqual(result["status"], 200)
            self.assertTrue(result["protected_header"])
            self.assertEqual(result["observed_body_bytes"], 7)
            self.assertFalse(result["body_is_sanitized"])
            self.assertTrue(result["transport_error"])
        finally:
            server.shutdown()
            server.server_close()
            worker.join()


if __name__ == "__main__":
    unittest.main()
