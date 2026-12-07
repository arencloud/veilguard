"""Private helper inside a local container. Read only the chosen proxy's CPU counters."""

import json
from pathlib import Path
import select
import sys
import time


def cgroup(pid):
    line, = Path("/proc", pid, "cgroup").read_text().splitlines()
    assert line.startswith("0::/")
    return Path("/sys/fs/cgroup") / line[4:]


def serve(period_ns):
    target = cgroup("1")
    assert target != cgroup("self") and (target / "cpu.max").read_text().split() == ["100000", "100000"]
    with (target / "cpu.stat").open() as counters:
        def snapshot():
            start = time.monotonic_ns()
            counters.seek(0)
            fields = dict(line.split() for line in counters)
            return start, time.monotonic_ns(), int(fields["throttled_usec"])

        print("ready", flush=True)
        for command in sys.stdin:
            if command == "clock\n":
                print(time.monotonic_ns(), flush=True)
            elif command == "start\n":
                samples = [snapshot()]
                print("sampling", flush=True)
                while len(samples) < 10000:
                    deadline = samples[-1][0] + period_ns
                    if select.select([sys.stdin], [], [], max(0, deadline - time.monotonic_ns()) / 1e9)[0]:
                        assert sys.stdin.readline() == "stop\n"
                        samples.append(snapshot())
                        print(json.dumps(samples, separators=(",", ":")), flush=True)
                        break
                    samples.append(snapshot())
                else:
                    raise RuntimeError("Sampling bound exceeded")
            else:
                raise ValueError("Unexpected sampler command")


if __name__ == "__main__":
    serve(int(sys.argv[1]))
