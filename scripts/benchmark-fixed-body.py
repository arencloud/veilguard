#!/usr/bin/env python3
"""Compare an exact 8 KiB edit with full policy evaluation on the same paired path."""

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

spec = importlib.util.spec_from_file_location("worker", Path(__file__).with_name("benchmark-worker-cpu.py"))
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
phase2 = worker.phase2
profile = worker.control.holder


def verify(lab, modules):
    original, edited = phase2.benchmark_messages(profile.SIZE)
    alternate = original.replace(b'"fixture":true', b'"fixture":null')
    assert len(alternate) == len(original) and alternate != original
    policy = phase2.removal_policy()
    ctx = lab.tls_client("client")

    def connect(host, port):
        return ctx.wrap_socket(socket.create_connection((host, port), timeout=4), server_hostname=host)

    def client(port):
        return closing(phase2.paired.h2_probe.Client("127.0.0.1", port, connect))

    def send(wire, stream, body, *, end=True, path="/bench-edited?8192"):
        wire.start(stream, body, end=end, length=len(original), path=path)

    def accepted(wire, stream):
        record = wire.records[stream]
        return record["status"] == 200 and not record["reset"] and record["body"] == edited

    for mode in ("fixed", "phase2"):
        port = phase2.start_proxy(lab, modules["control"], mode, profile.SIZE, policy)
        before = lab.received()
        with client(port) as wire:
            send(wire, 1, original[:-1], end=False)
            send(wire, 3, original)
            wire.receive([3])
            assert accepted(wire, 3) and lab.received() == before + 1
            assert not wire.records[1]["headers_seen"] and 1 not in wire.ended
            wire.finish(1, original[-1:])
            wire.receive([1])
            assert accepted(wire, 1) and lab.received() == before + 2
            send(wire, 5, alternate)
            wire.receive([5])
            if mode == "fixed":
                assert wire.denied(5) and lab.received() == before + 2
            else:
                assert accepted(wire, 5) and lab.received() == before + 3
            before = lab.received()
            send(wire, 7, original, path="/bench-edited?8192-alternate")
            wire.receive([7])
            assert lab.received() == before + 1
            if mode == "fixed":
                assert wire.denied(7)
            else:
                assert accepted(wire, 7)
        for role in ("front", "back"):
            port = phase2.start_proxy(lab, modules["fault"], mode, profile.SIZE, policy, fault_role=role)
            before = lab.received()
            with client(port) as wire:
                send(wire, 1, original)
                wire.receive([1])
                assert wire.denied(1) and lab.received() == before + int(role == "back")
                if role == "front":
                    assert wire.records[1]["edit_failure_reason"] == b"body-edit"
    for fixed_role in ("front", "back"):
        configs = [
            phase2.paired.policy(
                role, mode="json_removal", policy=policy, max_body_bytes=65536,
                schema_version="phase2.fixed-8k-lab" if role == fixed_role else "phase2.removal-alpha1",
                require_peer_identity=True, identity_source="validated_mtls_listener",
            ) for role in ("front", "back")
        ]
        port = phase2.paired.proxy(lab, modules["control"], *configs, tls=True, require_client_certificate=True)
        before = lab.received()
        result = phase2.host.request(port, "/bench-edited?8192", body=original, tls_context=ctx)
        phase2.host.denied(result)
        assert result[1].get("x-veilguard-reason") == "pair-mismatch" and lab.received() == before
    # A released guest must fail closed on the lab-only schema.
    port = phase2.start_proxy(lab, modules["retained"], "fixed", profile.SIZE, policy)
    before = lab.received()
    with client(port) as wire:
        send(wire, 1, original)
        wire.receive([1])
        assert wire.denied(1) and lab.received() == before


def run(modules):
    pin = json.loads((phase2.host.ROOT / "tests/host/dispatch.json").read_bytes())
    hashes = {k: hashlib.sha256(path.read_bytes()).hexdigest() for k, path in modules.items()}
    assert hashes["retained"] == pin["wasm_sha256"]["veilguard"] and len(set(hashes.values())) == 3
    lanes = ("router", "retained", "fixed", "full")
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        lab = phase2.host.Lab(pin["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            if index < 0:
                verify(lab, modules)
                print("Verified held headers, exact edits, alternate bodies and failed writes.", file=sys.stderr, flush=True)
                continue
            row = []
            for offset in (0, 1, 3, 2):
                lane = lanes[(index + offset) % 4]
                module = modules["control" if lane in ("fixed", "full") else "retained"]
                print(f"Fixed-body round {index + 1} {lane}", file=sys.stderr, flush=True)
                result = worker.measure(lab, module, lane, False, throttling=True)
                row.append(dict(profile=lane, **result))
            rounds.append(row)
        except Exception:
            (lab.temp / "fixed-body-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Fixed-body study failed; diagnostics retained privately.") from None
        finally:
            lab.close()
    return {
        "format": "veilguard.phase2.fixed-body/1", "synthetic_only": True, "envoy_image": pin["envoy_image"],
        "wasm_sha256": hashes, "workers": 2, "clients": 4, "fresh_mtls": True,
        "cpu_quota_us": 100000, "cpu_period_us": 100000, "memory_limit_mib": 128,
        "input_bytes": profile.SIZE, "warmup_per_proxy": profile.WARMUP, "timed_per_proxy": profile.COUNT,
        "round_idle_seconds": 20, "rounds": rounds,
    }


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Benchmark verification requires enabled assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("retained", "control", "fault"):
        parser.add_argument("--" + name, type=Path, required=True)
    print(json.dumps(run(vars(parser.parse_args())), indent=2))
