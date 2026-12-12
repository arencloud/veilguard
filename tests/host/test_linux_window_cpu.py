"""Protect scored-window boundaries, CPU accounting and release-record compatibility."""

from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import runpy
import unittest

from linux_window_cpu import cpu_ticks, measure_cpu_window

ROOT = Path(__file__).resolve().parents[2]


class LinuxWindowCpu(unittest.TestCase):
    def test_scored_window_excludes_warmup_and_keeps_guest_time_counted_once(self):
        benchmark = runpy.run_path(str(ROOT / "scripts/benchmark-host.py"))
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            stat = directory / "stat"
            tasks = directory / "task"
            workers = []
            for n in range(2):
                task = tasks / str(40 + n)
                task.mkdir(parents=True)
                (task / "comm").write_text(f"wrk:worker_{n}")
                workers.append(task / "schedstat")

            def set_counters(cpu, ns):
                stat.write_text("cpu " + cpu + "\ncpu0 123\n")
                for path in workers:
                    path.write_text(f"{ns} 0 1\n")

            def warm(_port, _context, _path, _body, _expected, count):
                self.assertEqual(count, 4)
                set_counters("10 20 30 40 50 60 70 80 90 100", 100_000_000)
                return [1.0] * count

            def timed(_port, _context, _path, _body, _expected, count):
                self.assertEqual(count, 64)
                set_counters("12 21 32 44 55 61 74 83 99 107", 121_000_000)
                return [1.0] * count

            window = partial(measure_cpu_window, timed_window=benchmark["timed_window"],
                             task_dir=tasks, workers=2, stat=stat)
            # One task writer keeps the synthetic procfs updates deterministic.
            sample, = benchmark["measure_windows"](0, [None], "/", b"", b"", windows=1, batch_fn=warm,
                                                    timed_batch_fn=timed, window_fn=window)
            self.assertEqual(sample["window_cpu"], dict(guest_busy_ticks=10, guest_total_ticks=22,
                                                       workers_runtime_ns=42_000_000))
            workers[0].parent.joinpath("comm").write_text("unrelated")
            with self.assertRaisesRegex(ValueError, "expected live Envoy workers"):
                window(None, None, None)
            stat.write_text("cpu0 1 1 1 1 1 1 1 1")
            with self.assertRaisesRegex(ValueError, "aggregate Linux CPU counters"):
                cpu_ticks(stat)

    def test_summary_requires_all_windows_and_reports_signed_outside_worker_estimate(self):
        summarize = runpy.run_path(str(ROOT / "scripts/summarize-rate-sweep.py"))["summarize"]
        record = json.loads((ROOT / "tests/host/vmware-linux-release-controls.json").read_bytes())
        self.assertNotIn("scored_window_cpu", summarize(record))
        record["format"] = "veilguard.phase2.linux-window-cpu/1"
        record["runner"]["clock_ticks_per_second"] = 100
        for row in record["rounds"]:
            for run in row:
                busy = 60 if run["profile"].endswith("_b") else 30
                run["workers_total_us"] = 500_000
                run["window_cpu"] = dict(guest_busy_ticks=busy, guest_total_ticks=100, workers_runtime_ns=301_000_000)
        cpu = summarize(record)["scored_window_cpu"]
        self.assertEqual(cpu["by_lane"]["retained_a"][0]["outside_workers_ms"], -1)
        self.assertEqual(cpu["by_lane"]["retained_b"][0]["guest_busy_percent"], 60)
        self.assertEqual(cpu["b_minus_a_by_round"]["retained"][0]["outside_workers_ms"], 300)
        run = record["rounds"][-1][-1]
        run["window_cpu"]["workers_runtime_ns"] = 600_000_000
        with self.assertRaisesRegex(ValueError, "Incomplete scored-window CPU"):
            summarize(record)
        del run["window_cpu"]
        with self.assertRaisesRegex(ValueError, "Incomplete scored-window CPU"):
            summarize(record)
        del record["runner"]["clock_ticks_per_second"]
        with self.assertRaisesRegex(ValueError, "tick rate"):
            summarize(record)
