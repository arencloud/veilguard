#!/usr/bin/env python3
"""Measure the synthetic header barrier with an identical verified edit in both lanes."""

import argparse
from contextlib import closing
import hashlib
import importlib.util
import json
from pathlib import Path
import socket
import sys
import time
import traceback
import urllib.request

spec = importlib.util.spec_from_file_location("worker", Path(__file__).with_name("benchmark-worker-cpu.py"))
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
phase2 = worker.phase2
profile = worker.control.holder


def wait_for(predicate):
    deadline = time.monotonic() + 1
    while not predicate():
        if time.monotonic() >= deadline:
            raise TimeoutError("Synthetic wire boundary was not observed")
        time.sleep(0.005)


def verify(lab, modules):
    original, edited = phase2.benchmark_messages(profile.SIZE)
    path = "/bench-edited?8192"
    policy = phase2.removal_policy()
    tls = lab.tls_client("client")

    def connect(host, port):
        return tls.wrap_socket(socket.create_connection((host, port), timeout=4), server_hostname=host)

    def accepted(wire, stream):
        record = wire.records[stream]
        return record["status"] == 200 and not record["reset"] and record["body"] == edited

    def gate(action):
        request = urllib.request.Request(f"http://127.0.0.1:{lab.fixture_port}/bench-split-{action}",
                                         method="POST" if action == "release" else "GET")
        with urllib.request.urlopen(request, timeout=1) as response:
            return response.status

    for mode in ("fixed", "early_headers"):
        early = mode == "early_headers"
        port = phase2.start_proxy(lab, modules["control"], mode, profile.SIZE, policy)
        with closing(phase2.paired.h2_probe.Client("127.0.0.1", port, connect)) as wire:
            # One independent stream completes while the first lacks its final byte.
            before = lab.received()
            wire.start(1, original[:-1], end=False, length=len(original), path=path)
            wire.start(3, original, length=len(original), path=path)
            wire.receive([3])
            assert accepted(wire, 3) and 1 not in wire.ended
            wait_for(lambda: lab.received() == before + 1 + int(early))
            wire.finish(1, original[-1:])
            wire.receive([1])
            assert accepted(wire, 1) and lab.received() == before + 2

            # Corrupt only the final byte, after observing the header boundary.
            before = lab.received()
            wire.start(5, original[:-1], end=False, length=len(original), path=path)
            if early:
                wait_for(lambda: lab.received() == before + 1)
            wire.finish(5, b"!")
            wire.receive([5])
            assert wire.denied(5) and lab.received() == before + int(early)

            # The fixture physically withholds the final response byte until released.
            wait_for(lambda: gate("status") == 204)
            wire.start(7, original, length=len(original), path=path + "-split")
            try:
                wait_for(lambda: gate("status") == 200)
                wire.start(9, original, length=len(original), path=path)
                wire.receive([9])
                assert accepted(wire, 9)
                if early:
                    wire.receive_until(lambda: wire.records[7]["headers_seen"])
                assert wire.records[7]["headers_seen"] == early
                assert not wire.records[7]["body"] and 7 not in wire.ended
            finally:
                assert gate("release") == 204
            wire.receive([7])
            assert accepted(wire, 7)

            # The upstream returns a different valid JSON body with the same length.
            # An early 200 header is possible, but the body must never be accepted.
            before = lab.received()
            wire.start(11, original, length=len(original), path=path + "-alternate")
            wire.receive([11])
            rejected = wire.records[11]
            assert lab.received() == before + 1 and not accepted(wire, 11)
            assert wire.denied(11) or (early and rejected["reset"] and not rejected["body"])

    # A mixed pair must deny even when the revision and JSON policy are identical.
    for role in ("front", "back"):
        configs = [
            phase2.paired.policy(
                side, mode="json_removal", policy=policy, max_body_bytes=65536,
                schema_version="phase2.early-headers-8k-lab" if side == role else "phase2.fixed-8k-lab",
                require_peer_identity=True, identity_source="validated_mtls_listener",
            ) for side in ("front", "back")
        ]
        port = phase2.paired.proxy(lab, modules["control"], *configs, tls=True, require_client_certificate=True)
        before = lab.received()
        result = phase2.host.request(port, path, body=original, tls_context=tls)
        phase2.host.denied(result)
        assert result[1].get("x-veilguard-reason") == "pair-mismatch" and lab.received() == before
    port = phase2.start_proxy(lab, modules["retained"], "early_headers", profile.SIZE, policy)
    before = lab.received()
    phase2.host.denied(phase2.host.request(port, path, body=original, tls_context=tls))
    assert lab.received() == before


def run(modules):
    pin = json.loads((phase2.host.ROOT / "tests/host/fixed-body.json").read_bytes())
    hashes = {k: hashlib.sha256(path.read_bytes()).hexdigest() for k, path in modules.items()}
    assert hashes["retained"] == pin["wasm_sha256"]["retained"] and hashes["control"] != hashes["retained"]
    lanes = ("router", "retained", "fixed", "early_headers")
    rounds = []
    idle_seconds = 20
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(idle_seconds)
        lab = phase2.host.Lab(pin["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            if index < 0:
                verify(lab, modules)
                print("Verified split requests and responses, exact edits and pair isolation.", file=sys.stderr, flush=True)
                continue
            row = []
            for offset in (0, 1, 3, 2):
                lane = lanes[(index + offset) % len(lanes)]
                module = modules["retained" if lane in ("retained", "router") else "control"]
                print(f"Header hold round {index + 1} {lane}", file=sys.stderr, flush=True)
                result = worker.measure(lab, module, lane, False, throttling=True)
                row.append(dict(profile=lane, **result))
            rounds.append(row)
        except Exception:
            (lab.temp / "header-hold-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Header-hold study failed; diagnostics retained privately.") from None
        finally:
            lab.close()
    return {
        "format": "veilguard.phase2.header-hold/1", "synthetic_only": True, "envoy_image": pin["envoy_image"],
        "wasm_sha256": hashes, "workers": 2, "clients": 4, "fresh_mtls": True,
        "cpu_quota_us": 100000, "cpu_period_us": 100000, "memory_limit_mib": 128,
        "input_bytes": profile.SIZE, "warmup_per_proxy": profile.WARMUP, "timed_per_proxy": profile.COUNT,
        "round_idle_seconds": idle_seconds, "rounds": rounds,
    }


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Benchmark verification requires enabled assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("retained", "control"):
        parser.add_argument("--" + name, type=Path, required=True)
    print(json.dumps(run(vars(parser.parse_args())), indent=2))
