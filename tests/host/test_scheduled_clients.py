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
        def client(index, clients, rate, epoch, warmup, timed, send_one):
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
