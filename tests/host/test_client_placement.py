"""Protect CPU assignment, paired scoring and the separation from release results."""

from pathlib import Path
from types import SimpleNamespace
import json
import runpy
import unittest
from unittest.mock import call, patch

from linux_window_cpu import check_client_placement

ROOT = Path(__file__).resolve().parents[2]


class ClientPlacement(unittest.TestCase):
    def test_pinning_restores_the_original_mask_after_failure(self):
        pin = runpy.run_path(str(ROOT / "scripts/benchmark-client-placement.py"))["pin_client"]
        with patch("os.sched_getaffinity", create=True, return_value={1, 3}), patch("os.sched_setaffinity", create=True) as set_mask:
            with self.assertRaises(RuntimeError), pin(3):
                raise RuntimeError("batch failed")
        self.assertEqual(set_mask.call_args_list, [call(0, {3}), call(0, {1, 3})])

    def test_every_client_thread_must_have_the_selected_mask(self):
        threads = [SimpleNamespace(native_id=i) for i in range(5)]
        with patch("threading.enumerate", return_value=threads), patch("os.sched_getaffinity", create=True) as affinity:
            affinity.return_value = {3}
            check_client_placement(3, 4)
            self.assertEqual(affinity.call_args_list, [call(i) for i in range(5)])
            affinity.side_effect = [{3}] * 4 + [{1, 3}]
            with self.assertRaisesRegex(ValueError, "every client"):
                check_client_placement(3, 4)
            with self.assertRaisesRegex(ValueError, "every client"):
                check_client_placement(3, 3)

    def test_duplicate_spread_and_paired_placement_effect_use_each_round(self):
        summarize = runpy.run_path(str(ROOT / "scripts/summarize-rate-sweep.py"))["summarize"]
        record = json.loads((ROOT / "tests/host/vmware-client-placement.json").read_bytes())
        for i, block in enumerate(record["rounds"]):
            latencies = dict(shared_a=10 + i, shared_b=14 + i, other_a=9 + i, other_b=11 + i)
            for run in block:
                run["p95_ms"] = latencies[run["profile"]]
        summary = summarize(record)
        self.assertEqual(summary["by_placement"]["shared"]["absolute_gap_ms"], [4] * 8)
        self.assertEqual(summary["by_placement"]["other"]["pairs_within_2_ms"], 8)
        self.assertEqual(summary["shared_minus_other_round_p95_ms"], [2] * 8)
        self.assertNotIn("matched", summary)
        run = record["rounds"][0][0]
        with patch.dict(run["handshakes"], timed_full=255), self.assertRaisesRegex(ValueError, "plain-router batch"):
            summarize(record)
        record["rounds"][0].reverse()
        with self.assertRaisesRegex(ValueError, "Unbalanced"):
            summarize(record)
