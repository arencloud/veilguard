"""Scheduler deltas must compare the same workers and sum before unit conversion."""

import importlib.util
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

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

    def test_batch_detail_keeps_ordinals_and_exact_deltas(self):
        before = {("wrk:worker_1", 50): Stat(1000, 40, 4), ("wrk:worker_0", 10): Stat(20, 1, 1)}
        after = {("wrk:worker_0", 10): Stat(1420, 1, 3), ("wrk:worker_1", 50): Stat(2400, 540, 5)}
        result = worker.worker_deltas(before, after, scheduler_wait=True, per_worker=True)
        self.assertEqual(result["batch_workers"], {"worker_0": dict(runtime_ns=1400, runqueue_ns=0),
                                                   "worker_1": dict(runtime_ns=1400, runqueue_ns=500)})
        self.assertEqual(result["workers_total_us"], 3)

    def test_rank_comparison_is_independent_of_thread_ordinal(self):
        root = Path(__file__).resolve().parents[2]
        summarize = runpy.run_path(str(root / "scripts/summarize-rate-sweep.py"))["summarize"]
        record = json.loads((root / "tests/host/vmware-release-confirmation.json").read_bytes())
        record["per_worker_batch_counters"] = True
        for block in record["rounds"]:
            for run in block:
                retained = run["profile"].startswith("retained")
                counters = [(5, 0), (12, 4)] if retained else [(8, 2), (3, 5)]
                run["batch_workers"] = {f"worker_{i}": dict(runtime_ns=c * 1_000_000, runqueue_ns=w * 1_000_000)
                                        for i, (c, w) in enumerate(counters)}
                run["workers_total_us"] = sum(c for c, w in counters) * 1000
                run["workers_runqueue_us"] = sum(w for c, w in counters) * 1000
        pairs = summarize(record)["batch_worker_comparisons"]
        self.assertEqual(len(pairs), 16)
        self.assertEqual(sum(p["verdict_against_routers"] == "miss_both" for p in pairs), 4)
        for pair in pairs:
            self.assertEqual(pair["cpu_added_ms"], dict(lower=2, higher=4))
            self.assertEqual(pair["runnable_wait_added_ms"], dict(lower=-2, higher=-1))
        run = record["rounds"][0][0]
        with patch.dict(run, workers_total_us=1), self.assertRaisesRegex(ValueError, "batch total"):
            summarize(record)
        with patch.dict(run, batch_workers={}), self.assertRaisesRegex(ValueError, "worker ordinals"):
            summarize(record)
        with patch.dict(record, per_worker_batch_counters=False), self.assertRaisesRegex(ValueError, "worker reporting"):
            summarize(record)

    def test_normalizes_each_worker_before_ranking(self):
        root = Path(__file__).resolve().parents[2]
        summarize = runpy.run_path(str(root / "scripts/summarize-rate-sweep.py"))["summarize"]
        record = json.loads((root / "tests/host/vmware-worker-balance.json").read_bytes())
        record["per_worker_connection_counts"] = True
        for block in record["rounds"]:
            for run in block:
                retained = run["profile"].startswith("retained")
                counters = [(5, 0, 68), (12, 4, 204)] if retained else [(8, 2, 204), (3, 5, 68)]
                run["workers_total_us"] = sum(cpu for cpu, _, _ in counters) * 1000
                run["workers_runqueue_us"] = sum(wait for _, wait, _ in counters) * 1000
                for i, (cpu, wait, count) in enumerate(counters):
                    run["batch_workers"][f"worker_{i}"].update(
                        runtime_ns=cpu * 1_000_000, runqueue_ns=wait * 1_000_000, downstream_connections=count)

        for pair in summarize(record)["batch_worker_comparisons"]:
            self.assertEqual(pair["cpu_per_connection_added_ms"],
                             dict(lower=round((12 - 8) / 204, 6), higher=round((5 - 3) / 68, 6)))
            self.assertEqual(pair["runnable_wait_per_connection_added_ms"],
                             dict(lower=round(-2 / 204, 6), higher=round(4 / 204 - 5 / 68, 6)))

        details = record["rounds"][0][0]["batch_workers"]
        for left, right in ((0, 272), (67, 204), (-1, 273), (68.0, 204)):
            with self.subTest(counts=(left, right)), patch.dict(details["worker_0"], downstream_connections=left), \
                    patch.dict(details["worker_1"], downstream_connections=right), self.assertRaises(ValueError):
                summarize(record)
        del details["worker_0"]["downstream_connections"]
        with self.assertRaisesRegex(ValueError, "worker counters"):
            summarize(record)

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
