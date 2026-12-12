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

    def test_default_clients_must_retain_both_eligible_cpus(self):
        threads = [SimpleNamespace(native_id=i) for i in range(5)]
        mask = frozenset({1, 3})
        with patch("threading.enumerate", return_value=threads), patch("os.sched_getaffinity", create=True) as affinity:
            affinity.return_value = mask
            check_client_placement(mask, 4)
            affinity.side_effect = [mask] * 4 + [{3}]
            with self.assertRaisesRegex(ValueError, "every client"):
                check_client_placement(mask, 4)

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
        with patch.dict(run["handshakes"], timed_full=255), self.assertRaisesRegex(ValueError, "placement batch"):
            summarize(record)
        record["rounds"][0].reverse()
        with self.assertRaisesRegex(ValueError, "Unbalanced"):
            summarize(record)

    def test_matched_effect_uses_each_placements_own_router_in_the_same_round(self):
        summarize = runpy.run_path(str(ROOT / "scripts/summarize-rate-sweep.py"))["summarize"]
        record = json.loads((ROOT / "tests/host/vmware-matched-placement.json").read_bytes())
        shared = [-3, 0, 0, 2, 2, 2, 12, 12]
        other = [1, 1, 1, 1, 4, 4, 4, 4]
        for i, block in enumerate(record["rounds"]):
            latencies = dict(shared_router=12 + i, shared_retained=12 + i + shared[i],
                             other_router=30 - i, other_retained=30 - i + other[i])
            for run in block:
                run["p95_ms"] = latencies[run["profile"]]
        summary = summarize(record)
        self.assertEqual(summary["by_placement"]["shared"], dict(added_p95_ms=shared, median_added_p95_ms=2, within_2_ms=6))
        self.assertEqual(summary["by_placement"]["other"], dict(added_p95_ms=other, median_added_p95_ms=2.5, within_2_ms=4))
        self.assertEqual(summary["median_shared_minus_other_added_ms"], -1)
        for run in record["rounds"][0]:
            expected = 272 if run["profile"].endswith("_retained") else 0
            with patch.dict(run["success_events"], request=expected + 1), self.assertRaisesRegex(ValueError, "enforcement events"):
                summarize(record)
        with patch.dict(record, wasm_sha256="0" * 64), self.assertRaisesRegex(ValueError, "placement profile"):
            summarize(record)

    def test_shared_minus_default_scores_preserve_pairing_and_mask_contract(self):
        summarize = runpy.run_path(str(ROOT / "scripts/summarize-rate-sweep.py"))["summarize"]
        record = json.loads((ROOT / "tests/host/vmware-default-vs-shared.json").read_bytes())
        for i, block in enumerate(record["rounds"]):
            scores = dict(shared_router=12 + i, shared_retained=14 + i,
                          default_router=30 - i, default_retained=28)
            for run in block:
                run["p95_ms"] = scores[run["profile"]]
        result = summarize(record)
        self.assertEqual(result["by_placement"]["default"]["added_p95_ms"], list(range(-2, 6)))
        self.assertEqual(result["by_placement"]["default"]["within_2_ms"], 5)
        self.assertEqual(result["by_placement"]["shared"]["within_2_ms"], 8)
        self.assertEqual(result["shared_minus_default_added_p95_ms"], list(range(4, -4, -1)))
        self.assertEqual(result["median_shared_minus_default_added_ms"], 0.5)
        with patch.dict(record["placement"]["default"], fixture="second"), self.assertRaisesRegex(ValueError, "placement profile"):
            summarize(record)
