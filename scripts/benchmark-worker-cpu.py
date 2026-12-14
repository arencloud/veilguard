#!/usr/bin/env python3
"""Measure worker CPU costs on the sustained 8 KiB local mesh-candidate workload."""

import argparse
from contextlib import nullcontext
from functools import partial
import hashlib
import importlib.util
import json
from statistics import correlation, median
from pathlib import Path
import sys
import time
import traceback
from typing import NamedTuple

spec = importlib.util.spec_from_file_location("control", Path(__file__).with_name("benchmark-router-control.py"))
control = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)
phase2 = control.phase2

# Retain thread identities locally to reject changes between snapshots.
WORKER_CLOCKS = """
set -eu
expected=${1:-}
if [ -n "$expected" ]; then
    test "$(cat /sys/fs/cgroup/cpuset.cpus.effective)" = "$expected"
fi
for task in /proc/1/task/*; do
    read -r name < "$task/comm" || continue
    case "$name" in
        wrk:worker_*)
            if [ -n "$expected" ]; then
                test "$(awk '/^Cpus_allowed_list:/ {print $2}' "$task/status")" = "$expected"
            fi
            read -r runtime delay slices < "$task/schedstat"
            echo "$name ${task##*/} $runtime $delay $slices"
            ;;
    esac
done
"""


class WorkerStat(NamedTuple):
    runtime_ns: int
    runqueue_ns: int
    timeslices: int


def worker_clocks(lab, port, workers=2, expected_cpuset=None):
    raw = lab.docker("exec", lab.proxy_names[port], "sh", "-c", WORKER_CLOCKS, "sh", expected_cpuset or "")
    return parse_worker_clocks(raw, workers)


def parse_worker_clocks(raw, workers):
    clocks = {}
    for line in raw.splitlines():
        worker, tid, runtime, delay, slices = line.split()
        key = (worker, int(tid))
        assert key not in clocks
        clocks[key] = WorkerStat(int(runtime), int(delay), int(slices))
    expected = {f"wrk:worker_{i}" for i in range(workers)}
    assert len(clocks) == workers and {w for w, _ in clocks} == expected
    return clocks


def worker_deltas(before, after, *, scheduler_wait, per_worker=False):
    assert before and before.keys() == after.keys(), "Worker set changed during batch"
    assert not per_worker or scheduler_wait
    runtime_ns = delay_ns = slices = 0
    details = {}
    for worker, start in before.items():
        end = after[worker]
        runtime = end.runtime_ns - start.runtime_ns
        assert runtime > 0, "Worker accumulated no CPU"
        runtime_ns += runtime
        if scheduler_wait:
            wait = end.runqueue_ns - start.runqueue_ns
            switches = end.timeslices - start.timeslices
            assert wait >= 0 and switches > 0, "Invalid scheduler interval"
            delay_ns += wait
            slices += switches
            if per_worker:
                # parse_worker_clocks already verified these Envoy ordinals. Keep TIDs private.
                name = worker[0].removeprefix("wrk:")
                details[name] = dict(runtime_ns=runtime, runqueue_ns=wait)
    result = {"workers_total_us": round(runtime_ns / 1000)}
    if scheduler_wait:
        result.update(workers_runqueue_us=round(delay_ns / 1000), worker_timeslices=slices)
    if per_worker:
        result["batch_workers"] = details
    return result


