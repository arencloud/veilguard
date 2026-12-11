"""Check the evidence needed to compare two short guest intervals with one."""
from email.message import Message
from itertools import permutations
import unittest
from fixture import lab_fields_match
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


def map_record():
    data = record()
    data["format"] = "veilguard.phase2.request-map-timing/1"
    for index, order in enumerate(permutations(bench.WIDTHS)):
        rows = {r["extra_fields"]: r for r in data["rounds"][index] if r["build"] == "two_pass"}
        data["rounds"][index] = [rows[n] for n in order]
        for n, row in rows.items():
            row.update(build="request_map", map_operations={
                "clock_pair": {"calls": 544, "elapsed_ns": 10 * 544},
                "map_read": {"calls": 544, "elapsed_ns": (8 + 4 * n) * 544},
            })
    return data


def value_record():
    data = map_record()
    data.update(format="veilguard.phase2.request-value-timing/1", extra_field_counts=[8],
                value_lengths_bytes=list(bench.VALUE_BYTES))
    sizes = dict(zip(bench.WIDTHS, bench.VALUE_BYTES))
    for block in data["rounds"]:
        for row in block:
            row.update(value_bytes=sizes[row["extra_fields"]], extra_fields=8, fixture_verified_requests=272,
                       observed_fields={"min": 16, "max": 17, "sum": 33 * 272})
    return data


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

    def test_map_timer_and_scan_have_separate_calibration(self):
        summary = report.summarize(map_record())
        base = summary["by_extra_fields"][0]
        self.assertEqual(base["map_adjusted_ns"], -2)
        self.assertEqual(base["paired_map_minus_scan_ns"], 1)
        self.assertEqual(summary["paired_map_growth_32_vs_0_ns"], 128)
        self.assertEqual(summary["map_grew_rounds"], 6)

    def test_rejects_missing_map_read_or_repeated_order(self):
        for op in ("clock_pair", "map_read"):
            data = map_record()
            data["rounds"][0][0]["map_operations"][op]["calls"] -= 1
            with self.subTest(op=op), self.assertRaises(ValueError):
                report.summarize(data)
        data = map_record()
        data["rounds"][-1] = data["rounds"][0]
        with self.assertRaises(ValueError):
            report.summarize(data)

    def test_aggregates_only_complete_numeric_map_read_records(self):
        prefix = b"[info] wasm log lab: vg_request_map "
        line = prefix + b"2 10 2 110 0"
        totals, ordinary = bench.parse_map_logs(b"other\n" + line + b"\n" + line)
        self.assertEqual(totals, {"clock_pair": {"calls": 4, "elapsed_ns": 20},
                                  "map_read": {"calls": 4, "elapsed_ns": 220}})
        self.assertEqual(ordinary, b"other")
        for invalid in (b"2 10 2 110 1", b"2 10 1 110 0", b"2 10 2 110 0 field", b"0 0 0 0 0"):
            with self.assertRaises(ValueError):
                bench.parse_map_logs(prefix + invalid)

    def test_fixed_width_summary_pairs_lengths_and_requires_evidence(self):
        summary = report.summarize(value_record())
        self.assertEqual(summary["paired_map_growth_1024_vs_16_ns"], 128)
        self.assertEqual(summary["by_value_bytes"][16]["map_adjusted_ns"], -2)
        for change in ({"extra_fields": 7}, {"value_bytes": 64}, {"fixture_verified_requests": 271},
                       {"observed_fields": {"min": 16, "max": 17, "sum": 8975}}):
            data = value_record()
            data["rounds"][0][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                report.summarize(data)

    def test_fixture_requires_eight_exact_values_and_rejects_duplicate_fields(self):
        for size in bench.VALUE_BYTES:
            fields = bench.fields(8, size)
            expected = sorted(fields.items())
            self.assertEqual(len(expected), 8)
            self.assertTrue(all(len(v.encode("ascii")) == size for v in fields.values()))
            headers = Message()
            for name, value in reversed(expected):
                headers[name.upper()] = value
            headers["Accept"] = "*/*"
            self.assertTrue(lab_fields_match(headers, expected))
            name, value = expected[0]
            headers[name] = value
            self.assertFalse(lab_fields_match(headers, expected))
            del headers[name]
            self.assertFalse(lab_fields_match(headers, expected))
            headers[name] = value[:-1]
            self.assertFalse(lab_fields_match(headers, expected))
