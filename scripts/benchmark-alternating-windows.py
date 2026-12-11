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
ROUTERS = ("router_a", "router_b")
SCHEDULES = ("grouped", "alternating")
EXCHANGES = 16 + 4 * 256
PROXY_CONFIG = {"router": "router", "router_a": "router", "router_b": "router", "dispatch": "dispatch",
                "retained": "phase2", "full": "phase2", "full_a": "phase2", "full_b": "phase2", "fixed": "fixed"}


def layout(index):
    first = PROFILES[(index >> 1) & 1]
    setup = PROFILES[(index >> 2) & 1]
    return (SCHEDULES[::-1] if index & 1 else SCHEDULES), first, setup


def warmed_order(index, profiles):
    # Reverse the four startup/initial-leader combinations in the second block.
    position = index if index < 4 else 7 - index
    return profiles[position // 2], profiles[position % 2]


def order(schedule, first, profiles=PROFILES):
    pair = profiles if first == profiles[0] else profiles[::-1]
    if schedule == "alternating":
        return pair * 4
    if schedule == "switch-leader":
        # Match early and late positions: the initial leader leads pairs 1 and 4.
        return pair + pair[::-1] + pair[::-1] + pair
    if schedule == "grouped":
        return tuple(p for p in pair for _ in range(4))
    raise ValueError("Unknown window schedule")


def scheduler_snapshot(lab, port):
    worker = reuse.worker
    command = worker.WORKER_CLOCKS + 'echo cpu.stat\ncat /sys/fs/cgroup/cpu.stat'
    raw = lab.docker("exec", lab.proxy_names[port], "sh", "-c", command)
    tasks, cpu = raw.split("cpu.stat\n")
    values = dict(line.split() for line in cpu.splitlines())
    return worker.parse_worker_clocks(tasks, 2), {key: int(values[key]) for key in
                                                ("nr_periods", "nr_throttled", "throttled_usec")}


def measure_pair(lab, module, schedule, first, setup, *, profiles=PROFILES, dispatch_module=None, dispatch_metrics=None,
                 read_evaluation=None, window_scheduler=False):
    policy = reuse.phase2.removal_policy()
    original, edited = reuse.phase2.benchmark_messages(8192)
    bench = reuse.phase2.benchmark
    setup_order = profiles if setup == profiles[0] else profiles[::-1]
    ports, clients, batches = {}, {}, {}
    samples = []
    observations, warmup_timings = {}, {}
    for p in setup_order:
        profile = PROXY_CONFIG[p]
        plain = profile in ("router", "dispatch")
        artifact = dispatch_module if p == "dispatch" else module
        port = reuse.phase2.start_proxy(lab, artifact, profile, 8192, policy)
        ports[p] = port
        assert lab.docker("exec", lab.proxy_names[port], "cat", "/sys/fs/cgroup/cpu.max") == "100000 100000"
        clients[p] = [HandshakeClient(lab.tls_client("client"), "full") for _ in range(4)]
        batches[p] = partial(bench.request_batch, port, path="/bench-plain?8192" if plain else "/bench-edited?8192",
                             payload=original, expected=original if plain else edited, verify_handshake=True)
    before = {p: reuse.worker.worker_clocks(lab, port, 2) for p, port in ports.items()}

    with ThreadPoolExecutor(max_workers=4) as pool:
        for p in setup_order:
            bench.warm_clients(pool, clients[p], lambda client, count: batches[p](client, count=count))
        if read_evaluation:
            for p in setup_order:
                observations[p] = read_evaluation(lab, ports[p], p, 16)
                warmup_timings[p] = observations[p]["timings"]
        epoch = time.monotonic_ns()
        for p in order(schedule, first, profiles):
            if window_scheduler:
                observation_start = time.monotonic_ns() - epoch
                workers_before, quota_before = scheduler_snapshot(lab, ports[p])
            start = time.monotonic_ns() - epoch
            result = bench.timed_window(pool, clients[p], lambda client, count: batches[p](client, count=count))
            end = time.monotonic_ns() - epoch
            if window_scheduler:
                workers_after, quota_after = scheduler_snapshot(lab, ports[p])
                observation_end = time.monotonic_ns() - epoch
            assert result["successful_requests"] == 256
            samples.append(dict(profile=p, requests=256, p95_ms=result["latency_ms"]["p95"],
                                start_offset_ns=start, end_offset_ns=end))
            if window_scheduler:
                delta = {key: quota_after[key] - quota_before[key] for key in quota_before}
                assert 0 <= delta["nr_throttled"] <= delta["nr_periods"] and delta["throttled_usec"] >= 0
                samples[-1]["scheduler"] = dict(
                    start_offset_ns=observation_start, end_offset_ns=observation_end, **delta,
                    **reuse.worker.worker_deltas(workers_before, workers_after, scheduler_wait=True))
            if read_evaluation:
                observations[p] = read_evaluation(lab, ports[p], p, 256)
                samples[-1]["timings"] = observations[p]["timings"]
    after = {p: reuse.worker.worker_clocks(lab, port, 2) for p, port in ports.items()}
    counters = {}
    for p, port in ports.items():
        cpu = reuse.worker.worker_deltas(before[p], after[p], scheduler_wait=True)
        for client in clients[p]:
            tls = client.context.session_stats()
            assert client.completed == tls["connect_good"] == EXCHANGES // 4 and tls["hits"] == 0
        if read_evaluation:
            counts = dict(reuse.connection_counts(lab, port), success_events=observations[p]["success_events"])
        else:
            counts = release.collect_events(lab, port, wire=wire, exchanges=EXCHANGES,
                                            filter_enabled=PROXY_CONFIG[p] in ("phase2", "fixed"))
        assert all(counts[k] == EXCHANGES for k in ("upstream_connections", "upstream_requests",
                                                    "downstream_connections", "downstream_requests"))
        counters[p] = dict(full_handshakes=EXCHANGES, **counts, **cpu)
        if p == "dispatch":
            counters[p].update(dispatch_metrics(lab, port, record_ready=True))
    pair = dict(schedule=schedule, first=first, setup_first=setup, windows=samples, counters=counters)
    if read_evaluation:
        pair["warmup_timings"] = warmup_timings
    return pair


def window_settings(pin):
    return {k: pin[k] for k in ("envoy_image", "workers", "clients", "protocol", "mtls", "tls_version",
                "handshake_mode", "fixture_mode", "connection_mode", "load", "cpu_quota_us", "cpu_period_us",
                "memory_limit_mib", "input_bytes", "warmup_per_proxy", "timed_per_proxy", "window_count",
                "timed_per_window", "round_idle_seconds", "target_added_p95_ms")}


def run(module, *, router_control=False, dispatch_dir=None, switch_leader=False, matched_switch=False,
        window_scheduler=False):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    if window_scheduler and not matched_switch:
        raise ValueError("Per-window scheduler measurements require the matched comparison")
    if (dispatch_dir is not None and (router_control or switch_leader)
            or matched_switch and (router_control or switch_leader or dispatch_dir is not None)):
        raise ValueError("Select one comparison schedule")
    root = reuse.host.ROOT
    pin = json.loads((root / "tests/host/release-windows.json").read_bytes())
    digest = hashlib.sha256(module.read_bytes()).hexdigest()
    if digest != pin["wasm_sha256"]["retained_a"]:
        raise ValueError("Unexpected retained Wasm")
    dispatch_module = None
    dispatch_metrics = None
    extra = {}
    if dispatch_dir is not None:
        pins = json.loads((root / "tests/host/dispatch.json").read_bytes())["wasm_sha256"]
        dispatch_module = dispatch_dir / "dispatch.wasm"
        counted_module = dispatch_dir / "dispatch-counted.wasm"
        hashes = {k: hashlib.sha256(path.read_bytes()).hexdigest() for k, path in
                  (("dispatch", dispatch_module), ("counted", counted_module))}
        if dict(hashes, veilguard=digest) != pins:
            raise ValueError("Unexpected callback control modules")
        extra["probe_sha256"] = hashes
        dispatch_metrics = script("benchmark-dispatch").metrics
    (root / "tmp").mkdir(exist_ok=True)
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        block = []
        schedules, first, setup = layout(max(0, index))
        if dispatch_module is not None:
            comparisons = (("router", "dispatch"), ("dispatch", "retained"))
            cases = [("alternating", p) for p in (comparisons[::-1] if index & 1 else comparisons)]
        elif matched_switch:
            setup, first = warmed_order(max(0, index), PROFILES)
            comparisons = (PROFILES, ROUTERS) if index % 2 else (ROUTERS, PROFILES)
            cases = [("switch-leader", p) for p in comparisons]
        elif switch_leader:
            setup, first = warmed_order(max(0, index), PROFILES)
            cases = [("switch-leader", ROUTERS if router_control else PROFILES)]
        elif router_control:
            cases = [("alternating", ROUTERS if name == "grouped" else PROFILES) for name in schedules]
        else:
            cases = [(name, PROFILES) for name in schedules]
        for schedule, profiles in (cases if index >= 0 else [("preflight", PROFILES)]):
            lab = reuse.host.Lab(pin["envoy_image"])
            try:
                lab.start(bench_handling=True)
                lab.certificates()
                if index < 0:
                    if window_scheduler:
                        lab.docker("exec", lab.name + "-fixture", "python", "-c", reuse.worker.WAIT_PREFLIGHT)
                    reuse.verify(lab, module)
                    reuse.verify_body_order(lab, module)
                    release.verify_decoder(lab, module, wire)
                    if dispatch_module is not None:
                        check = reuse.worker.measure(lab, counted_module, "dispatch", False, handshake_mode="full",
                                                     collect=partial(dispatch_metrics, counted=True))
                        extra["diagnostic_callback_counts"] = check["callback_counts"]
                    print("Retained build passed enforcement and final-byte preflights.", file=sys.stderr, flush=True)
                else:
                    leader = profiles[PROFILES.index(first)]
                    setup_leader = profiles[PROFILES.index(setup)]
                    print(f"Round {index + 1}, {schedule}, {profiles[1]}, {leader} first", file=sys.stderr, flush=True)
                    block.append(measure_pair(lab, module, schedule, leader, setup_leader, profiles=profiles,
                                              dispatch_module=dispatch_module, dispatch_metrics=dispatch_metrics,
                                              window_scheduler=window_scheduler))
                    if dispatch_module is not None:
                        block[-1]["comparison"] = "callbacks" if profiles[0] == "router" else "enforcement"
                    elif matched_switch or (router_control and not switch_leader):
                        block[-1]["comparison"] = "routers" if profiles == ROUTERS else "enforcing"
            except Exception:
                (lab.temp / "alternating-windows-failure.log").write_text(traceback.format_exc())
                raise SystemExit("Window benchmark failed. Diagnostics retained locally.") from None
            finally:
                lab.close()
        if block:
            rounds.append(block[0] if switch_leader else block)
    schema = "alternating-router-control" if router_control else "alternating-windows"
    if window_scheduler:
        schema = "matched-window-scheduler"
    elif matched_switch:
        schema = "switch-leader-matched"
    elif switch_leader:
        schema = "switch-leader-routers" if router_control else "switch-leader-client"
    elif dispatch_module is not None:
        schema = "alternating-dispatch"
    return dict(format=f"veilguard.phase2.{schema}/1", synthetic_only=True, wasm_sha256=digest,
                **window_settings(pin), **extra, rounds=rounds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True)
    studies = parser.add_mutually_exclusive_group()
    studies.add_argument("--dispatch-dir", type=Path, help="directory with the pinned minimal and counted Wasm modules")
    parser.add_argument("--switch-leader", action="store_true", help="let each proxy lead twice on the same pair")
    studies.add_argument("--matched-switch", action="store_true", help="run both leader-switch pairs in every round")
    parser.add_argument("--window-scheduler", action="store_true", help="sample scheduler counters around matched windows")
    studies.add_argument("--router-control", action="store_true", help="use two plain routers as the control pair")
    args = parser.parse_args()
    if args.window_scheduler and not args.matched_switch:
        parser.error("--window-scheduler requires --matched-switch")
    if args.switch_leader and (args.dispatch_dir is not None or args.matched_switch):
        parser.error("--switch-leader cannot be combined with --dispatch-dir or --matched-switch")
    print(json.dumps(run(args.retained, router_control=args.router_control, dispatch_dir=args.dispatch_dir,
                         switch_leader=args.switch_leader, matched_switch=args.matched_switch,
                         window_scheduler=args.window_scheduler), indent=2))
