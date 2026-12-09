"""Protect run order and the higher-rate comparison's eligibility rules."""

import importlib.util
from itertools import permutations
from pathlib import Path
import unittest


def script(name):
    source = Path(__file__).resolve().parents[2] / "scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bench = script("benchmark-connection-reuse")
report = script("summarize-rate-sweep")


class RateSweep(unittest.TestCase):
    def test_orders_rotate_before_repeating(self):
        orders = [bench.sweep_rates(i) for i in range(8)]
        self.assertEqual(set(orders[:6]), set(permutations((300, 450, 600))))
        for position in range(3):
            column = [order[position] for order in orders]
            for rate in bench.SWEEP_RATES:
                self.assertIn(column.count(rate), (2, 3))

    def test_one_slot_limit_uses_exact_count_and_both_rates(self):
        run = {"requests_per_second": 600, "schedule": {"late_by_slot": 13, "starts_per_second": 600}}
        self.assertTrue(report.on_schedule(run, 600, 256))
        run["schedule"]["late_by_slot"] = 14
        self.assertFalse(report.on_schedule(run, 600, 256))
        run["schedule"]["late_by_slot"] = 0
        run["schedule"]["starts_per_second"] = 569
        self.assertFalse(report.on_schedule(run, 600, 256))
        run["schedule"]["starts_per_second"] = 600
        run["requests_per_second"] = 569
        self.assertFalse(report.on_schedule(run, 600, 256))

    def test_empty_subset_has_no_latency_estimate(self):
        self.assertEqual(report.paired_stats([]), {"pairs": 0})

    def test_completion_tail_keeps_whole_streams_and_threshold_ties(self):
        data = (b"3 4 2 10\n" * 17 + b"31 2 1 34\n" + b"1 2 30 34\n" + b"1 2 50 53\n")
        result = bench.completion_stats(data, 20)
        self.assertEqual(result["total_p95_us"], 34)
        tail = result["at_or_above_total_p95"]
        self.assertEqual(tail["streams"], 3)
        self.assertEqual(tail["response_forward"]["sum_us"], 81)
        self.assertEqual(tail["before_forward"]["sum_us"], 33)
        self.assertEqual(result["all"]["response_forward"]["p95_us"], 30)

    def test_completion_parser_rejects_missing_extra_and_inconsistent_fields(self):
        for data in (b"", b"1 2 - 3", b"1 2 3 6 extra", b"1 2 3 5", b"1 2 3 9", b"1 2 3 6\n1 2 3 6"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                bench.completion_stats(data, 1)

    def test_body_end_keeps_both_orders_and_unresolved_ties(self):
        data = b"2 3 6 11 20 25\n2 3 9 14 2 7\n2 3 5 10 5 10"
        result = bench.completion_stats(data, 3, body_end=True)
        all_rows = result["all"]
        for field in ("downstream_first", "same_microsecond", "upstream_complete_first"):
            self.assertEqual(all_rows[field], 1)
        self.assertEqual(all_rows["upstream_receipt"]["sum_us"], 27)
        self.assertEqual(all_rows["forward_during_receipt"]["sum_us"], 13)
        self.assertEqual(all_rows["forward_after_receipt"]["sum_us"], 7)
        self.assertEqual(all_rows["signed_gap"]["sum_us"], -7)
        self.assertEqual(result["at_or_above_total_p95"]["streams"], 2)
        with self.assertRaises(ValueError):
            bench.completion_stats(b"2 3 6 11 20 19", 1, body_end=True)
