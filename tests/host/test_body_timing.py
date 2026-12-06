"""Check the direction and call-site mapping used in published body timings."""

import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "hostcalls", Path(__file__).resolve().parents[2] / "scripts/benchmark-hostcalls.py"
)
hostcalls = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hostcalls)


class BodyTimingRecords(unittest.TestCase):
    def test_interleaved_directions_accumulate_each_operation(self):
        raw = (b"wasm log front: vg_body request 1 4 2 20 1 6 1 8 0\n"
               b"wasm log back: vg_body response 2 5 2 10 2 9 2 11 0\n"
               b"wasm log front: vg_body request 1 3 0 0 1 7 1 9 0")
        groups, _ = hostcalls.totals(raw, body=True)
        for side, expected in (("request", (7, 20, 13, 17)), ("response", (5, 10, 9, 11))):
            for op, ns in zip(("clock_pair", "read_input", "write_edit", "read_back"), expected, strict=True):
                self.assertEqual(groups[f"{side}_{op}"], {"calls": 2, "elapsed_ns": ns})

    def test_invalid_or_unrecognized_observations_are_rejected(self):
        for record in (b"request 1 1 1 2 1 3 1 4 1", b"both 1 1 1 2 1 3 1 4 0",
                       b"request 1 1 1 2 1 3 0", b"response 1 1 1 2 1 3 1 4 0 extra"):
            with self.subTest(record=record), self.assertRaises(AssertionError):
                hostcalls.totals(b"wasm log front: vg_body " + record, body=True)
