#!/usr/bin/env python3
"""Compare timed exchanges with cgroup throttle-accounting updates in local Envoy."""

import argparse
from contextlib import contextmanager
from functools import partial
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import select
from statistics import median
import subprocess
import sys
import time
import traceback

spec = importlib.util.spec_from_file_location("worker", Path(__file__).with_name("benchmark-worker-cpu.py"))
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
host = worker.phase2.host
PERIOD_NS = 2_000_000
PHASES = ("tcp", "tls", "post_tls")


def expected_hits(requests, windows, start, end):
    """Expected count under a uniform circular shift, preserving durations and window spacing."""
    span = end - start
    if not windows:
        return 0.0
    merged = []
    for left, right in windows:
        left, right = max(start, left), min(end, right)
        if left >= right:
            continue
        if merged and left <= merged[-1][1]:
            merged[-1][1] = max(right, merged[-1][1])
        else:
            merged.append([left, right])
    if not merged:
        return 0.0
    gaps = [b[0] - a[1] for a, b in zip(merged, merged[1:])]
    gaps.append(merged[0][0] - start + end - merged[-1][1])
    return sum(1 - sum(max(0, gap - (b - a)) for gap in gaps) / span for a, b in requests)


def analyze(requests, samples, offset, batch_throttled_us, *, phases=False):
    lo, hi = offset  # Local perf_counter_ns minus sampler monotonic_ns.
    assert 0 <= hi - lo <= PERIOD_NS, "Clock uncertainty exceeded sampling period"
    assert len(requests) == worker.control.holder.COUNT
    assert all(len(r) == (4 if phases else 2) and all(a < b for a, b in zip(r, r[1:])) for r in requests)
    assert len(samples) >= 2 and all(a <= b and counter >= 0 for a, b, counter in samples)
    start, end = min(r[0] for r in requests), max(r[-1] for r in requests)
    assert samples[0][1] + hi <= start and samples[-1][0] + lo >= end, "Incomplete trace coverage"
    assert samples[-1][2] - samples[0][2] >= batch_throttled_us >= 0, "Inconsistent proxy counter"
    mid = (lo + hi) // 2
    windows, gaps = [], []
    for (a, b, previous), (c, d, current) in zip(samples, samples[1:]):
        assert a < c and b <= c and current >= previous, "Counter or clock moved backwards"
        if a + lo < end and start < d + hi:
            gaps.append(d - a)  # Outer span includes the time spent reading both counter snapshots.
            if current > previous:
                windows.append((a, d))
    assert gaps
    central = [(a + mid, b + mid) for a, b in windows]

    def hits(interval, left_offset, right_offset):
        a, b = interval
        return any(left + left_offset < b and a < right + right_offset for left, right in windows)

    def totals(intervals):
        return {"requests": len(intervals), "hits": sum(hits(i, mid, mid) for i in intervals),
                "hits_all_offsets": sum(hits(i, hi, lo) for i in intervals),
                "hits_any_offset": sum(hits(i, lo, hi) for i in intervals),
                "duration_matched_expected_hits": round(expected_hits(intervals, central, start, end), 3)}

    def cohort(group):
        whole = [(r[0], r[-1]) for r in group]
        result = totals(whole)
        if phases:
            by_phase = {}
            masks = [tuple(hits(interval, mid, mid) for interval in zip(r, r[1:])) for r in group]
            assert all(any(mask) == hits(interval, mid, mid) for mask, interval in zip(masks, whole))
            for index, name in enumerate(PHASES):
                intervals = [(r[index], r[index + 1]) for r in group]
                by_phase[name] = dict(totals(intervals),
                                      elapsed_ns=sum(b - a for a, b in intervals),
                                      exclusive_hits=sum(mask[index] and sum(mask) == 1 for mask in masks))
            result.update(phases=by_phase, multiple_phase_hits=sum(sum(mask) > 1 for mask in masks),
                          elapsed_ns=sum(b - a for a, b in whole))
            assert sum(p["elapsed_ns"] for p in by_phase.values()) == result["elapsed_ns"]
        return result

    ordered = sorted(requests, key=lambda x: (x[-1] - x[0], x[0]))
    split = len(ordered) * 95 // 100
    return {"clock_bound_width_us": round((hi - lo) / 1000, 3),
            "read_windows": len(gaps), "changed_windows": len(windows),
            "gap_p50_us": round(median(gaps) / 1000, 3),
            "gap_p95_us": round(sorted(gaps)[math.ceil(.95 * len(gaps)) - 1] / 1000, 3),
            "gap_max_us": round(max(gaps) / 1000, 3),
            "slowest": cohort(ordered[split:]), "other": cohort(ordered[:split])}


