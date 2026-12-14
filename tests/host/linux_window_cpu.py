"""Read aggregate Linux and Envoy worker CPU counters around one timed window."""

from contextlib import ExitStack
import os
from pathlib import Path
import threading
from time import process_time_ns


def cpu_ticks(stat=Path("/proc/stat")):
    with stat.open() as stream:
        fields = stream.readline().split()
    if len(fields) < 9 or fields[0] != "cpu":
        raise ValueError("Missing aggregate Linux CPU counters")
    user, nice, system, idle, wait, irq, softirq, steal = map(int, fields[1:9])
    # Linux already charges guest and guest_nice to user and nice.
    busy = user + nice + system + irq + softirq
    return busy, idle, busy + idle + wait + steal


def worker_clocks(stream):
    stream.seek(0)
    runtime, wait, _ = stream.readline().split()
    return int(runtime), int(wait)


def fixture_cpu_stat(membership, container_id, root=Path("/sys/fs/cgroup")):
    # Resolve from the engine host's cgroup namespace before starting the timer.
    for line in membership.read_text().splitlines():
        if line.startswith("0::/"):
            group = Path(line[3:])
            if ".." not in group.parts and group.name in (container_id, f"docker-{container_id}.scope"):
                return root / group.relative_to("/") / "cpu.stat"
    raise ValueError("Expected the fixture container's own cgroup v2 CPU counters")


def fixture_usage_us(stream):
    stream.seek(0)
    for line in stream:
        key, value = line.split()
        if key == "usage_usec":
            return int(value)
    raise ValueError("Missing fixture cgroup CPU usage")


def check_client_placement(cpu, clients):
    # The single-threaded runner warms its fresh pool before entering this window.
    threads = threading.enumerate()
    mask = {cpu} if isinstance(cpu, int) else cpu
    if len(threads) != clients + 1 or any(os.sched_getaffinity(t.native_id) != mask for t in threads):
        raise ValueError("Expected the benchmark main thread and every client to have the selected CPU mask")


def measure_cpu_window(pool, contexts, batch, *, timed_window, task_dir, workers, stat=Path("/proc/stat"),
                       fixture_stat=None, client_cpu=None, read_connections=None):
    expected = {f"wrk:worker_{i}" for i in range(workers)}
    with ExitStack() as stack:
        clocks = {}
        for task in task_dir.iterdir():
            try:
                name = (task / "comm").read_text().strip()
            except FileNotFoundError:
                continue  # A transient helper thread may exit during discovery.
            if name.startswith("wrk:worker_"):
                if name in clocks:
                    raise ValueError("Duplicate Envoy worker name")
                # Keep the same thread handles even if the kernel later reuses a TID.
                clocks[name] = stack.enter_context((task / "schedstat").open())
        if clocks.keys() != expected:
            raise ValueError("Timed window requires the expected live Envoy workers")
        fixture = stack.enter_context(fixture_stat.open()) if fixture_stat is not None else None
        if client_cpu is not None:
            check_client_placement(client_cpu, len(contexts))
        if read_connections is not None:
            accepts_before = read_connections()
        busy, _, total = cpu_ticks(stat)
        before = {name: worker_clocks(stream) for name, stream in clocks.items()}
        if fixture is not None:
            fixture_start = fixture_usage_us(fixture)
            client_start = process_time_ns()
        sample = timed_window(pool, contexts, batch)
        if fixture is not None:
            client_ns = process_time_ns() - client_start
            fixture_us = fixture_usage_us(fixture) - fixture_start
            if client_ns <= 0 or fixture_us <= 0:
                raise ValueError("Invalid client or fixture CPU interval")
        after = {name: worker_clocks(stream) for name, stream in clocks.items()}
        end_busy, _, end_total = cpu_ticks(stat)
        if read_connections is not None:
            accepts_after = read_connections()
        if client_cpu is not None:
            check_client_placement(client_cpu, len(contexts))
    runtimes = {name: end[0] - before[name][0] for name, end in after.items()}
    if read_connections is not None:
        ordinals = {name.removeprefix("wrk:") for name in clocks}
        if accepts_before.keys() != ordinals or accepts_after.keys() != ordinals:
            raise ValueError("Missing scored worker connection counters")
        details = {}
        for name, runtime in runtimes.items():
            ordinal = name.removeprefix("wrk:")
            count = accepts_after[ordinal] - accepts_before[ordinal]
            wait = after[name][1] - before[name][1]
            if count <= 0 or wait < 0:
                raise ValueError("Invalid scored worker interval")
            details[ordinal] = dict(runtime_ns=runtime, runqueue_ns=wait, downstream_connections=count)
        if sum(w["downstream_connections"] for w in details.values()) != sample["successful_requests"]:
            raise ValueError("Scored worker connections disagree with timed exchanges")
        sample["scored_workers"] = details
    busy_ticks, total_ticks = end_busy - busy, end_total - total
    if any(ns <= 0 for ns in runtimes.values()) or total_ticks <= 0 or not 0 <= busy_ticks <= total_ticks:
        raise ValueError("Invalid timed CPU interval")
    sample["window_cpu"] = dict(guest_busy_ticks=busy_ticks, guest_total_ticks=total_ticks,
                                workers_runtime_ns=sum(runtimes.values()))
    if fixture is not None:
        sample["window_cpu"].update(client_process_ns=client_ns, fixture_usage_us=fixture_us)
    return sample
