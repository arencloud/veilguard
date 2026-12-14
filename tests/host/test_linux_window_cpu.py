"""Protect scored-window boundaries, CPU accounting and release-record compatibility."""

from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import runpy
import unittest
from unittest.mock import patch

from linux_window_cpu import cpu_ticks, fixture_cpu_stat, measure_cpu_window

ROOT = Path(__file__).resolve().parents[2]


class LinuxWindowCpu(unittest.TestCase):
    def test_scored_window_excludes_warmup_and_keeps_guest_time_counted_once(self):
        benchmark = runpy.run_path(str(ROOT / "scripts/benchmark-host.py"))
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            stat = directory / "stat"
            fixture = directory / "cpu.stat"
            tasks = directory / "task"
            workers = []
            for n in range(2):
                task = tasks / str(40 + n)
                task.mkdir(parents=True)
                (task / "comm").write_text(f"wrk:worker_{n}")
                workers.append(task / "schedstat")

            def set_counters(cpu, ns, wait):
                stat.write_text("cpu " + cpu + "\ncpu0 123\n")
                for path in workers:
                    path.write_text(f"{ns} {wait} 1\n")

            def warm(_port, _context, _path, _body, _expected, count):
                self.assertEqual(count, 4)
                fixture.write_text("usage_usec 207101\n")
                set_counters("10 20 30 40 50 60 70 80 90 100", 100_000_000, 321)
                return [1.0] * count

            def timed(_port, _context, _path, _body, _expected, count):
                self.assertEqual(count, 64)
                fixture.write_text("usage_usec 210301\n")
                set_counters("12 21 32 44 55 61 74 83 99 107", 121_000_000, 1024)
                return [1.0] * count

            window = partial(measure_cpu_window, timed_window=benchmark["timed_window"],
                             task_dir=tasks, workers=2, stat=stat)
            # One task writer keeps the synthetic procfs updates deterministic.
            sample, = benchmark["measure_windows"](0, [None], "/", b"", b"", windows=1, batch_fn=warm,
                                                    timed_batch_fn=timed, window_fn=window)
            self.assertEqual(sample["window_cpu"], dict(guest_busy_ticks=10, guest_total_ticks=22,
                                                       workers_runtime_ns=42_000_000))
            with patch("linux_window_cpu.process_time_ns", side_effect=[2_000_000_000, 2_010_000_000]):
                sample, = benchmark["measure_windows"](0, [None], "/", b"", b"", windows=1, batch_fn=warm,
                                                        timed_batch_fn=timed, window_fn=partial(window, fixture_stat=fixture))
            self.assertEqual(sample["window_cpu"]["fixture_usage_us"], 3200)
            self.assertEqual(sample["window_cpu"]["client_process_ns"], 10_000_000)
            def listener_counts():
                # Warmup and timed callbacks advance distinct cumulative counters.
                if workers[0].read_text().startswith("100000000 "):
                    return {"worker_0": 3, "worker_1": 1}
                return {"worker_0": 31, "worker_1": 37}

            sample, = benchmark["measure_windows"](0, [None], "/", b"", b"", windows=1, batch_fn=warm,
                                                    timed_batch_fn=timed, window_fn=partial(window, read_connections=listener_counts))
            self.assertEqual(sample["scored_workers"], {
                "worker_0": dict(runtime_ns=21_000_000, runqueue_ns=703, downstream_connections=28),
                "worker_1": dict(runtime_ns=21_000_000, runqueue_ns=703, downstream_connections=36),
            })
            workers[0].parent.joinpath("comm").write_text("unrelated")
            with self.assertRaisesRegex(ValueError, "expected live Envoy workers"):
                window(None, None, None)
            stat.write_text("cpu0 1 1 1 1 1 1 1 1")
            with self.assertRaisesRegex(ValueError, "aggregate Linux CPU counters"):
                cpu_ticks(stat)

    def test_scored_workers_match_nested_intervals_and_timed_connections(self):
        summarize = runpy.run_path(str(ROOT / "scripts/summarize-rate-sweep.py"))["summarize"]
        record = json.loads((ROOT / "tests/host/vmware-scored-workers.json").read_bytes())
        summary = summarize(record)
        self.assertEqual(len(summary["scored_worker_comparisons"]), 16)
        self.assertNotEqual(summary["scored_worker_comparisons"], summary["batch_worker_comparisons"])
        run = record["rounds"][0][0]
        workers = run["scored_workers"]
        with patch.dict(workers["worker_0"], downstream_connections=0), self.assertRaisesRegex(ValueError, "connections"):
            summarize(record)
        with patch.dict(workers["worker_1"], runqueue_ns=run["batch_workers"]["worker_1"]["runqueue_ns"] + 1), \
                self.assertRaisesRegex(ValueError, "exceeds its batch"):
            summarize(record)
        with patch.dict(run["window_cpu"], workers_runtime_ns=1), self.assertRaisesRegex(ValueError, "scored CPU total"):
            summarize(record)
        with patch.dict(record, per_worker_scored_counters=False), self.assertRaisesRegex(ValueError, "worker reporting"):
            summarize(record)

    def test_fixture_counter_belongs_to_inspected_container(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            membership = root / "cgroup"
            for name in ("docker/fixtureid", "system.slice/docker-fixtureid.scope"):
                membership.write_text(f"0::/{name}\n")
                self.assertEqual(fixture_cpu_stat(membership, "fixtureid", root), root / name / "cpu.stat")
            for entry in ("0::/", "0::/docker/another", "1:cpu:/docker/fixtureid", "0::/../fixtureid"):
                membership.write_text(entry)
                with self.assertRaisesRegex(ValueError, "fixture container"):
                    fixture_cpu_stat(membership, "fixtureid", root)

    def test_summary_splits_client_fixture_and_signed_remainder(self):
        summarize = runpy.run_path(str(ROOT / "scripts/summarize-rate-sweep.py"))["summarize"]
        record = json.loads((ROOT / "tests/host/vmware-window-cpu.json").read_bytes())
        old = summarize(record)
        record["format"] = "veilguard.phase2.linux-component-cpu/1"
        for row in record["rounds"]:
            for run in row:
                # The guest's tick granularity can put its estimated busy time below the sum.
                run["window_cpu"].update(guest_busy_ticks=10, guest_total_ticks=12, workers_runtime_ns=20_000_000,
                                         client_process_ns=60_000_000, fixture_usage_us=22_000)
        run = record["rounds"][0][0]
        self.assertEqual(run["profile"], "router_a")
        run["window_cpu"]["client_process_ns"] += 1_000_000
        summary = summarize(record)
        self.assertEqual(old["matched"], summary["matched"])
        cpu = summary["scored_window_cpu"]
        self.assertEqual(cpu["by_lane"]["router_a"][0]["remaining_busy_ms"], -3)
        self.assertEqual(cpu["b_minus_a_by_round"]["router"][0]["client_ms"], -1)
        self.assertEqual(cpu["b_minus_a_by_round"]["router"][0]["remaining_busy_ms"], 1)
        for key in ("client_process_ns", "fixture_usage_us"):
            for invalid in (None, 0, -1, True):
                with patch.dict(run["window_cpu"], {key: invalid}), self.assertRaisesRegex(ValueError, "client or fixture"):
                    summarize(record)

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
