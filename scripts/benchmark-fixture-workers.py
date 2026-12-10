#!/usr/bin/env python3
"""Compare fresh upstream connections served by new threads or four prestarted fixture workers."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import time
import traceback

spec = importlib.util.spec_from_file_location("client_queue", Path(__file__).with_name("benchmark-client-queue.py"))
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)
reuse = bench.reuse
MODES = ("per_connection", "prestarted")
PROFILES = ("router", "retained", "router_timed", "retained_timed")
PERIOD = 100000


def run(retained):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    root = reuse.host.ROOT
    previous = json.loads((root / "tests/host/fixture-handling.json").read_bytes())
    if hashlib.sha256(retained.read_bytes()).hexdigest() != previous["wasm_sha256"]["retained"]:
        raise ValueError("Unexpected Wasm digest")
    (root / "tmp").mkdir(exist_ok=True)
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        lab = reuse.host.Lab(previous["envoy_image"])
        try:
            lanes = bench.round_order(index, PROFILES, MODES) if index >= 0 else [(m, None) for m in MODES]
            block = []
            for position, (mode, profile) in enumerate(lanes):
                start = lab.start_fixture if position else lab.start
                start(bench_handling=True, prestarted=mode == "prestarted")
                if not position:
                    lab.certificates()
                if profile is None:
                    reuse.verify(lab, retained, cpu_period_us=PERIOD)
                    reuse.verify_body_order(lab, retained, cpu_period_us=PERIOD)
                    print(f"Enforcement and final-byte checks passed, {mode}.", file=sys.stderr, flush=True)
                else:
                    print(f"Round {index + 1}, {mode}, {profile}", file=sys.stderr, flush=True)
                    stats = bench.measure_profile(lab, retained, PERIOD, profile, fixture_handling=True)
                    block.append(dict(fixture_mode=mode, profile=profile, cpu_period_us=PERIOD, **stats))
            if block:
                rounds.append(block)
        except Exception:
            (lab.temp / "fixture-workers-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Fixture comparison failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
    return {
        "format": "veilguard.phase2.fixture-workers/1", "synthetic_only": True, "envoy_image": previous["envoy_image"],
        "wasm_sha256": previous["wasm_sha256"], "fixture_modes": list(MODES), "prestarted_fixture_workers": 4,
        "workers": 2, "clients": 4, "protocol": "HTTP/1.1", "mtls": True, "connection_mode": "fresh",
        "load": "sustained", "release_period_us": PERIOD, "cpu_periods_us": [PERIOD], "cpu_limit_cores": 1,
        "memory_limit_mib": 128, "input_bytes": reuse.profile.SIZE, "warmup_per_proxy": reuse.profile.WARMUP,
        "timed_per_proxy": reuse.profile.COUNT, "round_idle_seconds": 20, "target_added_p95_ms": 2, "rounds": rounds,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().retained), indent=2))
