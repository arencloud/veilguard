#!/usr/bin/env python3
"""Compare the plain router, two minimal Wasm filters and the enforcing pair."""

import argparse
from functools import partial
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import time
import traceback
import urllib.request

spec = importlib.util.spec_from_file_location("worker", Path(__file__).with_name("benchmark-worker-cpu.py"))
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
ROOT = worker.phase2.host.ROOT
PROFILE = worker.control.holder


def metrics(lab, port, *, counted=False, record_ready=False):
    url = f"http://127.0.0.1:{lab.admin_ports[port]}/stats?format=json&filter=vg_dispatch_"
    with urllib.request.urlopen(url, timeout=4) as response:
        rows = json.load(response)["stats"]
    stats = {row["name"].split("vg_dispatch_", 1)[1]: row["value"] for row in rows}
    assert len(stats) == len(rows), "Ambiguous callback metrics"
    expected = PROFILE.WARMUP + PROFILE.COUNT
    ready = {role: stats.pop(role + "_ready") for role in ("front", "back")}
    assert all(v > 0 for v in ready.values()), "Missing filter activation"
    if not counted:
        assert not stats, "Scored module unexpectedly contains per-callback metrics"
        return {"ready": ready} if record_ready else {}
    for role in ("front", "back"):
        for side in ("request", "response"):
            prefix = f"{role}_{side}_"
            assert stats[prefix + "headers"] == stats[prefix + "end"] == expected
            assert stats[prefix + "body"] >= expected
    assert len(stats) == 12
    return {"callback_counts": stats}


def run(module):
    pin = json.loads((ROOT / "tests/host/approval-retained.json").read_bytes())
    probes = ROOT / "target/callback-probe"
    modules = {"veilguard": module, "dispatch": probes / "dispatch.wasm",
               "counted": probes / "dispatch-counted.wasm"}
    hashes = {k: hashlib.sha256(path.read_bytes()).hexdigest() for k, path in modules.items()}
    assert hashes["veilguard"] == pin["wasm_sha256"]["trial"] and len(set(hashes.values())) == 3
    profiles = ("router", "dispatch", "veilguard")
    rounds = []
    for index in range(7):
        if index:
            time.sleep(20)
        lab = worker.phase2.host.Lab(pin["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            if index == 0:
                # Count real callbacks on a separate proxy before scoring ordinary modules.
                print("Verifying request and response callbacks in both filters", file=sys.stderr, flush=True)
                observation = worker.measure(lab, modules["counted"], "dispatch", False,
                                             collect=partial(metrics, counted=True))
                counts = observation["callback_counts"]
                continue
            # Each order occurs once. Every profile occupies each position twice.
            shift = (index - 1) % 3
            order = profiles[shift:] + profiles[:shift]
            row = []
            for name in (order if index % 2 else order[::-1]):
                print(f"Dispatch study round {index} {name}", file=sys.stderr, flush=True)
                collect = metrics if name == "dispatch" else None
                result = worker.measure(lab, modules.get(name, module), name, False, throttling=True,
                                        collect=collect)
                row.append(dict(profile=name, **result))
            rounds.append(row)
        except Exception:
            (lab.temp / "dispatch-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Dispatch study failed; diagnostics retained privately.") from None
        finally:
            lab.close()
    return {
        "format": "veilguard.phase2.dispatch/1", "synthetic_only": True, "envoy_image": pin["envoy_image"],
        "wasm_sha256": hashes, "workers": 2, "clients": 4, "fresh_mtls": True,
        "cpu_quota_us": 100000, "cpu_period_us": 100000, "memory_limit_mib": 128,
        "input_bytes": PROFILE.SIZE, "warmup_per_proxy": PROFILE.WARMUP, "timed_per_proxy": PROFILE.COUNT,
        "round_idle_seconds": 20, "diagnostic_callback_counts": counts, "rounds": rounds,
    }


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Benchmark verification requires enabled assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue-module", type=Path, required=True, help="Retained ordinary VeilGuard Wasm")
    args = parser.parse_args()
    print(json.dumps(run(args.queue_module), indent=2))
