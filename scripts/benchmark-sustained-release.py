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


def run(retained, diagnostic):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    pin = json.loads((reuse.host.ROOT / "tests/host/queue-workers-450.json").read_bytes())
    digests = {name: hashlib.sha256(path.read_bytes()).hexdigest()
               for name, path in (("retained", retained), ("diagnostic", diagnostic))}
    assert digests == pin["wasm_sha256"], "Unexpected Wasm digest"
    summarize = partial(release.stream_stats, joined=True, queue_timing=True)
    observed_counts = partial(reuse.collect_stream_stats, summarize=summarize)
    exchanges = reuse.profile.WARMUP + reuse.profile.COUNT
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        lab = reuse.host.Lab(pin["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            if index < 0:
                for module in (retained, diagnostic):
                    reuse.verify(lab, module)
                    reuse.verify_body_order(lab, module)
                print("Both builds passed enforcement and final-byte preflights.", file=sys.stderr, flush=True)
                continue
            block = []
            for lane in round_order(index):
                print(f"Round {index + 1}, {lane}", file=sys.stderr, flush=True)
                observe = lane == "diagnostic"
                profile = "router" if lane in ("router", "reference_router") else "retained"
                result = reuse.worker.measure(
                    lab, diagnostic if observe else retained, profile, False, workers=2, throttling=True,
                    collect=observed_counts if observe else reuse.connection_counts,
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
    return {"format": "veilguard.phase2.sustained-release/1", "synthetic_only": True, "envoy_image": pin["envoy_image"],
            "wasm_sha256": digests, "workers": 2, "clients": 4, "protocol": "HTTP/1.1", "mtls": True,
            "connection_mode": "fresh", "load": "sustained", "cpu_quota_us": 100000, "cpu_period_us": 100000,
            "memory_limit_mib": 128, "input_bytes": reuse.profile.SIZE, "warmup_per_proxy": reuse.profile.WARMUP,
            "timed_per_proxy": reuse.profile.COUNT, "round_idle_seconds": 20, "target_added_p95_ms": 2, "rounds": rounds}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True)
    parser.add_argument("--diagnostic", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.retained, args.diagnostic), indent=2))
