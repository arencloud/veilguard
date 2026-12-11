#!/usr/bin/env python3
"""Measure full policy and precomputed edits with alternating traffic on warmed proxies."""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import time
import traceback

spec = importlib.util.spec_from_file_location("windows", Path(__file__).with_name("benchmark-alternating-windows.py"))
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)
fixed_body = windows.script("benchmark-fixed-body")

PAIRS = {"duplicate": ("full_a", "full_b"), "evaluation": ("fixed", "full")}


def run(modules):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    root = windows.reuse.host.ROOT
    pin = json.loads((root / "tests/host/fixed-body-repeat.json").read_bytes())
    baseline = json.loads((root / "tests/host/release-windows.json").read_bytes())
    digests = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in modules.items()}
    if digests != pin["wasm_sha256"] or baseline["envoy_image"] != pin["envoy_image"]:
        raise ValueError("Unexpected fixed-body study artifacts")
    (root / "tmp").mkdir(exist_ok=True)
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(baseline["round_idle_seconds"])
        block = []
        order = tuple(PAIRS)
        for name in (("preflight",) if index < 0 else (order[::-1] if index % 2 else order)):
            lab = windows.reuse.host.Lab(pin["envoy_image"])
            try:
                lab.start(bench_handling=True)
                lab.certificates()
                if index < 0:
                    fixed_body.verify(lab, modules)
                    print("Verified holds, edits, alternate bodies, failed writes and mixed pairs.", file=sys.stderr, flush=True)
                    continue
                lanes = PAIRS[name]
                first, setup = lanes[(index >> 1) & 1], lanes[(index >> 2) & 1]
                print(f"Round {index + 1}, {name}, {first} first", file=sys.stderr, flush=True)
                pair = windows.measure_pair(lab, modules["control"], "alternating", first, setup, profiles=lanes)
                block.append(dict(comparison=name, **pair))
            except Exception:
                (lab.temp / "alternating-fixed-body-failure.log").write_text(traceback.format_exc())
                raise SystemExit("Fixed-body benchmark failed. Diagnostics retained locally.") from None
            finally:
                lab.close()
        if block:
            rounds.append(block)
    return dict(format="veilguard.phase2.alternating-fixed-body/1", synthetic_only=True,
                wasm_sha256=digests, **windows.window_settings(baseline), rounds=rounds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("retained", "control", "fault"):
        parser.add_argument("--" + name, type=Path, required=True)
    print(json.dumps(run(vars(parser.parse_args())), indent=2))
