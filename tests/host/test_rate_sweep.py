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
