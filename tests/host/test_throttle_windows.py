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

    def test_phases_keep_the_end_to_end_tail_and_account_for_straddling(self):
        # Window [90,100]. Seven slow exchanges hit only TLS and six straddle TLS completion.
        requests = [(50, 70, 105, 150)] * 7 + [(50, 70, 95, 150)] * 6 + [(89, 90, 91, 92)] * 243
        report = study.analyze(requests, self.samples, (-2, 2), 1, phases=True)
        slow, other = report["slowest"], report["other"]
        self.assertEqual((slow["requests"], slow["hits"], slow["multiple_phase_hits"]), (13, 13, 6))
        self.assertEqual(slow["phases"]["tls"]["exclusive_hits"], 7)
        self.assertEqual(slow["phases"]["post_tls"]["hits"], 6)
        self.assertEqual(slow["phases"]["tcp"]["hits_any_offset"], 0)
        self.assertEqual(other["phases"]["tcp"]["hits"], 0)
        self.assertEqual(other["phases"]["tcp"]["hits_any_offset"], 243)
        self.assertEqual(sum(p["elapsed_ns"] for p in slow["phases"].values()), 13 * 100)
        self.assertEqual(sum(p["exclusive_hits"] for p in slow["phases"].values()) +
                         slow["multiple_phase_hits"], slow["hits"])

    def test_incomplete_or_reversed_phase_cannot_enter_either_cohort(self):
        for bad in ((80, 120), (80, 91, 90, 120), (80, 90, 120, 120)):
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                study.analyze([(80, 85, 95, 120)] * 255 + [bad], self.samples, (0, 0), 1, phases=True)

    def test_duration_reference_merges_and_wraps_windows(self):
        windows = [(-5, 2), (1, 4), (8, 12)]
        # Coverage on a length-10 circle is [0,4] and [8,10], with one gap of length 4.
        self.assertAlmostEqual(study.expected_hits([(3, 4), (3, 5), (1, 5)], windows, 0, 10), 2.5)
        # One internal window leaves a single gap wrapping across zero.
        self.assertAlmostEqual(study.expected_hits([(3, 4)], [(4, 6)], 0, 10), 0.3)
