#!/usr/bin/env python3
"""Measure selected SDK calls and compare ordinary guests on synthetic sustained traffic."""

import argparse
from functools import partial
import hashlib
import importlib.util
import json
from itertools import permutations
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback

spec = importlib.util.spec_from_file_location("worker", Path(__file__).with_name("benchmark-worker-cpu.py"))
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
ROOT = worker.phase2.host.ROOT
GROUPS = ("header_identity_read", "header_write", "body_buffer", "pair_state_queue")
APPROVAL_GROUPS = GROUPS[:3] + ("state_read", "state_write", "abort_state", "wake_queue", "record_bytes")
BODY_OPERATIONS = ("clock_pair", "read_input", "write_edit", "read_back")
BODY_GROUPS = tuple(f"{side}_{op}" for side in ("request", "response") for op in BODY_OPERATIONS)
EXCHANGES = worker.control.holder.WARMUP + worker.control.holder.COUNT


def totals(raw, approval=False, *, body=False):
    names = APPROVAL_GROUPS if approval else GROUPS
    pattern = rb"vg_approval(?: [0-9]+){17}" if approval else rb"vg_calls(?: [0-9]+){9}"
    if body:
        names = BODY_GROUPS
        pattern = rb"vg_body (request|response)(?: [0-9]+){9}"
    groups = {name: {"calls": 0, "elapsed_ns": 0} for name in names}
    decisions = {"request": 0, "response": 0}
    for line in raw.splitlines():
        if b"wasm log " not in line:
            continue
        _, sep, message = line.split(b"wasm log ", 1)[1].partition(b": ")
        assert sep
        if message.startswith(b"{"):
            event = json.loads(message)
            side = event["direction"]
            assert side in decisions and event == {
                "schema_version": "v1alpha1", "direction": side,
                "action": "redact", "reason": "fields_removed",
            }
            decisions[side] += 1
        else:
            assert re.fullmatch(pattern, message), "Unexpected diagnostic"
            fields = message.split()
            batch_names = names
            if body:
                side = fields[1].decode("ascii")
                batch_names = [f"{side}_{op}" for op in BODY_OPERATIONS]
            *pairs, invalid = map(int, fields[2:] if body else fields[1:])
            assert invalid == 0, "Invalid clock interval"
            for index, name in enumerate(batch_names):
                groups[name]["calls"] += pairs[2 * index]
                groups[name]["elapsed_ns"] += pairs[2 * index + 1]
    return groups, decisions


def collect(lab, port, *, approval=False, body=False):
    # Flushes run on the 10 ms VM timer. Require complete body calls plus a
    # stable second observation after all request and response decisions.
    deadline = time.monotonic() + 5
    previous = None
    while time.monotonic() < deadline:
        time.sleep(0.05)
        logs = subprocess.run(["docker", "logs", lab.proxy_names[port]],
                              capture_output=True, check=True, timeout=10)
        groups, decisions = totals(logs.stdout + logs.stderr, approval, body=body)
        complete = (all(group["calls"] == EXCHANGES for group in groups.values()) if body
                    else groups["body_buffer"]["calls"] == 6 * EXCHANGES)
        if (all(n == EXCHANGES for n in decisions.values())
                and complete
                and all(group["calls"] > 0 for group in groups.values())
                and groups == previous):
            return {"hostcalls": groups}
        previous = groups
    raise ValueError("Incomplete hostcall observations")


