"""Preserve conservative V8 code attribution and verify LLD function boundaries."""
from copy import deepcopy
import json
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent


def module(path):
    spec = spec_from_file_location(path.stem, path)
    result = module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


join = module(HERE / "cpu-profile/sample.py").join_guest_samples
names = module(HERE / "guest-symbols/guest_names.py").function_names


class GuestSymbols(unittest.TestCase):
    def test_exact_half_open_ranges_and_changes(self):
        before = (b"10 10 JS:wasm-function[3]-3-turbofan\n"
                  b"10 10 JS:wasm-function[3]-3-turbofan\n"
                  b"18 4 JS:wasm-function[4]-4-turbofan\n"
                  b"20 2 Builtin:WasmToJs\n")
        output = "\n".join(f" {tid} {pc:x} (/tmp/perf-1.map)" for tid, pc in
                           ((4, 16), (4, 24), (4, 31), (5, 32), (5, 34), (5, 64)))
        result = join(output, ["4", "5"], before, before+b"40 2 JS:wasm-function[5]-5-turbofan\n")
        self.assertEqual(result["coverage"], dict(resolved=2, ambiguous=1, other_v8_code=1, unmapped=1, changed=1))
        self.assertEqual(result["function_samples"], {3: 2})
        for bad in (output+"\nPERF_RECORD_LOST", output.replace(" 5 ", " 7 ")):
            with self.assertRaises(ValueError):
                join(bad, ["4", "5"], before, before)
        with self.assertRaises(ValueError):
            join(output, ["4", "5"], before, b"")

    def test_index_includes_imports_and_matches_export(self):
        # One function import and one exported definition with a two-byte body.
        binary = (b"\0asm\1\0\0\0\x01\x04\x01\x60\0\0"
                  b"\x02\x09\x01\x03env\x01f\0\0\x03\x02\x01\0"
                  b"\x07\x05\x01\x01g\0\x01\x0a\x04\x01\x02\0\x0b")
        offset = len(binary) - 6 + 1
        table = f" - {offset-1:x} 6 CODE\n - {offset:x} 3                 g"
        self.assertEqual(names(binary, table), {1: "g"})
        for invalid in (table[:-1]+"f", table.replace(" 3 ", " 2 "), table.splitlines()[0]):
            with self.assertRaises(ValueError):
                names(binary, invalid)

    def test_summary_rejects_incomplete_aggregate(self):
        summarize = module(HERE.parents[1] / "scripts/summarize-rate-sweep.py").summarize
        for filename in ("guest-symbols.json", "guest-symbols-repeat.json"):
            with self.subTest(filename=filename):
                session = json.loads((HERE / filename).read_bytes())
                summary = summarize(session)
                self.assertEqual(len(summary["runs"]), 4)
                self.assertEqual(sum(f["samples"] for f in summary["retained_functions"]),
                                 sum(r["resolved"] for r in summary["runs"][2:]))
        record = json.loads((HERE / "guest-symbols.json").read_bytes())
        broken = deepcopy(record)
        broken["runs"][1]["counters"]["success_events"]["response"] -= 1
        with self.assertRaises(ValueError):
            summarize(broken)
        broken = deepcopy(record)
        counts = broken["runs"][0]["profile"]["function_samples"]
        known = str(broken["known_control_index"])
        other = next(i for i in counts if i != known)
        counts[other] += counts[known] - 1
        counts[known] = 1
        with self.assertRaises(ValueError):
            summarize(broken)
        broken = deepcopy(record)
        broken["runs"][2]["profile"]["worker_samples"][0] += 1
        with self.assertRaises(ValueError):
            summarize(broken)

    def test_extended_lead_requires_four_outright_wins(self):
        summarize = module(HERE.parents[1] / "scripts/summarize-rate-sweep.py").summarize
        pilot = json.loads((HERE / "guest-symbols-repeat.json").read_bytes())
        symbols = pilot["symbols"]["retained"][:2]
        ids = [str(entry["index"]) for entry in symbols]
        runs = []
        for i, counts in enumerate(([5, 3], [5, 3], [5, 3], [4, 4], [4, 4], [3, 5])):
            row = deepcopy(pilot["runs"][2 + i % 2])
            for w in row["windows"]:
                w["exchanges"] = 2048
            row["discarded_tls_eof_runs"] = 0
            row["full_handshakes"] = 8208
            row["counters"] = {k: 8208 for k in row["counters"] if k != "success_events"}
            row["counters"]["success_events"] = dict(request=8208, response=8208)
            row["profile"] = dict(worker_samples=[5, 5], coverage=dict(resolved=8, outside_perf_map=2),
                                  function_samples=dict(zip(ids, counts)))
            runs.append(row)
        record = dict(format="veilguard.phase2.extended-guest-profile/1", synthetic_only=True, frequency_hz=199,
                      v8_inlining="default", envoy_image=pilot["envoy_image"], profiler_image=pilot["profiler_image"],
                      wasm_sha256=pilot["wasm_sha256"]["retained"], first_defined_index=pilot["first_defined_index"]["retained"],
                      definition_count=pilot["definition_counts"]["retained"], symbols=symbols, runs=runs)
        self.assertIsNone(summarize(record)["selected_index"])
        self.assertEqual(len(summarize(record)["runs"][3]["leaders"]), 2)
        runs[3]["profile"]["function_samples"] = dict(zip(ids, [5, 3]))
        self.assertEqual(summarize(record)["selected_index"], int(ids[0]))
        runs[3]["windows"][1]["exchanges"] -= 1
        with self.assertRaises(ValueError):
            summarize(record)
