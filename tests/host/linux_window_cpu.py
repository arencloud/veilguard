"""Read aggregate Linux and Envoy worker CPU counters around one timed window."""

from contextlib import ExitStack
from pathlib import Path


def cpu_ticks(stat=Path("/proc/stat")):
    with stat.open() as stream:
        fields = stream.readline().split()
    if len(fields) < 9 or fields[0] != "cpu":
        raise ValueError("Missing aggregate Linux CPU counters")
    user, nice, system, idle, wait, irq, softirq, steal = map(int, fields[1:9])
    # Linux already charges guest and guest_nice to user and nice.
    busy = user + nice + system + irq + softirq
    return busy, idle, busy + idle + wait + steal


def worker_runtime(stream):
    stream.seek(0)
    return int(stream.readline().split()[0])


def measure_cpu_window(pool, contexts, batch, *, timed_window, task_dir, workers, stat=Path("/proc/stat")):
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
        busy, _, total = cpu_ticks(stat)
        before = {name: worker_runtime(stream) for name, stream in clocks.items()}
        sample = timed_window(pool, contexts, batch)
        deltas = [worker_runtime(stream) - before[name] for name, stream in clocks.items()]
        end_busy, _, end_total = cpu_ticks(stat)
    busy_ticks, total_ticks = end_busy - busy, end_total - total
    if any(ns <= 0 for ns in deltas) or total_ticks <= 0 or not 0 <= busy_ticks <= total_ticks:
        raise ValueError("Invalid timed CPU interval")
    sample["window_cpu"] = dict(guest_busy_ticks=busy_ticks, guest_total_ticks=total_ticks,
                                workers_runtime_ns=sum(deltas))
    return sample
