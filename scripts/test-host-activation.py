#!/usr/bin/env python3
"""Synthetic artifact and activation checks; no cluster or registry access.

Direct Envoy remote loading is used only to exercise its checksum boundary with
NACK-on-cache-miss enabled. It does not model Istio's OCI downloader.
"""
import argparse
from collections import Counter
import hashlib
import importlib.util
import json
from pathlib import Path
import threading
import time
import traceback
import urllib.request

spec = importlib.util.spec_from_file_location("host", Path(__file__).with_name("test-host.py"))
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)
NEGATIVE = host.FIXTURE[:-1] + b"!"


def wait_for(predicate, message, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError(message)


def fixture_stats(lab):
    with urllib.request.urlopen(f"http://127.0.0.1:{lab.fixture_port}/stats", timeout=2) as response:
        return json.load(response)


def worker_connections(lab, port):
    with urllib.request.urlopen(
        f"http://127.0.0.1:{lab.admin_ports[port]}/stats?format=json", timeout=2
    ) as response:
        stats = json.load(response)["stats"]
    return [next((s["value"] for s in stats
                  if s.get("name") == f"listener.0.0.0.0_8080.worker_{worker}.downstream_cx_total"), 0)
            for worker in (0, 1)]


def remote_code(digest, missing=False):
    return {"remote": {
        "http_uri": {"uri": "http://fixture:8080/" + ("missing.wasm" if missing else "module.wasm"),
                     "cluster": "fixture", "timeout": "2s"},
        "sha256": digest, "retry_policy": {"num_retries": 0}}}


class NegativeTraffic:
    """Bounded request generators; store only fixed counts and exception classes."""
    def __init__(self, port):
        self.port = port
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.counts = Counter()
        self.threads = []

    def run(self):
        while not self.stop.is_set():
            try:
                result = host.request(self.port, path="/probe", body=NEGATIVE)
                host.denied(result)
                key = "http_denial" if result[0] else "connection_closed"
            except TimeoutError:
                key = "timeout"
            except Exception:
                key = "failed_check"
                self.stop.set()
            with self.lock:
                self.counts[key] += 1
            if self.stop.wait(0.02):
                break

    def __enter__(self):
        self.threads = [threading.Thread(target=self.run) for _ in range(2)]
        for thread in self.threads:
            thread.start()
        return self

    def snapshot(self):
        with self.lock:
            return dict(self.counts)

    def progress(self):
        before = self.snapshot().get("http_denial", 0)
        wait_for(lambda: self.snapshot().get("http_denial", 0) >= before + 12,
                 "Negative traffic did not receive enough HTTP denials")
        assert not self.snapshot().get("failed_check", 0), "Negative traffic escaped or returned unexpected data"

    def __exit__(self, exc_type, *_):
        self.stop.set()
        for thread in self.threads:
            thread.join(timeout=6)
            assert not thread.is_alive(), "Traffic generator did not stop"
        if exc_type is None:
            assert not self.snapshot().get("failed_check", 0), "Negative traffic boundary failed"


def sample_policy(lab, port, allowed, reason=None):
    """Homogeneous fresh connections must exercise both worker counters.

    Called without background traffic so worker activity can be attributed to
    this policy sample, rather than an unrelated probe on another worker.
    """
    before = worker_connections(lab, port)
    for attempt in range(100):
        result = host.request(port, body=host.FIXTURE)
        if allowed:
            assert result[0] == 200 and result[2] == host.FIXTURE, "Expected fixture policy on every sampled connection"
        else:
            host.denied(result)
            assert result[0] in (403, 500, 503), "Expected an HTTP denial, not an unreachable proxy"
            if reason is not None:
                assert result[1].get("x-veilguard-reason") == reason, "The expected guest policy did not handle the request"
        if attempt >= 11:
            after = worker_connections(lab, port)
            if all(a > b for a, b in zip(after, before)):
                return
    raise AssertionError("Policy samples did not exercise both workers")


def activation(lab, wasm):
    digest = hashlib.sha256(wasm.read_bytes()).hexdigest()
    # Prove the recipient counts rejected candidates when the proxy is absent.
    before_canary = fixture_stats(lab).get("probe_headers", 0)
    assert host.request(lab.fixture_port, path="/probe", body=NEGATIVE)[0] == 200
    probe_baseline = fixture_stats(lab).get("probe_headers", 0)
    assert probe_baseline == before_canary + 1
    bad = remote_code("0" * 64)
    port = lab.proxy(host.config("request"), wasm, dynamic=True, workers=2,
                     code=bad, initial_extension=False, fixed_ports=True)
    sample_policy(lab, port, allowed=False)
    observations = {}
    with NegativeTraffic(port) as traffic:
        traffic.progress()
        rejected = lab.extension_stat(port, "update_rejected")
        fetched = fixture_stats(lab).get("artifact_ok", 0)
        lab.update_extension(port, host.config("request"), "bad-digest", code=bad)
        wait_for(lambda: lab.extension_stat(port, "update_rejected") > rejected,
                 "Cold remote update was not rejected")
        wait_for(lambda: fixture_stats(lab).get("artifact_ok", 0) > fetched,
                 "Checksum test did not receive an actual module download")
        traffic.progress()
        # Retry a changed config after the download. The mismatched checksum must
        # not make the module executable from the remote cache.
        lab.update_extension(port, host.config("request", max_body_bytes=65), "bad-retry", code=bad)
        traffic.progress()
        host.denied(host.request(port, body=host.FIXTURE))
        observations["bad_digest"] = traffic.snapshot()
    sample_policy(lab, port, allowed=False)

    good = remote_code(digest)
    with NegativeTraffic(port) as traffic:
        traffic.progress()
        fetched = fixture_stats(lab).get("artifact_ok", 0)
        lab.update_extension(port, host.config("request"), "good-cold", code=good)
        wait_for(lambda: fixture_stats(lab).get("artifact_ok", 0) > fetched,
                 "Recovery did not fetch the same module under its correct checksum")
        # NACK-on-cache-miss fills the cache in the background. A distinct config
        # resubmission is required; metadata alone is not an activation signal.
        for attempt in range(30):
            lab.update_extension(port, host.config("request", max_body_bytes=66 + attempt),
                                 f"good-cached-{attempt}", code=good)
            time.sleep(0.1)
            result = host.request(port, body=host.FIXTURE)
            if result[0] == 200 and result[2] == host.FIXTURE:
                break
            host.denied(result)
        else:
            raise AssertionError("Verified module did not activate after cache fill")
        traffic.progress()
        observations["verified_activation"] = traffic.snapshot()
    sample_policy(lab, port, allowed=True)

    with NegativeTraffic(port) as traffic:
        traffic.progress()
        missing_before = fixture_stats(lab).get("artifact_missing", 0)
        rejected = lab.extension_stat(port, "update_rejected")
        # Unique cache key is essential: a known-good hash may be served from
        # cache without contacting the deliberately missing URL.
        lab.update_extension(port, host.config(mode="deny"), "missing-artifact",
                             code=remote_code("1" * 64, missing=True))
        wait_for(lambda: fixture_stats(lab).get("artifact_missing", 0) > missing_before,
                 "Missing artifact endpoint was not contacted")
        wait_for(lambda: lab.extension_stat(port, "update_rejected") > rejected,
                 "Missing-artifact update did not reject")
        traffic.progress()
        observations["rejected_update"] = traffic.snapshot()
    # The rejected stricter policy did not replace the working fixture policy.
    sample_policy(lab, port, allowed=True)

    local = {"local": {"filename": "/lab/module.wasm"}}
    with NegativeTraffic(port) as traffic:
        traffic.progress()
        lab.update_extension(port, host.config(unrecognized=True), "invalid-policy", code=local)
        lab.wait_extension_version(port, "invalid-policy")
        result = host.request(port, body=host.FIXTURE)
        host.denied(result)
        assert result[1].get("x-veilguard-reason") == "request-rejected"
        traffic.progress()
        lab.update_extension(port, host.config(mode="deny"), "deny-restored", code=local)
        lab.wait_extension_version(port, "deny-restored")
        result = host.request(port, body=host.FIXTURE)
        host.denied(result)
        assert result[1].get("x-veilguard-reason") == "deny-mode"
        traffic.progress()
        # Restart this owned lab container while the negative probes continue.
        name = lab.proxy_names[port]
        lab.docker("restart", "--time", "1", name)
        assert lab.port(name, 8080) == port, "Lab restart changed the sampled port"
        lab.wait_ready(lab.admin_ports[port], "/ready")
        traffic.progress()
        observations["invalid_policy_rollback_restart"] = traffic.snapshot()
    sample_policy(lab, port, allowed=False, reason="deny-mode")
    assert fixture_stats(lab).get("probe_headers", 0) == probe_baseline, "A rejected candidate reached the recipient"
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--wasm", type=Path, default=host.ROOT / "dist/veilguard.wasm")
    args = parser.parse_args()
    (host.ROOT / "tmp").mkdir(exist_ok=True)
    lab = host.Lab(args.image)
    try:
        lab.start(args.wasm)
        observations = activation(lab, args.wasm)
        (lab.temp / "activation-summary.json").write_text(json.dumps(observations, indent=2))
        print("Activation checks passed: absent configuration, checksum mismatch, verified recovery,")
        print("missing artifact, invalid policy, rollback and restart under sampled traffic on two workers.")
        print("No rejected probe headers reached the synthetic recipient.")
    except Exception:
        (lab.temp / "failure.log").write_text(traceback.format_exc())
        raise
    finally:
        lab.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("Activation host tests failed:", type(error).__name__, "(inspect local tmp/ host logs)")
        raise SystemExit(1) from None
