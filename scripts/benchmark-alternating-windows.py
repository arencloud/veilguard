#!/usr/bin/env python3
"""Compare grouped and alternating windows on two live, prewarmed local proxies."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import time
import traceback


def script(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = script("benchmark-sustained-release")
reuse = release.reuse
wire = script("test-policy-host")
from handshake_client import HandshakeClient
PROFILES = ("router", "retained")
SCHEDULES = ("grouped", "alternating")
EXCHANGES = 16 + 4 * 256


def layout(index):
    first = PROFILES[(index >> 1) & 1]
    setup = PROFILES[(index >> 2) & 1]
    return (SCHEDULES[::-1] if index & 1 else SCHEDULES), first, setup


def order(schedule, first):
    pair = PROFILES if first == "router" else PROFILES[::-1]
    if schedule == "alternating":
        return pair * 4
    return tuple(p for p in pair for _ in range(4))


def measure_pair(lab, module, schedule, first, setup):
    policy = reuse.phase2.removal_policy()
    original, edited = reuse.phase2.benchmark_messages(8192)
    bench = reuse.phase2.benchmark
    setup_order = PROFILES if setup == "router" else PROFILES[::-1]
    ports, clients, batches, before = {}, {}, {}, {}
    samples = []
    for p in setup_order:
        plain = p == "router"
        port = reuse.phase2.start_proxy(lab, module, "router" if plain else "phase2", 8192, policy)
        ports[p] = port
        assert lab.docker("exec", lab.proxy_names[port], "cat", "/sys/fs/cgroup/cpu.max") == "100000 100000"
        clients[p] = [HandshakeClient(lab.tls_client("client"), "full") for _ in range(4)]
        batches[p] = partial(bench.request_batch, port, path="/bench-plain?8192" if plain else "/bench-edited?8192",
                             payload=original, expected=original if plain else edited, verify_handshake=True)
        before[p] = reuse.worker.worker_clocks(lab, port, 2)

    with ThreadPoolExecutor(max_workers=4) as pool:
        for p in setup_order:
            bench.warm_clients(pool, clients[p], lambda client, count: batches[p](client, count=count))
        epoch = time.monotonic_ns()
        for p in order(schedule, first):
            start = time.monotonic_ns() - epoch
            result = bench.timed_window(pool, clients[p], lambda client, count: batches[p](client, count=count))
            end = time.monotonic_ns() - epoch
            assert result["successful_requests"] == 256
            samples.append(dict(profile=p, requests=256, p95_ms=result["latency_ms"]["p95"],
                                start_offset_ns=start, end_offset_ns=end))
    counters = {}
    for p, port in ports.items():
        cpu = reuse.worker.worker_deltas(before[p], reuse.worker.worker_clocks(lab, port, 2), scheduler_wait=True)
        for client in clients[p]:
            tls = client.context.session_stats()
            assert client.completed == tls["connect_good"] == EXCHANGES // 4 and tls["hits"] == 0
        counts = release.collect_events(lab, port, wire=wire, exchanges=EXCHANGES, filter_enabled=p == "retained")
        assert all(counts[k] == EXCHANGES for k in ("upstream_connections", "upstream_requests",
                                                    "downstream_connections", "downstream_requests"))
        counters[p] = dict(full_handshakes=EXCHANGES, **counts, **cpu)
    return dict(schedule=schedule, first=first, setup_first=setup, windows=samples, counters=counters)


def run(module):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    root = reuse.host.ROOT
    pin = json.loads((root / "tests/host/release-windows.json").read_bytes())
    digest = hashlib.sha256(module.read_bytes()).hexdigest()
    if digest != pin["wasm_sha256"]["retained_a"]:
        raise ValueError("Unexpected retained Wasm")
    (root / "tmp").mkdir(exist_ok=True)
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        block = []
        schedules, first, setup = layout(max(0, index))
        for schedule in (schedules if index >= 0 else ("preflight",)):
            lab = reuse.host.Lab(pin["envoy_image"])
            try:
                lab.start(bench_handling=True)
                lab.certificates()
                if index < 0:
                    reuse.verify(lab, module)
                    reuse.verify_body_order(lab, module)
                    release.verify_decoder(lab, module, wire)
                    print("Retained build passed enforcement and final-byte preflights.", file=sys.stderr, flush=True)
                else:
                    print(f"Round {index + 1}, {schedule}, {first} first", file=sys.stderr, flush=True)
                    block.append(measure_pair(lab, module, schedule, first, setup))
            except Exception:
                (lab.temp / "alternating-windows-failure.log").write_text(traceback.format_exc())
                raise SystemExit("Window benchmark failed. Diagnostics retained locally.") from None
            finally:
                lab.close()
        if block:
            rounds.append(block)
    settings = {k: pin[k] for k in ("envoy_image", "workers", "clients", "protocol", "mtls", "tls_version",
                "handshake_mode", "fixture_mode", "connection_mode", "load", "cpu_quota_us", "cpu_period_us",
                "memory_limit_mib", "input_bytes", "warmup_per_proxy", "timed_per_proxy", "window_count",
                "timed_per_window", "round_idle_seconds", "target_added_p95_ms")}
    return dict(format="veilguard.phase2.alternating-windows/1", synthetic_only=True, wasm_sha256=digest,
                **settings, rounds=rounds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True)
    print(json.dumps(run(parser.parse_args().retained), indent=2))