def run(baseline, diagnostic, trial, approval=False, *, header_writes=False):
    base_hash = hashlib.sha256(baseline.read_bytes()).hexdigest()
    if header_writes:
        approval = True
        pin = json.loads((ROOT / "tests/host/approval-retained.json").read_bytes())
        expected = pin["wasm_sha256"]["trial"]
    elif approval:
        pin = json.loads((ROOT / "tests/host/hostcall-comparison.json").read_bytes())
        expected = pin["wasm_sha256"]["trial"]
    else:
        pin = json.loads((ROOT / "tests/host/worker-cpu-trial.json").read_bytes())
        expected = pin["trial_wasm_sha256"]
    assert base_hash == expected, "Unexpected ordinary baseline module"
    observe = partial(collect, approval=approval)
    files = {"baseline": baseline, "diagnostic": diagnostic}
    if trial:
        files["trial"] = trial
    hashes = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in files.items()}
    assert len(set(hashes.values())) == len(files)
    lanes = ("router", "baseline", "diagnostic", "trial" if trial else "second_router")
    rounds = []
    for index in range(8 if header_writes else 4):
        if index:
            time.sleep(20)
        lab = worker.phase2.host.Lab(pin["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            row = {}
            for offset in (0, 1, 3, 2):
                lane = lanes[(index + offset) % 4]
                print(f"Hostcall study round {index + 1} {lane}", file=sys.stderr, flush=True)
                row[lane] = worker.measure(
                    lab, files.get(lane, baseline), "router" if lane == "second_router" else lane,
                    False, collect=observe if lane == "diagnostic" else None, throttling=header_writes,
                )
            rounds.append(row)
        except Exception:
            (lab.temp / "hostcall-study-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Hostcall study failed; diagnostics retained privately.") from None
        finally:
            lab.close()
    return {
        "format": "veilguard.phase2.hostcalls/2" if approval else "veilguard.phase2.hostcalls/1", "synthetic_only": True, "envoy_image": pin["envoy_image"],
        "wasm_sha256": hashes, "workers": 2, "clients": 4, "fresh_mtls": True,
        "cpu_quota_us": 100000, "cpu_period_us": 100000, "memory_limit_mib": 128,
        "input_bytes": worker.control.holder.SIZE, "warmup_per_proxy": worker.control.holder.WARMUP,
        "timed_per_proxy": worker.control.holder.COUNT, "rounds": rounds,
    }


def run_body(baseline, diagnostic):
    pin = json.loads((ROOT / "tests/host/header-hold.json").read_bytes())
    modules = {"retained": baseline, "diagnostic": diagnostic}
    hashes = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in modules.items()}
    assert hashes["retained"] == pin["wasm_sha256"]["retained"] and hashes["diagnostic"] != hashes["retained"]
    rounds = []
    for index, order in enumerate(permutations(("router", "retained", "diagnostic"))):
        if index:
            time.sleep(20)
        lab = worker.phase2.host.Lab(pin["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            row = []
            for lane in order:
                print(f"Body timing round {index + 1} {lane}", file=sys.stderr, flush=True)
                result = worker.measure(lab, modules.get(lane, baseline), lane, False, throttling=True,
                                        collect=partial(collect, body=True) if lane == "diagnostic" else None)
                row.append(dict(profile=lane, **result))
            rounds.append(row)
        except Exception:
            (lab.temp / "body-timing-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Body timing study failed; diagnostics retained privately.") from None
        finally:
            lab.close()
    return {
        "format": "veilguard.phase2.body-timing/1", "synthetic_only": True, "envoy_image": pin["envoy_image"],
        "wasm_sha256": hashes, "workers": 2, "clients": 4, "fresh_mtls": True,
        "cpu_quota_us": 100000, "cpu_period_us": 100000, "memory_limit_mib": 128,
        "input_bytes": worker.control.holder.SIZE, "warmup_per_proxy": worker.control.holder.WARMUP,
        "timed_per_proxy": worker.control.holder.COUNT, "round_idle_seconds": 20, "rounds": rounds,
    }


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Benchmark verification requires enabled assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--diagnostic", required=True, type=Path,
                        help="Instrumented sibling of the trial, or of the baseline when running without a trial")
    parser.add_argument("--trial", type=Path)
    parser.add_argument("--approval", action="store_true", help="Split state reads, writes, abort checks, queue operations and guest record construction")
    parser.add_argument("--header-writes", action="store_true", help="Compare the retained build and a header-write trial over eight balanced rounds")
    parser.add_argument("--body-buffers", action="store_true", help="Measure the three body operations in each direction")
    args = parser.parse_args()
    if args.body_buffers:
        if args.approval or args.header_writes or args.trial:
            parser.error("--body-buffers uses only --baseline and --diagnostic")
        print(json.dumps(run_body(args.baseline, args.diagnostic), indent=2))
        sys.exit(0)
    if args.header_writes and args.trial is None:
        parser.error("--header-writes requires an ordinary --trial module")
    print(json.dumps(run(args.baseline, args.diagnostic, args.trial, args.approval,
                         header_writes=args.header_writes), indent=2))
