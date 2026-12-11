#!/usr/bin/env python3
"""Measure full evaluation and exact-fixture lookup inside one synthetic diagnostic Wasm."""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
import time
import traceback

spec = importlib.util.spec_from_file_location("windows", Path(__file__).with_name("benchmark-alternating-windows.py"))
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)
fixed_body = windows.script("benchmark-fixed-body")
reuse = windows.reuse
wire = windows.wire
COUNT = reuse.profile.WARMUP + reuse.profile.COUNT
DIRECTIONS = ("request", "response")
DIAGNOSTIC_PIN = "d7e418c244e9a4831d66c8ae29c6bf99b6303064998837ecb5fa093b636faed7"


def durations(values):
    ordered = sorted(values)
    return {"median": median(ordered), "p95": ordered[len(ordered) * 95 // 100 - 1]}


def parse(raw, mode):
    samples = {side: [] for side in DIRECTIONS}
    other = []
    for line in raw.splitlines():
        message = line.partition(b"wasm log ")[2].partition(b": ")[2]
        if not message.startswith(b"vg_eval"):
            other.append(line)
            continue
        match = re.fullmatch(rb"vg_eval (full|fixed) (request|response) 1 ([0-9]{1,20}) 1 ([0-9]{1,20}) 0", message)
        if not match or match[1].decode() != mode:
            raise ValueError("Invalid evaluator timing record or mode")
        clock, operation = int(match[3]), int(match[4])
        samples[match[2].decode()].append((clock, operation))
    return samples, b"\n".join(other)


def collect(lab, port, mode):
    expected = [wire.expected_event(side, "fields_removed") for side in DIRECTIONS] * COUNT
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        logs = subprocess.run(["docker", "logs", lab.proxy_names[port]], capture_output=True, check=True, timeout=10)
        samples, ordinary = parse(logs.stdout + logs.stderr, mode)
        if all(len(v) == COUNT for v in samples.values()) and ordinary.count(b"wasm log ") >= len(expected):
            wire.validate_events(ordinary, expected, timing_events=False, unordered=True)
            data = {}
            for side, pairs in samples.items():
                clock, operation = zip(*pairs)
                differences = [op - overhead for overhead, op in pairs]
                data[side] = dict(samples=len(pairs), clock_ns=durations(clock), operation_ns=durations(operation),
                                  corrected_ns=durations(differences), above_clock=sum(v > 0 for v in differences))
            return dict(reuse.connection_counts(lab, port), timings=data,
                        success_events=dict.fromkeys(DIRECTIONS, COUNT))
        time.sleep(0.05)
    raise ValueError("Incomplete evaluator timing or decision counts")


def run(modules):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    root = reuse.host.ROOT
    previous = json.loads((root / "tests/host/alternating-fixed-body.json").read_bytes())
    pins = dict(previous["wasm_sha256"], control=DIAGNOSTIC_PIN)
    hashes = {k: hashlib.sha256(path.read_bytes()).hexdigest() for k, path in modules.items()}
    if hashes != pins:
        raise ValueError("Unexpected evaluator diagnostic or preflight artifacts")
    (root / "tmp").mkdir(exist_ok=True)
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        lab = reuse.host.Lab(previous["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            if index < 0:
                fixed_body.verify(lab, modules)
                print("Verified both diagnostic modes, exact edits and header holds.", file=sys.stderr, flush=True)
                continue
            block = []
            for mode in (("fixed", "full") if index % 2 else ("full", "fixed")):
                print(f"Round {index + 1}, {mode}", file=sys.stderr, flush=True)
                stats = reuse.worker.measure(lab, modules["control"], mode, False, handshake_mode="full",
                                             collect=lambda lab, port: collect(lab, port, mode))
                assert all(stats[k] == COUNT for k in ("upstream_connections", "upstream_requests",
                                                       "downstream_connections", "downstream_requests"))
                block.append(dict(mode=mode, timings=stats["timings"], success_events=stats["success_events"],
                                  handshakes=stats["handshakes"], fixture_verified_requests=COUNT))
            rounds.append(block)
        except Exception:
            (lab.temp / "fixed-evaluation-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Evaluator benchmark failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
    settings = {k: previous[k] for k in ("envoy_image", "clients", "workers", "protocol", "mtls", "tls_version",
                "handshake_mode", "cpu_quota_us", "cpu_period_us", "memory_limit_mib", "input_bytes", "round_idle_seconds")}
    return dict(format="veilguard.phase2.fixed-evaluation/1", synthetic_only=True, wasm_sha256=hashes, **settings,
                warmup_per_proxy=reuse.profile.WARMUP, timed_per_proxy=reuse.profile.COUNT, rounds=rounds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("retained", "control", "fault"):
        parser.add_argument("--" + name, type=Path, required=True)
    print(json.dumps(run(vars(parser.parse_args())), indent=2))
