"""Tail statistics must retain the phases of each selected synthetic exchange."""

from email.message import Message
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "tail", Path(__file__).resolve().parents[2] / "scripts/benchmark-tail.py"
)
tail = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tail)


class TailTiming(unittest.TestCase):
    def test_tail_keeps_same_exchange_phases(self):
        # The slowest exchanges are TLS-bound. Combining separately ranked
        # phases would incorrectly assign the others' long waits to this tail.
        rows = []
        for i in range(256):
            row = dict.fromkeys(tail.STAGES, 0)
            tls, wait = (500, 5) if i < 13 else (5, 400)
            row.update(
                tls=tls,
                request_wait=wait,
                total=tls + wait,
                request_source="queue",
                response_source="tick",
            )
            rows.append(row)
        result = tail.summarize(rows)
        self.assertEqual(result["slowest_5pct"]["n"], 13)
        self.assertEqual(result["slowest_5pct"]["mean_us"]["request_wait"], 5)
        self.assertEqual(result["other_95pct"]["n"], 243)
        self.assertEqual(result["post_handshake_p95_us"], 400)
        self.assertEqual(result["slowest_5pct"]["tick_releases"]["response"], 13)

    def test_incomplete_or_duplicate_observations_cannot_be_scored(self):
        headers = Message()
        for key, value in (
            ("upstream", "100"),
            ("before", "312"),
            ("request", "10 300 tick"),
            ("response", "20 25 queue"),
        ):
            headers[tail.HEADER + key] = value
        self.assertEqual(tail.stages(headers, True)["before_upstream_other"], 2)
        for key in ("upstream", "before", "request", "response"):
            modified = Message()
            for field, value in headers.items():
                if field != tail.HEADER + key:
                    modified[field] = value
            with self.assertRaises(ValueError):
                tail.stages(modified, True)
            modified[tail.HEADER + key] = headers[tail.HEADER + key]
            modified[tail.HEADER + key] = headers[tail.HEADER + key]
            with self.assertRaises(ValueError):
                tail.stages(modified, True)
