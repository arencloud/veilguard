#!/usr/bin/env python3
"""Measure the 8 KiB queue build and a plain-router control under matched schedules."""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import statistics
import sys
import traceback


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


holder = load_script("benchmark-holder")
tail = load_script("benchmark-tail")
phase2 = holder.phase2


def cpu_counters(lab, port):
    raw = lab.docker("exec", lab.proxy_names[port], "cat", "/sys/fs/cgroup/cpu.stat")
    values = dict(line.split() for line in raw.splitlines())
    fields = ("usage_usec", "nr_periods", "nr_throttled", "throttled_usec")
    return {key: int(values[key]) for key in fields}


def client_summary(rows):
    assert len(rows) == holder.WARMUP + holder.COUNT
    timed = sorted(rows[holder.WARMUP:], key=lambda row: row["total"])
    split = len(timed) * 95 // 100
    slow = timed[split:]
    post_tls = sorted(row["total"] - row["tcp"] - row["tls"] for row in timed)
    means = {
        key: round(statistics.mean(row[key] for row in slow), 1)
        for key in ("tcp", "tls", "total")
    }
    means["post_tls"] = round(
        statistics.mean(row["total"] - row["tcp"] - row["tls"] for row in slow), 1
    )
    return {"post_tls_p95_us": post_tls[split - 1], "slowest_n": len(slow), "slowest_mean_us": means}


def control_round(
    lab, module, policy, messages, comparison, method, order, profile_client
):
    original, edited = messages
    lanes = {}
    p95 = {}
    samples = {}
    before = {}
    diagnostics = {}

    def client_batch(port, context, path, original, expected, count):
        rows = [
            tail.client_exchange(port, context, path, original, expected)[1]
            for _ in range(count)
        ]
        # Each completed pool batch precedes the next window, including warmup.
        samples[port].extend(rows)
        return [row["total"] / 1000 for row in rows]

    batch_fn = client_batch if profile_client else phase2.benchmark.request_batch

    def finish(profile):
        port, contexts, *_ = lanes[profile]
        if profile_client:
            after = cpu_counters(lab, port)
            diagnostics[profile] = {
                **client_summary(samples.pop(port)),
                "cpu_stat_delta": {key: value - before[port][key] for key, value in after.items()},
            }
        for context in contexts:
            stats = context.session_stats()
            assert stats["connect_good"] == (holder.WARMUP + holder.COUNT) // 4
            assert stats["hits"] == 0, "Expected fresh TLS handshakes"
        name = lab.proxy_names[port]
        lab.docker("rm", "-f", name)
        lab.containers.remove(name)

    for profile in order:
        editing = profile == "wakeup"
        port = phase2.start_proxy(
            lab, module, "phase2" if editing else "router", holder.SIZE, policy
        )
        lanes[profile] = (
            port,
            [lab.tls_client("client") for _ in range(4)],
            "/bench-edited?8192" if editing else "/bench-plain?8192",
            original,
            edited if editing else original,
        )
        if profile_client:
            samples[port] = []
            before[port] = cpu_counters(lab, port)
        if method == "separate":
            result = phase2.benchmark.measure(*lanes[profile], batch_fn=batch_fn)
            assert result["successful_requests"] == holder.COUNT
            p95[profile] = result["latency_ms"]["p95"]
            finish(profile)
    if method == "alternating":
        p95 = tail.alternating_p95(batch_fn, lanes, order)
        for profile in order:
            finish(profile)
    result = {
        "first": order[0],
        "p95_ms": p95,
        "delta_ms": round(p95[comparison] - p95["router"], 3),
    }
    if profile_client:
        result["diagnostics"] = diagnostics
    return result


def run_control(lab, module, profile_client):
    root = holder.phase2.host.ROOT
    mesh = json.loads((root / "tests/mesh/phase2-wakeup-acceptance.json").read_bytes())
    digest = hashlib.sha256(module.read_bytes()).hexdigest()
    assert digest == mesh["candidate_wasm_sha256"], "Expected the mesh-qualified queue build"
    previous = json.loads((root / "tests/host/tail-benchmark.json").read_bytes())
    assert lab.image == previous["envoy_image"], "Expected the original benchmark Envoy image"
    policy = holder.phase2.removal_policy()
    messages = holder.phase2.benchmark_messages(holder.SIZE)
    rounds = []
    # Balance method order, comparison order and the first proxy across four rounds.
    for index in range(4):
        methods = ("separate", "alternating") if index % 2 == 0 else ("alternating", "separate")
        comparisons = ("second_router", "wakeup") if index < 2 else ("wakeup", "second_router")
        rows = {}
        for method in methods:
            rows[method] = {}
            for comparison in comparisons:
                order = ("router", comparison) if index in (0, 3) else (comparison, "router")
                print(f"Control study round {index + 1} {method} {comparison}", file=sys.stderr, flush=True)
                rows[method][comparison] = control_round(
                    lab, module, policy, messages, comparison, method, order, profile_client
                )
        rounds.append(rows)
    return {
        "format": "veilguard.phase2.router-control/1",
        "synthetic_only": True,
        "envoy_image": lab.image,
        "candidate_wasm_sha256": digest,
        "input_bytes": holder.SIZE,
        "clients": 4,
        "workers": 2,
        "proxy_cpus": 1,
        "memory_limit_mib": 128,
        "fresh_mtls": True,
        "warmup_per_proxy": holder.WARMUP,
        "timed_per_proxy": holder.COUNT,
        "rounds": rounds,
    }


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Benchmark verification requires enabled assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue-module", type=Path, required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--profile", action="store_true", help="Collect client timing and cgroup counters")
    args = parser.parse_args()
    lab = phase2.host.Lab(args.image)
    try:
        lab.start()
        lab.certificates()
        result = run_control(lab, args.queue_module, args.profile)
        print(json.dumps(result, indent=2))
    except Exception:
        (lab.temp / "router-control-failure.log").write_text(traceback.format_exc())
        raise SystemExit("Benchmark failed; diagnostics retained privately.") from None
    finally:
        lab.close()
