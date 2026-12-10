#!/usr/bin/env python3
"""Score ordinary sustained router/filter pairs and independently observe queue releases."""

import argparse
from functools import partial
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import time
import traceback

spec = importlib.util.spec_from_file_location("release", Path(__file__).with_name("benchmark-response-release.py"))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
reuse = release.reuse


def round_order(index):
    # Cross block order and the direction of each pair over eight rounds.
    scored = ("retained", "router") if index & 2 else ("router", "retained")
    observed = ("diagnostic", "reference_router") if index & 4 else ("reference_router", "diagnostic")
    return observed + scored if index & 1 else scored + observed


def event_order(index):
    lanes = ("router", "retained", "source_control", "trial")
    return tuple(lanes[(index + shift) % 4] for shift in (0, 1, 3, 2))


def collect_events(lab, port, *, wire, exchanges, filter_enabled):
    counts = reuse.connection_counts(lab, port)
    n = exchanges if filter_enabled else 0
    expected = [wire.expected_event(side, "fields_removed") for side in ("request", "response")] * n
    # Four concurrent clients can interleave the records from different streams.
    # Check every byte and multiplicity after both the CPU and client snapshots.
    wire.assert_events(lab, port, expected, unordered=True)
    return dict(counts, success_events={"request": n, "response": n})


def run(retained, diagnostic=None, *, trial=None, source_control=None):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    pin = json.loads((reuse.host.ROOT / "tests/host/queue-workers-450.json").read_bytes())
    exchanges = reuse.profile.WARMUP + reuse.profile.COUNT
    if trial is None:
        modules = {"retained": retained, "diagnostic": diagnostic}
        pins = pin["wasm_sha256"]
        study = "sustained-release"
        order = round_order
        summarize = partial(release.stream_stats, joined=True, queue_timing=True)
        collectors = {"diagnostic": partial(reuse.collect_stream_stats, summarize=summarize)}
    else:
        modules = {"retained": retained, "source_control": source_control, "trial": trial}
        pins = {"retained": pin["wasm_sha256"]["retained"],
                "source_control": "176ccc283c39b31d72c6d1118df3842b27c4a7280d4dcd6c534f8147d8277cd9",
                "trial": "46bbd9247e9b8981c8c29c07abfc09a6f72db3d95e30b01e1bd3f5b1b0008eec"}
        study = "success-events"
        order = event_order
        spec = importlib.util.spec_from_file_location("wire", Path(__file__).with_name("test-policy-host.py"))
        wire = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wire)
        collectors = {lane: partial(collect_events, wire=wire, exchanges=exchanges, filter_enabled=lane != "router")
                      for lane in order(0)}
    digests = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in modules.items()}
    assert digests == pins, "Unexpected Wasm digest"
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        lab = reuse.host.Lab(pin["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            if index < 0:
                for module in modules.values():
                    reuse.verify(lab, module)
                    reuse.verify_body_order(lab, module)
                print("Filter builds passed enforcement and final-byte preflights.", file=sys.stderr, flush=True)
                continue
            block = []
            for lane in order(index):
                print(f"Round {index + 1}, {lane}", file=sys.stderr, flush=True)
                observe = lane == "diagnostic"
                profile = "router" if lane in ("router", "reference_router") else "retained"
                result = reuse.worker.measure(
                    lab, modules.get(lane, retained), profile, False, workers=2, throttling=True,
                    collect=collectors.get(lane, reuse.connection_counts),
                    access_log=release.logger(True) if observe else None,
                )
                assert all(result[key] == exchanges for key in
                           ("upstream_connections", "upstream_requests", "downstream_connections", "downstream_requests"))
                block.append(dict(profile=lane, **result))
            rounds.append(block)
        except Exception:
            (lab.temp / "sustained-release-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Sustained release benchmark failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
    return {"format": f"veilguard.phase2.{study}/1", "synthetic_only": True, "envoy_image": pin["envoy_image"],
            "wasm_sha256": digests, "workers": 2, "clients": 4, "protocol": "HTTP/1.1", "mtls": True,
            "connection_mode": "fresh", "load": "sustained", "cpu_quota_us": 100000, "cpu_period_us": 100000,
            "memory_limit_mib": 128, "input_bytes": reuse.profile.SIZE, "warmup_per_proxy": reuse.profile.WARMUP,
            "timed_per_proxy": reuse.profile.COUNT, "round_idle_seconds": 20, "target_added_p95_ms": 2, "rounds": rounds}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True)
    experiment = parser.add_mutually_exclusive_group(required=True)
    experiment.add_argument("--diagnostic", type=Path)
    experiment.add_argument("--event-trial", type=Path)
    parser.add_argument("--source-control", type=Path, help="Ordinary module built at the event trial revision")
    args = parser.parse_args()
    if (args.event_trial is None) != (args.source_control is None):
        parser.error("--event-trial and --source-control must be supplied together")
    print(json.dumps(run(args.retained, args.diagnostic, trial=args.event_trial, source_control=args.source_control), indent=2))
