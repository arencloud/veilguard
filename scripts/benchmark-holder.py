#!/usr/bin/env python3
"""Measure JSON evaluation and approval-to-resume latency on the synthetic 8 KiB profile."""

import argparse
import hashlib
import importlib.util
import json
import re
import statistics
import subprocess
import sys
import time
import traceback
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "phase2", Path(__file__).with_name("benchmark-phase2.py")
)
phase2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(phase2)
ROOT = phase2.host.ROOT
SIZE = 8192
WARMUP = 16
COUNT = 256


def timings(lab, port):
    log = subprocess.run(
        ["docker", "logs", lab.proxy_names[port]],
        capture_output=True,
        check=True,
        timeout=15,
    )
    return summarize_timings(log.stdout + log.stderr)


def summarize_timings(raw):
    records = {"request": [], "response": []}
    decisions = dict.fromkeys(records, 0)
    for line in raw.splitlines():
        if b"wasm log " not in line:
            continue
        _, separator, message = line.split(b"wasm log ", 1)[1].partition(b": ")
        assert separator, "Unexpected guest diagnostic"
        if message.startswith(b"{"):
            event = json.loads(message)
            direction = event["direction"]
            assert direction in decisions and event == {
                "schema_version": "v1alpha1",
                "direction": direction,
                "action": "redact",
                "reason": "fields_removed",
            }
            decisions[direction] += 1
        else:
            match = re.fullmatch(
                rb"vg_bench (request|response) ([0-9]+) ([0-9]+) (tick|queue)", message
            )
            assert match, "Unexpected timing diagnostic"
            records[match[1].decode()].append((int(match[2]), int(match[3]), match[4]))
    assert all(n == COUNT + WARMUP for n in decisions.values()), (
        "Incomplete decision record"
    )
    result = {}
    for direction, pairs in records.items():
        assert len(pairs) == COUNT + WARMUP, "Incomplete timing sample"
        samples = pairs[WARMUP:]
        stats = {"queue_releases": sum(item[2] == b"queue" for item in samples)}
        for name, durations in zip(
            ("evaluate_us", "approval_to_resume_us"),
            zip(*(item[:2] for item in samples)),
            strict=True,
        ):
            ordered = sorted(durations)
            stats[name] = {
                "median": statistics.median(ordered),
                "p95": ordered[int(COUNT * 0.95) - 1],
            }
        result[direction] = stats
    return result


def cpu_us(lab, port):
    data = lab.docker("exec", lab.proxy_names[port], "cat", "/sys/fs/cgroup/cpu.stat")
    return int(dict(line.split() for line in data.splitlines())["usage_usec"])


def run(lab, qualified):
    pin = json.loads((ROOT / "tests/mesh/phase2-candidate.json").read_bytes())[
        "wasm_sha256"
    ]
    modules = {
        "qualified": qualified,
        "wakeup": ROOT / "dist/veilguard-wakeup.wasm",
        "wakeup_timing": ROOT / "dist/veilguard-wakeup-timing.wasm",
        "fast_poll": ROOT / "dist/veilguard-fast-poll.wasm",
        "timing": ROOT / "dist/veilguard-timing.wasm",
        "fast_poll_timing": ROOT / "dist/veilguard-fast-poll-timing.wasm",
    }
    hashes = {
        k: hashlib.sha256(path.read_bytes()).hexdigest() for k, path in modules.items()
    }
    assert hashes["qualified"] == pin, "Wrong qualified module"
    assert len(set(hashes.values())) == len(modules)
    policy = phase2.removal_policy()
    original, edited = phase2.benchmark_messages(SIZE)
    rows = []
    # Rotate through all four positions. Timed binaries run separately to
    # keep clock, property and log calls out of the end-to-end comparison.
    order = ["router", "qualified", "fast_poll", "wakeup"]
    rounds = [order[i:] + order[:i] for i in range(len(order))]
    rounds.append(["timing", "fast_poll_timing"] + ["wakeup_timing"] * len(order))
    for names in rounds:
        for name in names:
            print(f"Measuring {name}", file=sys.stderr, flush=True)
            plain = name == "router"
            port = phase2.start_proxy(
                lab,
                modules.get(name, qualified),
                "router" if plain else "phase2",
                SIZE,
                policy,
            )
            contexts = [lab.tls_client("client") for _ in range(4)]
            before = cpu_us(lab, port)
            time.sleep(2)
            idle = cpu_us(lab, port) - before
            start = cpu_us(lab, port)
            sample = phase2.benchmark.measure(
                port,
                contexts,
                ("/bench-plain?" if plain else "/bench-edited?") + str(SIZE),
                original,
                original if plain else edited,
            )
            used = cpu_us(lab, port) - start
            assert sample["successful_requests"] == COUNT
            row = {
                "profile": name,
                **sample,
                **phase2.memory(lab, port),
                "idle_2s_cgroup_cpu_us": idle,
                "warmup_and_load_cgroup_cpu_us": used,
            }
            if name.endswith("timing"):
                row["stages"] = timings(lab, port)
            rows.append(row)
            lab.docker("stop", "--time", "1", lab.proxy_names[port])
    return {
        "format": "veilguard.phase2.holder-benchmark/1",
        "envoy_image": lab.image,
        "wasm_sha256": hashes,
        "input_bytes": SIZE,
        "clients": 4,
        "workers": 2,
        "proxy_cpus": 1,
        "memory_limit_mib": 128,
        "fresh_mtls": True,
        "warmup_per_run": WARMUP,
        "samples_per_run": COUNT,
        "runs": rows,
    }


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Benchmark verification requires enabled assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qualified-module", type=Path, required=True)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    lab = phase2.host.Lab(args.image)
    try:
        lab.start()
        lab.certificates()
        print(json.dumps(run(lab, args.qualified_module), indent=2))
    except Exception:
        (lab.temp / "holder-benchmark-failure.log").write_text(traceback.format_exc())
        raise SystemExit("Benchmark failed; diagnostics retained privately.") from None
    finally:
        lab.close()