def measure(lab, module, profile, guest_timing, *, collect=None, workers=2, throttling=False,
            cpuset=None, expected_cpuset=None, scheduler_wait=False, observer=None, reuse_connections=False, scheduled_rate=None,
            attribute_delay=False, client_timing="ordinary", access_log=None, decoder_case=None, cpu_period_us=None,
            response_observer=None, cpu_limit=1, handshake_mode=None, request_headers=None, windows=1, window_cpu=False,
            component_cpu=False, client_cpu=None, per_worker=False, worker_connections=False, scored_workers=False, tail_phases=False,
            split_http=False, span_groups=None):
    split_http = split_http or span_groups is not None
    tail_phases = tail_phases or split_http
    if tail_phases and (windows != 1 or handshake_mode != "full" or observer or scheduled_rate is not None or request_headers):
        raise ValueError("Tail phases require the ordinary fresh full-handshake release profile")
    if scored_workers and not (window_cpu and worker_connections and per_worker and scheduler_wait):
        raise ValueError("Scored worker measurement requires window CPU and per-worker batch and connection counters")
    window_cpu = window_cpu or component_cpu
    if windows != 1 and (windows != 4 or handshake_mode != "full" or scheduled_rate is not None
                         or reuse_connections or observer is not None):
        raise ValueError("Repeated windows require the sustained fresh full-handshake profile")
    if window_cpu and (windows != 1 or scheduled_rate is not None or observer or reuse_connections or handshake_mode != "full"):
        raise ValueError("Timed CPU measurement requires a single full-handshake release window")
    policy = phase2.removal_policy()
    if profile == "marker_only":
        for route in policy["routes"]:
            assert set(route["block_on"]) == {"ascii_email", "private_key_marker"}
            route["block_on"] = ["private_key_marker"]
    plain = profile in ("router", "dispatch")
    port = phase2.start_proxy(
        lab, module, profile if plain or profile in ("fixed", "early_headers") else "phase2", control.holder.SIZE, policy,
        log_decisions=profile != "quiet_sink", workers=workers, cpuset=cpuset, cpu_period_us=cpu_period_us, cpu_limit=cpu_limit,
        access_log=access_log,
        observer=control.tail.observer(False) if client_timing == "envoy_timed" else response_observer,
    )
    name = lab.proxy_names[port]
    period = 100000 if cpu_period_us is None else cpu_period_us
    assert lab.docker("exec", name, "cat", "/sys/fs/cgroup/cpu.max") == f"{int(cpu_limit * period)} {period}"
    if decoder_case is None:
        original, edited = phase2.benchmark_messages(control.holder.SIZE)
        path = "/bench-plain?8192" if plain else "/bench-edited?8192"
    else:
        from fixture import decoder_messages
        assert not plain and guest_timing
        original, edited = decoder_messages(decoder_case)
        assert len(original) == control.holder.SIZE
        path = "/bench-edited?" + decoder_case
    tls_contexts = [lab.tls_client("client") for _ in range(4)]
    contexts = tls_contexts
    batch = phase2.benchmark.request_batch
    if request_headers is not None:
        assert not reuse_connections and scheduled_rate is None and observer is None
        batch = partial(batch, headers=request_headers)
    if handshake_mode is not None:
        from handshake_client import HandshakeClient
        assert not reuse_connections and scheduled_rate is None
        contexts = [HandshakeClient(ctx, handshake_mode) for ctx in tls_contexts]
        batch = partial(batch, verify_handshake=True)
    benchmark = phase2.benchmark
    window_fn = benchmark.timed_window
    if window_cpu:
        from linux_window_cpu import fixture_cpu_stat, measure_cpu_window

        pid = int(lab.docker("inspect", "--format", "{{.State.Pid}}", name))
        fixture_stat = None
        if component_cpu:
            container_id, fixture_pid = lab.docker("inspect", "--format", "{{.Id}} {{.State.Pid}}",
                                                  lab.name + "-fixture").split()
            fixture_stat = fixture_cpu_stat(Path(f"/proc/{int(fixture_pid)}/cgroup"), container_id)
        window_fn = partial(measure_cpu_window, timed_window=benchmark.timed_window,
                            task_dir=Path(f"/proc/{pid}/task"), workers=workers, fixture_stat=fixture_stat,
                            client_cpu=client_cpu,
                            read_connections=partial(lab.worker_connections, port) if scored_workers else None)
    with observer(lab, name) if observer else nullcontext() as probe:
        timed_batch = probe.timed_batch if probe else None
        if tail_phases:
            from client_phase_timing import slowest_phases, timed_phase_batch
            observations = {client: [] for client in contexts}
            first_slots = None
            if span_groups is not None:
                first_slots = {client: i * (control.holder.COUNT // len(contexts)) for i, client in enumerate(contexts)}
            timed_batch = partial(timed_phase_batch, batch=benchmark.request_batch, observations=observations,
                                  split_http=split_http, first_slots=first_slots)
        if worker_connections:
            assert per_worker and handshake_mode == "full" and not reuse_connections
            accepts_before = lab.worker_connections(port)
        before = worker_clocks(lab, port, workers, expected_cpuset)
        cpu = control.cpu_counters(lab, port)
        assert not (reuse_connections and probe), "The timing observer requires fresh connections"
        with (benchmark.persistent_clients(port, contexts) if reuse_connections else
              nullcontext(batch)) as batch_fn:
            args = (port, contexts, path, original, original if plain else edited)
            if windows > 1 or window_cpu:
                samples = benchmark.measure_windows(*args, windows=windows, batch_fn=batch_fn, timed_batch_fn=timed_batch, window_fn=window_fn)
                assert all(s["successful_requests"] == control.holder.COUNT for s in samples)
                sample = samples[0]
            elif scheduled_rate is None:
                sample = benchmark.measure(*args, batch_fn=batch_fn, timed_batch_fn=timed_batch)
            else:
                assert scheduled_rate > 0 and not probe
                assert client_timing == "ordinary" or (attribute_delay and not reuse_connections)
                exchange, names = {
                    "ordinary": (None, ()),
                    "phase_timed": (control.tail.client_exchange, benchmark.TLS_PHASES),
                    "http_timed": (benchmark.http_phase_exchange, benchmark.HTTP_PHASES),
                    "envoy_timed": (benchmark.http_phase_exchange, benchmark.HTTP_PHASES),
                }[client_timing]
                sample = benchmark.measure_scheduled(*args, batch_fn, scheduled_rate, attribute_delay=attribute_delay,
                                                     phase_exchange=exchange, phase_names=names,
                                                     envoy_reader=control.tail.upstream_timings if client_timing == "envoy_timed" else None)
        end_cpu = control.cpu_counters(lab, port)
        after = worker_clocks(lab, port, workers, expected_cpuset)
        if worker_connections:
            accepts_after = lab.worker_connections(port)
    assert sample["successful_requests"] == control.holder.COUNT
    timed_count = windows * control.holder.COUNT
    handshakes = 1 if reuse_connections else (timed_count + control.holder.WARMUP) // 4
    expected_hits = handshakes - 1 if handshake_mode == "resumed" else 0
    for context in tls_contexts:
        stats = context.session_stats()
        assert stats["connect_good"] == handshakes
        assert stats["hits"] == expected_hits
    result = {
        **worker_deltas(before, after, scheduler_wait=scheduler_wait, per_worker=per_worker),
        "cgroup_usage_us": end_cpu["usage_usec"] - cpu["usage_usec"],
        "p95_ms": sample["latency_ms"]["p95"],
    }
    if tail_phases:
        result["slowest_phases"] = slowest_phases(observations, timed_count, result["p95_ms"], split_http=split_http,
                                                span_groups=span_groups)
    if worker_connections:
        details = result["batch_workers"]
        assert details.keys() == accepts_before.keys() == accepts_after.keys(), "Missing worker accept counters"
        for ordinal, counters in details.items():
            connections = accepts_after[ordinal] - accepts_before[ordinal]
            assert connections > 0, "Each worker must accept traffic for normalization"
            counters["downstream_connections"] = connections
        assert sum(w["downstream_connections"] for w in details.values()) == timed_count + control.holder.WARMUP
    if scored_workers:
        result["scored_workers"] = sample["scored_workers"]
        for ordinal, worker in result["scored_workers"].items():
            batch_worker = result["batch_workers"][ordinal]
            assert all(value <= batch_worker[key] for key, value in worker.items()), "Scored interval exceeds batch"
    if window_cpu:
        result["window_cpu"] = sample["window_cpu"]
    if windows > 1:
        result["windows"] = [dict(index=i, requests=s["successful_requests"], p95_ms=s["latency_ms"]["p95"])
                             for i, s in enumerate(samples, 1)]
    if handshake_mode is not None:
        assert all(client.completed == handshakes for client in contexts)
        hits = sum(ctx.session_stats()["hits"] for ctx in tls_contexts)
        seeds = len(contexts) if handshake_mode == "resumed" else control.holder.WARMUP
        result["handshakes"] = {"warmup_full": seeds, "warmup_resumed": control.holder.WARMUP - seeds,
                                "timed_resumed": hits - (control.holder.WARMUP - seeds),
                                "timed_full": timed_count if handshake_mode == "full" else 0}
    if throttling:
        delta = {key: end_cpu[key] - cpu[key] for key in ("nr_periods", "nr_throttled", "throttled_usec")}
        assert 0 <= delta["nr_throttled"] <= delta["nr_periods"] and delta["throttled_usec"] >= 0
        result.update(cpu_throttling=delta, requests_per_second=sample["requests_per_second"])
    if scheduled_rate is not None:
        result["schedule"] = sample["schedule"]
    if probe:
        result["observation"] = probe.summarize(sample, end_cpu["throttled_usec"] - cpu["throttled_usec"])
    if guest_timing:
        timings = control.holder.timings(lab, port)
        result["evaluation_us"] = {side: stats["evaluate_us"] for side, stats in timings.items()}
    if collect is not None:
        result.update(collect(lab, port))
    lab.docker("rm", "-f", name)
    lab.containers.remove(name)
    return result


# Verify the Docker kernel accounts for runnable wait under known contention.
# Pin only these two short-lived fixture processes. Scored proxies inherit default placement.
WAIT_PREFLIGHT = """
import os
import time
from pathlib import Path

os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
pid = os.fork()
stat = Path("/proc/self/schedstat")
before = list(map(int, stat.read_text().split()))
end = time.monotonic() + 0.3
while time.monotonic() < end:
    pass
after = list(map(int, stat.read_text().split()))
valid = len(after) == len(before) == 3 and all(b > a for a, b in zip(before, after))
if pid:
    valid = (os.waitpid(pid, 0)[1] == 0) and valid
raise SystemExit(0 if valid else 1)
"""


def rank_correlation(left, right):
    """Spearman's rho, including average ranks for ties and null for a constant series."""
    def ranks(values):
        ordered = sorted(values)
        return [(ordered.index(value) + (ordered.count(value) - 1) / 2) for value in values]

    if len(set(left)) < 2 or len(set(right)) < 2:
        return None
    return round(correlation(ranks(left), ranks(right)), 3)


def scheduler_association(rows):
    latency, wait, throttled = [], [], []
    for row in rows:
        pair = {p["profile"]: p for p in row}
        retained, router = pair["retained"], pair["router"]
        # The benchmark records p95 to the nearest microsecond. Preserve ties when ranking.
        latency.append(round(retained["p95_ms"] * 1000) - round(router["p95_ms"] * 1000))
        wait.append(retained["workers_runqueue_us"] - router["workers_runqueue_us"])
        throttled.append(retained["cpu_throttling"]["throttled_usec"] - router["cpu_throttling"]["throttled_usec"])
    return {
        "rounds": len(rows), "within_2ms": sum(x <= 2000 for x in latency),
        "median_added_p95_us": median(latency), "median_added_runqueue_us": median(wait),
        "median_added_throttled_us": median(throttled),
        "spearman_p95_runqueue": rank_correlation(latency, wait),
        "spearman_p95_throttled": rank_correlation(latency, throttled),
    }


def run_scheduler_wait(module):
    pin = json.loads((phase2.host.ROOT / "tests/host/body-timing.json").read_bytes())
    digest = hashlib.sha256(module.read_bytes()).hexdigest()
    assert digest == pin["wasm_sha256"]["retained"], "Unexpected ordinary Wasm"
    rounds = []
    for index in range(16):
        if index:
            time.sleep(20)
        lab = phase2.host.Lab(pin["envoy_image"])
        try:
            lab.start()
            if index == 0:
                lab.docker("exec", lab.name + "-fixture", "python", "-c", WAIT_PREFLIGHT)
            lab.certificates()
            # Balance order within each block of eight and reverse it in the repeat.
            router_first = (index % 4 in (0, 3)) != (index >= 8)
            row = []
            for lane in (("router", "retained") if router_first else ("retained", "router")):
                print(f"Scheduler wait round {index + 1} {lane}", file=sys.stderr, flush=True)
                result = measure(lab, module, lane, False, throttling=True, scheduler_wait=True)
                row.append(dict(profile=lane, **result))
            rounds.append(row)
        except Exception:
            (lab.temp / "scheduler-wait-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Scheduler wait study failed; diagnostics retained privately.") from None
        finally:
            lab.close()
    return {
        "format": "veilguard.phase2.scheduler-wait/1", "synthetic_only": True,
        "envoy_image": pin["envoy_image"], "wasm_sha256": digest,
        "workers": 2, "clients": 4, "fresh_mtls": True, "cpu_quota_us": 100000, "cpu_period_us": 100000,
        "memory_limit_mib": 128, "input_bytes": control.holder.SIZE,
        "warmup_per_proxy": control.holder.WARMUP, "timed_per_proxy": control.holder.COUNT,
        "round_idle_seconds": 20, "rounds": rounds,
        "paired_summary": {"first_eight": scheduler_association(rounds[:8]),
                           "second_eight": scheduler_association(rounds[8:]),
                           "all": scheduler_association(rounds)},
    }


def run_worker_counts(module, *, affinity=False):
    root = phase2.host.ROOT
    pin = json.loads((root / "tests/host/approval-retained.json").read_bytes())
    digest = hashlib.sha256(module.read_bytes()).hexdigest()
    assert digest == pin["wasm_sha256"]["trial"], "Expected the retained per-stream build"
    study = "cpu-affinity" if affinity else "worker-count"
    settings = ("single", "default") if affinity else (1, 2)
    default_cpuset = None
    single_cpu = None
    rounds = []
    for index in range(8):
        if index:
            time.sleep(20)
        # Cross all eight combinations of setting order and which proxy
        # runs first within each matched pair. Keep each pair adjacent.
        order = settings if index % 2 == 0 else settings[::-1]
        candidate_first = {settings[0]: index % 4 < 2, settings[1]: index in (0, 3, 5, 6)}
        lab = phase2.host.Lab(pin["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            if affinity and default_cpuset is None:
                # The kernel emits a canonical CPU list. The default must permit
                # parallel execution. Keep logical CPU IDs in the private lab.
                default_cpuset = lab.docker("run", "--rm", "--network", "none", "--entrypoint", "cat",
                                            lab.image, "/sys/fs/cgroup/cpuset.cpus.effective")
                single_cpu = default_cpuset.split(",")[0].split("-")[0]
                if not single_cpu.isdecimal() or default_cpuset == single_cpu:
                    raise ValueError("Affinity comparison needs at least two eligible logical CPUs")
            row = []
            for setting in order:
                workers = 2 if affinity else setting
                cpuset = single_cpu if setting == "single" else None
                expected_cpuset = cpuset or default_cpuset
                profiles = ("veilguard", "router") if candidate_first[setting] else ("router", "veilguard")
                for profile in profiles:
                    print(f"{study} round {index + 1}, {setting}, {profile}", file=sys.stderr, flush=True)
                    result = measure(lab, module, profile, False, workers=workers, throttling=True,
                                     cpuset=cpuset, expected_cpuset=expected_cpuset)
                    if affinity:
                        result["affinity"] = setting
                    row.append(dict(workers=workers, profile=profile, **result))
            rounds.append(row)
        except Exception:
            (lab.temp / f"{study}-failure.log").write_text(traceback.format_exc())
            raise SystemExit(f"{study} study failed; diagnostics retained privately.") from None
        finally:
            lab.close()
    return {
        "format": f"veilguard.phase2.{study}/1", "synthetic_only": True,
        "envoy_image": pin["envoy_image"], "wasm_sha256": digest,
        "clients": 4, "fresh_mtls": True, "cpu_quota_us": 100000, "cpu_period_us": 100000,
        "memory_limit_mib": 128, "input_bytes": control.holder.SIZE,
        "warmup_per_proxy": control.holder.WARMUP, "timed_per_proxy": control.holder.COUNT,
        "round_idle_seconds": 20, "rounds": rounds,
    }


def run(module, trial, guest_timing):
    root = phase2.host.ROOT
    digest = hashlib.sha256(module.read_bytes()).hexdigest()
    if guest_timing:
        previous = json.loads((root / "tests/host/tail-benchmark.json").read_bytes())
        assert digest == previous["wasm_sha256"]["wakeup_timing"]
        modules = {"baseline_timing_wasm_sha256": digest}
    else:
        pin = json.loads((root / "tests/mesh/phase2-wakeup-acceptance.json").read_bytes())
        assert digest == pin["candidate_wasm_sha256"]
        modules = {"pinned_wasm_sha256": digest}
    image = json.loads((root / "tests/host/quota-period.json").read_bytes())["envoy_image"]
    profiles = ("router", "pinned", "marker_only", "quiet_sink")
    if trial:
        trial_digest = hashlib.sha256(trial.read_bytes()).hexdigest()
        assert trial_digest != digest
        modules["trial_timing_wasm_sha256" if guest_timing else "trial_wasm_sha256"] = trial_digest
        profiles = ("router", "pinned", "trial", "second_router")
    rounds = []
    # Each lane occupies every position once and follows every other lane once.
    for index in range(4):
        if index:
            time.sleep(20)
        lab = phase2.host.Lab(image)
        try:
            lab.start()
            lab.certificates()
            row = {}
            if guest_timing:
                order = ("baseline_timing", "trial") if index % 2 == 0 else ("trial", "baseline_timing")
            else:
                order = [profiles[(index + offset) % 4] for offset in (0, 1, 3, 2)]
            for profile in order:
                print(f"Worker study round {index + 1} {profile}", file=sys.stderr, flush=True)
                row[profile] = measure(
                    lab, trial if profile == "trial" else module,
                    "router" if profile == "second_router" else profile, guest_timing,
                )
            rounds.append(row)
        except Exception:
            (lab.temp / "worker-cpu-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Worker study failed; diagnostics retained privately.") from None
        finally:
            lab.close()
    return {
        "format": "veilguard.phase2.worker-cpu/1", "synthetic_only": True,
        "envoy_image": image,
        **modules,
        "workers": 2, "clients": 4, "fresh_mtls": True, "cpu_quota_us": 100000,
        "cpu_period_us": 100000, "memory_limit_mib": 128, "input_bytes": control.holder.SIZE,
        "warmup_per_proxy": control.holder.WARMUP, "timed_per_proxy": control.holder.COUNT,
        "rounds": rounds,
    }


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Benchmark verification requires enabled assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue-module", type=Path, required=True)
    parser.add_argument("--trial-module", type=Path, help="Compare a new full-policy build with the pinned module")
    parser.add_argument("--guest-timing", action="store_true", help="Compare policy evaluation using the two timing builds")
    schedule = parser.add_mutually_exclusive_group()
    schedule.add_argument("--worker-counts", action="store_true", help="Compare one and two workers using the retained ordinary module")
    schedule.add_argument("--cpu-affinity", action="store_true", help="Compare one eligible CPU with default placement using two workers")
    schedule.add_argument("--scheduler-wait", action="store_true", help="Compare runnable wait, worker CPU and quota throttling")
    args = parser.parse_args()
    if args.guest_timing and args.trial_module is None:
        parser.error("--guest-timing requires a trial timing module")
    if args.worker_counts or args.cpu_affinity or args.scheduler_wait:
        if args.trial_module or args.guest_timing:
            parser.error("Scheduling studies take only the retained --queue-module")
        if args.scheduler_wait:
            result = run_scheduler_wait(args.queue_module)
        else:
            result = run_worker_counts(args.queue_module, affinity=args.cpu_affinity)
    else:
        result = run(args.queue_module, args.trial_module, args.guest_timing)
    print(json.dumps(result, indent=2))
