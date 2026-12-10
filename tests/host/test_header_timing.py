"""Check the evidence needed to compare two short guest intervals with one."""
import unittest
from test_rate_sweep import report, script

bench = script("benchmark-header-timing")


def record():
    snapshots = 544
    rounds = []
    for index in range(6):
        block = []
        for n, build in bench.round_order(index):
            two = build == "two_pass"
            calls = (2, 1, 1, 0) if two else (1, 0, 0, 1)
            elapsed = (10, 9 + n, 8 + n, 7 + n)
            block.append({
                "build": build, "extra_fields": n,
                "handshakes": {"warmup_full": 16, "timed_full": 256, "warmup_resumed": 0, "timed_resumed": 0},
                "success_events": {"request": 272, "response": 272},
                "observed_fields": {"min": 14 + n, "max": 14 + n, "sum": (14 + n) * snapshots},
                "operations": {op: {"calls": c * snapshots, "elapsed_ns": c * snapshots * t}
                               for op, c, t in zip(bench.OPS, calls, elapsed)},
            })
        rounds.append(block)
    return {"format": "veilguard.phase2.header-timing/1", "extra_field_counts": [0, 8, 32],
            "warmup_per_proxy": 16, "timed_per_proxy": 256, "rounds": rounds}


class HeaderTiming(unittest.TestCase):
    def test_subtracts_one_blank_per_interval_and_preserves_signed_results(self):
        summary = report.summarize(record())
        base = summary["by_extra_fields"][0]
        self.assertEqual(base["two_pass"]["adjusted_ns"], -3)
        self.assertEqual(base["single_pass"]["adjusted_ns"], -3)
        self.assertEqual(summary["paired_change_in_delta_32_vs_0_ns"], -32)
        self.assertEqual(summary["by_extra_fields"][32]["lower_rounds"], 6)

    def test_rejects_missing_or_incomparable_evidence(self):
        for field, key in (("operations", "scope"), ("success_events", "request"),
                           ("handshakes", "timed_full"), ("observed_fields", "sum")):
            data = record()
            del data["rounds"][0][2][field][key]
            with self.subTest(field=field), self.assertRaises(ValueError):
                report.summarize(data)
        data = record()
        data["rounds"][-1] = data["rounds"][0]
        with self.assertRaises(ValueError):
            report.summarize(data)

    def test_collects_only_fixed_numeric_guest_records(self):
        prefix = b"[info] wasm log lab: vg_headers "
        fields = b"14 14 28 4 200 2 300 2 400 0 0 0"
        totals, widths, ordinary = bench.parse_logs(b"other\n" + prefix + fields)
        self.assertEqual(totals["scope"], {"calls": 2, "elapsed_ns": 300})
        self.assertEqual(widths, {"min": 14, "max": 14, "sum": 28})
        self.assertEqual(ordinary, b"other")
        for invalid in (fields + b" unexpected", fields[:-1] + b"1", fields.replace(b" 28 ", b" 27 ")):
            with self.assertRaises(ValueError):
                bench.parse_logs(prefix + invalid)
