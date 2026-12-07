"""Accounting windows, clock uncertainty, tail selection and a duration-matched reference."""

import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "study", Path(__file__).resolve().parents[2] / "scripts/benchmark-throttle-windows.py"
)
study = importlib.util.module_from_spec(spec)
spec.loader.exec_module(study)


class ThrottleWindows(unittest.TestCase):
    def setUp(self):
        # The only increase was reported between times 90 and 100.
        self.samples = [(t, t, int(t >= 100)) for t in range(0, 201, 10)]
        self.requests = [(80, 120)] * 13 + [(89, 90)] * 243

    def test_tail_and_boundary_sensitivity(self):
        report = study.analyze(self.requests, self.samples, (-2, 2), 1)
        slow, other = report["slowest"], report["other"]
        self.assertEqual((slow["requests"], slow["hits_all_offsets"], slow["hits"]), (13, 13, 13))
        self.assertEqual((other["requests"], other["hits"], other["hits_any_offset"]), (243, 0, 243))
        self.assertEqual(report["changed_windows"], 1)

    def test_zero_throttling_is_valid(self):
        report = study.analyze(self.requests, [(a, b, 0) for a, b, _ in self.samples], (0, 0), 0)
        self.assertEqual(report["changed_windows"], 0)
        self.assertEqual(report["slowest"]["duration_matched_expected_hits"], 0)

    def test_invalid_trace_cannot_be_scored(self):
        for samples, offsets, total in ((self.samples[9:], (0, 0), 0),
                                       (self.samples[:-10], (0, 0), 0),
                                       (self.samples, (0, 0), 2),
                                       (self.samples, (0, study.PERIOD_NS + 1), 0),
                                       (self.samples + [(220, 220, 0)], (0, 0), 0)):
            with self.subTest(offsets=offsets, total=total), self.assertRaises(AssertionError):
                study.analyze(self.requests, samples, offsets, total)

    def test_duration_reference_merges_and_wraps_windows(self):
        windows = [(-5, 2), (1, 4), (8, 12)]
        # Coverage on a length-10 circle is [0,4] and [8,10], with one gap of length 4.
        self.assertAlmostEqual(study.expected_hits([(3, 4), (3, 5), (1, 5)], windows, 0, 10), 2.5)
        # One internal window leaves a single gap wrapping across zero.
        self.assertAlmostEqual(study.expected_hits([(3, 4)], [(4, 6)], 0, 10), 0.3)
