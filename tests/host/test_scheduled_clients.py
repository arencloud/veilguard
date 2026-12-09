"""Fixed-rate measurement must retain deadlines and count delay when requests overrun."""

import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "bench", Path(__file__).resolve().parents[2] / "scripts/benchmark-host.py"
)
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


class ScheduledClients(unittest.TestCase):
    def test_deadlines_survive_late_warmup_and_stagger_by_client(self):
        for index in range(4):
            with self.subTest(index=index):
                now = 0
                durations = iter([27_000_000, 1_000_000, 2_000_000])

                def sleep(seconds):
                    nonlocal now
                    now += round(seconds * 1_000_000_000)

                def send_one():
                    nonlocal now
                    start = now
                    now += next(durations)
                    return start, now

                with patch.object(bench.time, "perf_counter_ns", side_effect=lambda: now), \
                     patch.object(bench.time, "sleep", side_effect=sleep):
                    measured = bench.scheduled_client(index, 4, 200, 0, 1, 2, send_one)

                offset = 5_000_000 * index
                self.assertEqual(measured, [
                    (offset + 20_000_000, offset + 27_000_000, offset + 28_000_000),
                    (offset + 40_000_000, offset + 40_000_000, offset + 42_000_000),
                ])

    def test_scheduled_latency_counts_wait_before_the_exchange(self):
        def client(index, clients, rate, epoch, warmup, timed, send_one, *, keep_warmup=False):
            slots = [epoch + (index + i * clients) * 5_000_000 for i in range(timed)]
            return [(due, due + 6_000_000, due + 7_000_000) for due in slots]

        with patch.object(bench, "scheduled_client", side_effect=client):
            sample = bench.measure_scheduled(1, range(4), "/", b"", b"", None, 200)
        self.assertEqual(sample["successful_requests"], 256)
        self.assertEqual(sample["latency_ms"]["p95"], 1.0)
        self.assertEqual(sample["requests_per_second"], round(256 / 1.282, 2))
        self.assertEqual(sample["schedule"], {
            "starts_per_second": 200.0,
            "start_lag_p95_ms": 6.0,
            "start_lag_max_ms": 6.0,
            "late_by_slot": 256,
            "scheduled_to_end_p95_ms": 7.0,
        })

    def test_overlap_uses_only_the_previous_exchange_on_the_same_client(self):
        # The first timed slot falls before the warmup even starts. Other cases
        # put the deadline within the previous exchange or after it is complete.
        batches_ms = [[(0, 4, 10), (2, 12, 14), (13, 15, 16), (20, 20, 21)],
                      [(0, 0, 1), (2, 3, 5)]]
        batches = [[tuple(n * 1_000_000 for n in sample) for sample in batch] for batch in batches_ms]
        result = bench.start_delay_parts(batches, 1, 500)
        self.assertEqual(result["all"], {
            "requests": 4, "overlaps_previous": 2, "delay_ns": 13_000_000,
            "before_previous_ns": 2_000_000, "in_flight_ns": 7_000_000, "after_previous_ns": 4_000_000,
        })
        # A delay of exactly one slot counts, a shorter delay does not.
        self.assertEqual(result["late_by_slot"], {
            "requests": 2, "overlaps_previous": 2, "delay_ns": 12_000_000,
            "before_previous_ns": 2_000_000, "in_flight_ns": 7_000_000, "after_previous_ns": 3_000_000,
        })

    def test_preceding_phase_overlap_clips_each_span_to_the_delay_window(self):
        # The first timed deadline cuts through the warmup TLS phase. Next,
        # the previous exchange starts after the deadline, then finishes
        # before the following deadline. The second client contributes HTTP only.
        batches = [[(0, 0, 9), (3, 10, 15), (9, 16, 20), (21, 21, 28)],
                   [(0, 0, 5), (4, 6, 8)]]
        bounds = [[(0, 2, 6, 9), (10, 12, 14, 15), (16, 17, 18, 20), (21, 23, 24, 28)],
                  [(0, 1, 3, 5), (6, 6, 7, 8)]]
        scale = lambda rows: [[tuple(n * 1_000_000 for n in sample) for sample in batch] for batch in rows]
        batches, bounds = scale(batches), scale(bounds)
        parts = bench.start_delay_parts(batches, 1, 400)
        phases = bench.previous_phase_overlap(batches, bounds, 1, 400, parts)
        for group, expected in (("all", [2, 5, 5]), ("late_by_slot", [2, 5, 4])):
            self.assertEqual([v["overlap_ns"] for v in phases[group].values()], [n * 1_000_000 for n in expected])
        self.assertEqual(phases["all"]["http"]["overlapping_requests"], 3)
        self.assertEqual(phases["late_by_slot"]["tls"]["duration_ns"], 6_000_000)
        bounds[0][0] = (1, 2, 6, 9)
        with self.assertRaises(AssertionError):
            bench.previous_phase_overlap(batches, bounds, 1, 400, parts)

    def test_envoy_times_belong_to_predecessor_including_last_warmup(self):
        # Both starts are one slot late. Only the first overlaps the header wait.
        batches = [[(0, 0, 8), (2, 8, 10), (9, 11, 12)]]
        bounds = [[(0, 1, 5, 8), (8, 9, 9, 10), (11, 11, 12, 12)]]
        ns = lambda rows: [[tuple(n * 1_000_000 for n in sample) for sample in batch] for batch in rows]
        result = bench.preceding_envoy_times(ns(batches), ns(bounds), [[(31, 44), (12, 2), (99, 99)]], 1, 500)
        self.assertEqual(result["all"], result["late_by_slot"])
        self.assertEqual(result["all"]["before_forward_us"], 43)
        self.assertEqual(result["all"]["upstream_first_byte_us"], 46)
        self.assertEqual(result["late_header_overlap"], {
            "requests": 1, "before_forward_us": 31, "upstream_first_byte_us": 44,
            "client_header_wait_ns": 4_000_000, "client_header_overlap_ns": 3_000_000,
            "before_longer": 0, "equal": 0,
        })
