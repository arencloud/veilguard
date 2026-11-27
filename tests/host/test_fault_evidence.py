"""Attribution must reject stale errors, loading failures and the wrong role."""
import unittest
from fault_evidence import compare, snapshot


def stats(count, role="front"):
    return {"stats": [{"name": f"wasmcustom.veilguard.lab.{role}.trap_attempts", "value": count}]}


class FaultAttribution(unittest.TestCase):
    def test_requires_both_fresh_independent_signals(self):
        error = "Function: proxy_on_request_headers failed: Uncaught RuntimeError: unreachable\n"
        initial = snapshot(stats(1), error, "front", "trap_on_request")
        for counters, logs in ((stats(1), error * 2), (stats(2), error),
                               (stats(2), "Unable to load Wasm module"), (stats(2, "back"), error * 2)):
            self.assertFalse(compare(initial, snapshot(counters, logs, "front", "trap_on_request"))["runtime_cause_verified"])
        self.assertTrue(compare(initial, snapshot(stats(2), error * 2, "front", "trap_on_request"))["runtime_cause_verified"])

    def test_rejects_reset_ambiguous_or_unbounded_evidence(self):
        self.assertFalse(compare({"attempts": 3, "request_runtime_errors": 3},
                                 {"attempts": 1, "request_runtime_errors": 4})["runtime_cause_verified"])
        for bad in ({"stats": stats(1)["stats"] * 2}, stats(True), stats(-1)):
            with self.assertRaises(ValueError):
                snapshot(bad, "", "front", "trap_on_request")
        with self.assertRaises(ValueError):
            snapshot(stats(0), "x" * (4 * 1024 * 1024 + 1), "front", "trap_on_request")
        with self.assertRaises(ValueError):
            snapshot(stats(0), "", "caller-supplied-role", "trap_on_request")


if __name__ == "__main__":
    unittest.main()