class Sampler:
    def __init__(self, process, phases=False):
        self.phases = phases
        self.process = process
        self.requests = []

    def reply(self, command=None):
        if command:
            self.process.stdin.write((command + "\n").encode())
            self.process.stdin.flush()
        deadline = time.monotonic() + 10
        data = bytearray()
        while len(data) < 1_000_000:
            delay = deadline - time.monotonic()
            if delay <= 0 or not select.select([self.process.stdout], [], [], delay)[0]:
                raise TimeoutError("Sampler response timed out")
            chunk = os.read(self.process.stdout.fileno(), 65536)
            if not chunk:
                raise RuntimeError("Sampler closed before reply")
            data.extend(chunk)
            if data.endswith(b"\n"):
                return data.rstrip()
        raise ValueError("Sampler response too large")

    def clock_bound(self):
        bounds = []
        for _ in range(16):
            start = time.perf_counter_ns()
            remote = int(self.reply("clock"))
            end = time.perf_counter_ns()
            bounds.append((start - remote, end - remote))
        return min(bounds, key=lambda p: p[1] - p[0])

    def timed_batch(self, port, context, path, payload, expected, count):
        if not self.phases:
            return worker.phase2.benchmark.request_batch(port, context, path, payload, expected, count,
                                                        intervals=self.requests)
        boundaries = []
        for _ in range(count):
            worker.control.tail.client_exchange(port, context, path, payload, expected, boundaries=boundaries)
        self.requests.extend(boundaries)
        return [(r[-1] - r[0]) / 1e6 for r in boundaries]

    def summarize(self, sample, batch_throttled_us):
        durations = sorted(r[-1] - r[0] for r in self.requests)
        assert round(durations[int(len(durations) * .95) - 1] / 1e6, 3) == sample["latency_ms"]["p95"]
        return analyze(self.requests, self.samples, self.offset, batch_throttled_us, phases=self.phases)


@contextmanager
def observe(lab, target, *, phases=False):
    name = target + "-clock"
    helper = host.ROOT / "tests/host/quota_sampler.py"
    command = ["docker", "run", "--rm", "-i", "--name", name, "--network", "none", "--read-only",
               "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pid=container:" + target,
               "--cgroupns=host", "-v", str(helper) + ":/sampler.py:ro", host.FIXTURE_IMAGE,
               "python", "-B", "/sampler.py", str(PERIOD_NS)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            sampler = Sampler(process, phases)
            assert sampler.reply() == b"ready"
            before = sampler.clock_bound()
            assert sampler.reply("start") == b"sampling"
            yield sampler
            sampler.samples = json.loads(sampler.reply("stop"))
            after = sampler.clock_bound()
            sampler.offset = min(before[0], after[0]), max(before[1], after[1])
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
            lab.docker("rm", "-f", name, check=False)


def run(module, *, phases=False):
    pin = json.loads((host.ROOT / "tests/host/scheduler-wait.json").read_bytes())
    digest = hashlib.sha256(module.read_bytes()).hexdigest()
    assert digest == pin["wasm_sha256"], "Unexpected retained module"
    lanes = (("router", False), ("retained", False), ("router", True), ("retained", True))
    observer = partial(observe, phases=phases)
    rounds = []
    for n in range(8):
        if n:
            time.sleep(20)
        lab = host.Lab(pin["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            row = []
            for shift in (0, 1, 3, 2):
                profile, sampling = lanes[(n + shift) % 4]
                print(f"Throttle windows round {n+1}: {profile}, sampling {sampling}", file=sys.stderr, flush=True)
                result = worker.measure(lab, module, profile, False, throttling=True,
                                        observer=observer if sampling else None)
                row.append(dict(profile=profile, sampling=sampling, **result))
            rounds.append(row)
        except Exception:
            (lab.temp / "throttle-windows-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Throttle window study failed; diagnostics retained privately.") from None
        finally:
            lab.close()
    return {"format": "veilguard.phase2.throttle-phases/1" if phases else "veilguard.phase2.throttle-windows/1", "synthetic_only": True, "envoy_image": pin["envoy_image"],
            "wasm_sha256": digest, "workers": 2, "clients": 4, "fresh_mtls": True,
            "cpu_quota_us": 100000, "cpu_period_us": 100000, "memory_limit_mib": 128,
            "sample_target_us": PERIOD_NS // 1000, "input_bytes": worker.control.holder.SIZE,
            "warmup_per_proxy": worker.control.holder.WARMUP, "timed_per_proxy": worker.control.holder.COUNT,
            "round_idle_seconds": 20, "rounds": rounds}


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for the benchmark wire and timing checks.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue-module", type=Path, required=True)
    parser.add_argument("--phases", action="store_true", help="Split sampled requests at TCP and TLS completion")
    args = parser.parse_args()
    print(json.dumps(run(args.queue_module, phases=args.phases), indent=2))
