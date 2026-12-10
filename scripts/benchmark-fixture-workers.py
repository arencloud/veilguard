#!/usr/bin/env python3
"""Compare upstream fixture workers or proxy CPU quotas under sustained fresh mTLS."""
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


def run(retained, *, cpu_quota=False):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    root = reuse.host.ROOT
    previous = json.loads((root / "tests/host/fixture-handling.json").read_bytes())
    if hashlib.sha256(retained.read_bytes()).hexdigest() != previous["wasm_sha256"]["retained"]:
        raise ValueError("Unexpected Wasm digest")
    (root / "tmp").mkdir(exist_ok=True)
    settings = [("per_connection", n) for n in (1, 2)] if cpu_quota else [(m, 1) for m in MODES]
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        lab = reuse.host.Lab(previous["envoy_image"])
        try:
            lanes = bench.round_order(index, PROFILES, settings) if index >= 0 else [(s, None) for s in settings]
            block = []
            for position, ((mode, limit), profile) in enumerate(lanes):
                label = f"{mode}, {limit}-CPU quota"
                start = lab.start_fixture if position else lab.start
                start(bench_handling=True, prestarted=mode == "prestarted")
                if not position:
                    lab.certificates()
                if profile is None:
                    reuse.verify(lab, retained, cpu_period_us=PERIOD, cpu_limit=limit)
                    reuse.verify_body_order(lab, retained, cpu_period_us=PERIOD, cpu_limit=limit)
                    print(f"Enforcement and final-byte checks passed, {label}.", file=sys.stderr, flush=True)
                else:
                    print(f"Round {index + 1}, {label}, {profile}", file=sys.stderr, flush=True)
                    stats = bench.measure_profile(lab, retained, PERIOD, profile, fixture_handling=True, cpu_limit=limit)
                    if cpu_quota:
                        stats["cpu_limit_cores"] = limit
                    block.append(dict(fixture_mode=mode, profile=profile, cpu_period_us=PERIOD, **stats))
            if block:
                rounds.append(block)
        except Exception:
            (lab.temp / "fixture-workers-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Fixture comparison failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
    if cpu_quota:
        study = {"format": "veilguard.phase2.cpu-headroom/1", "cpu_limits_cores": [n for _, n in settings],
                 "release_cpu_limit_cores": 1, "fixture_mode": "per_connection"}
    else:
        study = {"format": "veilguard.phase2.fixture-workers/1", "fixture_modes": list(MODES),
                 "prestarted_fixture_workers": 4, "cpu_limit_cores": 1}
    return {
        **study, "synthetic_only": True, "envoy_image": previous["envoy_image"],
        "wasm_sha256": previous["wasm_sha256"],
        "workers": 2, "clients": 4, "protocol": "HTTP/1.1", "mtls": True, "connection_mode": "fresh",
        "load": "sustained", "release_period_us": PERIOD, "cpu_periods_us": [PERIOD],
        "memory_limit_mib": 128, "input_bytes": reuse.profile.SIZE, "warmup_per_proxy": reuse.profile.WARMUP,
        "timed_per_proxy": reuse.profile.COUNT, "round_idle_seconds": 20, "target_added_p95_ms": 2, "rounds": rounds,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True)
    parser.add_argument("--cpu-quota", action="store_true", help="compare one and two CPUs on the per-connection fixture")
    args = parser.parse_args()
    print(json.dumps(run(args.retained, cpu_quota=args.cpu_quota), indent=2))
