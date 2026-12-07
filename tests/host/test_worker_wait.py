"""Scheduler deltas must compare the same workers and sum before unit conversion."""

import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "worker", Path(__file__).resolve().parents[2] / "scripts/benchmark-worker-cpu.py"
)
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
Stat = worker.WorkerStat


class WorkerWait(unittest.TestCase):
    def test_sums_deltas_before_rounding_and_preserves_cpu_only_output(self):
        before = {("front", 1): Stat(1000, 9000, 2), ("back", 2): Stat(2000, 0, 8)}
        after = {("back", 2): Stat(3400, 400, 12), ("front", 1): Stat(2400, 9400, 4)}
        self.assertEqual(worker.worker_deltas(before, after, scheduler_wait=True),
                         {"workers_total_us": 3, "workers_runqueue_us": 1, "worker_timeslices": 6})
        self.assertEqual(worker.worker_deltas(before, after, scheduler_wait=False), {"workers_total_us": 3})

    def test_rejects_replaced_workers_and_counter_discontinuities(self):
        before = {("worker", 1): Stat(1, 2, 3)}
        for after in ({("worker", 2): Stat(2, 3, 4)}, {("worker", 1): Stat(1, 3, 4)},
                      {("worker", 1): Stat(2, 1, 4)}, {("worker", 1): Stat(2, 3, 3)}):
            with self.subTest(after=after), self.assertRaises(AssertionError):
                worker.worker_deltas(before, after, scheduler_wait=True)

    def test_a_valid_worker_may_have_zero_wait(self):
        before = {("worker", 1): Stat(1000, 20, 2)}
        after = {("worker", 1): Stat(2000, 20, 4)}
        self.assertEqual(worker.worker_deltas(before, after, scheduler_wait=True)["workers_runqueue_us"], 0)

    def test_analysis_uses_matched_differences_in_either_order(self):
        def profile(name, p95, wait, throttled):
            return dict(profile=name, p95_ms=p95, workers_runqueue_us=wait,
                        cpu_throttling={"throttled_usec": throttled})
        router = profile("router", 10.1, 200, 400)
        rows = [[router, profile("retained", 12.1, 202, 398)],
                [profile("retained", 9.1, 199, 401), router],
                [router, profile("retained", 13.1, 203, 397)]]
        summary = worker.scheduler_association(rows)
        self.assertEqual(summary["within_2ms"], 2)
        self.assertEqual(summary["median_added_p95_us"], 2000)
        self.assertEqual(summary["spearman_p95_runqueue"], 1)
        self.assertEqual(summary["spearman_p95_throttled"], -1)
        self.assertEqual(worker.rank_correlation([1, 1, 3], [1, 2, 3]), 0.866)
        self.assertIsNone(worker.rank_correlation([0, 0, 0], [1, 2, 3]))
