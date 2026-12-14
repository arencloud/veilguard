"""Reconcile per-exchange ordering before aggregating the matched client cohorts."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]


class RequestReceipt(unittest.TestCase):
    def test_join_handles_overlap_ties_and_nanosecond_differences(self):
        reuse = runpy.run_path(str(ROOT / "scripts/benchmark-connection-reuse.py"))
        # All three first writes truncate to 2 us. Slots 0–12 are the tail.
        def line(slot, receipt):
            return f"{slot} 2 0 0 2 0 2 {receipt} 2500".encode()

        lines = [line("-", 2501)] * 16
        lines += [line(i, (2501, 2500, 2499)[i % 3]) for i in reversed(range(256))]
        groups = dict(slow_client=range(13), other_clients=range(13, 256))

        def join(rows):
            return reuse["join_client_spans"](b"\n".join(rows), 272, groups, request_receipt=True)

        tail = join(lines)["slow_client"]
        self.assertEqual(tail["request_receipt_ns"], 13 * 2500 + 1)
        self.assertEqual(tail["before_forward_after_receipt_ns"], 4)
        self.assertEqual(tail["before_forward_during_receipt_ns"], 13 * 2500 - 4)
        self.assertEqual([tail["write_" + order + "_receipt_end"] for order in ("before", "at", "after")], [5, 4, 4])
        for bad in (b"0 2 0 0 2 0 2 2500", b"0 2 0 0 2 0 2 - 2500", b"0 2 0 0 2 0 2 2500 3000"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                join(lines[:-1] + [bad])
        with self.assertRaisesRegex(ValueError, "Invalid downstream request timing"):
            join([b"- 2 0 0 2 0 2 - 2500"] + lines[1:])

    def test_summary_rejects_missing_or_inconsistent_partitions(self):
        summarize = runpy.run_path(str(ROOT / "scripts/summarize-rate-sweep.py"))["summarize"]
        record = json.loads((ROOT / "tests/host/vmware-header-spans.json").read_bytes())
        baseline = summarize(record)
        record["format"] = "veilguard.phase2.request-receipt/1"
        with self.assertRaisesRegex(ValueError, "Incomplete matched Envoy intervals"):
            summarize(record)
        for block in record["rounds"]:
            for run in block:
                for cohort in run.get("completion", {}).values():
                    ns = cohort["before_forward_us"] * 1000
                    cohort.update(request_receipt_ns=ns, before_forward_during_receipt_ns=ns,
                                  before_forward_after_receipt_ns=0, write_before_receipt_end=0,
                                  write_at_receipt_end=cohort["exchanges"], write_after_receipt_end=0)
        summary = summarize(record)
        self.assertEqual(summary["matched"], baseline["matched"])
        self.assertEqual(summary["joined_envoy_ms"]["slow_client"]["write_order_counts"]["router"]["write_at_receipt_end"], 104)
        for override in (dict(write_at_receipt_end=0), dict(request_receipt_ns=1),
                         dict(before_forward_after_receipt_ns=1), dict(before_forward_us=0)):
            with self.subTest(override=override), patch.dict(cohort, override), self.assertRaises(ValueError):
                summarize(record)
        with patch.dict(record, format="veilguard.phase2.client-header-spans/1"), self.assertRaises(ValueError):
            summarize(record)
