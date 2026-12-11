"""Call-chain accounting, fallback labels, and paired comparisons."""
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent


def module(path):
    spec = spec_from_file_location(path.stem, path)
    result = module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


probe = module(HERE / "cpu-profile/sample.py")
report = module(HERE.parents[1] / "scripts/summarize-rate-sweep.py")


class WorkerCallers(unittest.TestCase):
    def test_scopes_symbols_and_preserves_every_sample(self):
        text = """10
          a __memmove_generic (/usr/lib/aarch64-linux-gnu/libc.so.6)
          b __copy (/lib/aarch64-linux-gnu/libc.so.6)
          c Envoy::Buffer::Instance::copyOut(int) (/usr/local/bin/envoy)

20
          a arbitrary_name (/tmp/perf-1.map)
          b v8::internal::Execution::CallWasm() (/usr/local/bin/envoy)

20
          a SSL_read (/usr/local/bin/envoy)

10
          a 0x1234 (/usr/lib/aarch64-linux-gnu/libc.so.6)
"""
        result = probe.collect_chains(text, ["10", "20"])
        self.assertEqual(result["worker_samples"], [2, 2])
        self.assertEqual(result["by_component"], {"shared_library": 3, "tls_or_crypto": 1})
        pairs = {p["function"]: p for p in result["library_paths"] if p["library"] == "libc.so.6"}
        self.assertEqual(pairs["__memmove_generic"]["caller"], "__copy")
        self.assertEqual(pairs["__memmove_generic"]["envoy_frame"], "Envoy::Buffer::Instance::copyOut")
        self.assertEqual(pairs["unresolved"]["caller"], "unavailable")
        self.assertNotIn("arbitrary_name", json.dumps(result))
        with self.assertRaises(ValueError):
            probe.collect_chains(text + "\nPERF_RECORD_LOST\n", ["10", "20"])

    def test_total_and_within_round_difference_are_calculated_per_library_function(self):
        record = json.loads((HERE / "worker-profile.json").read_bytes())
        record["format"] = "veilguard.phase2.worker-callers/1"
        for row in record["rounds"]:
            for r in row:
                p = r["profile"]
                n = p["by_component"].get("shared_library", 0)
                p["library_paths"] = ([dict(library="libc.so.6", function="memcpy", caller="unavailable",
                                            envoy_frame="unavailable", samples=n)] if n else [])
        data = report.summarize(record)
        self.assertEqual(data["functions"][0]["median_extra_samples"],
                         data["paired_samples"]["shared_library"]["median_extra_samples"])
        self.assertEqual(data["functions"][0]["retained"], data["samples"]["retained"]["shared_library"])
        items = record["rounds"][0][0]["profile"]["library_paths"]
        items.append(items[0])
        with self.assertRaises(ValueError):
            report.summarize(record)
        items.clear()
        with self.assertRaises(ValueError):
            report.summarize(record)
