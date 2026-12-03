#!/usr/bin/env python3
"""Read private acceptance receipts, emit only reviewed aggregate fields."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/mesh/lab"))
import phase2_pin
GROUPS = {
    "all": {"sidecar", "ambient", "ingress", "egress"},
    "sidecar": {"sidecar"},
    "ambient": {"ambient"},
    "gateways": {"ingress", "egress"},
}
H2_CHECKS = {
    "concurrent_edited_response",
    "partial_input_held",
    "split_detector_blocked",
    "response_detector_blocked",
    "recovery_after_cancel",
}


def summary(private):
    if not __debug__ or not private.resolve().is_relative_to(ROOT / "tmp"):
        raise ValueError("Expected private evidence under tmp and enabled assertions")
    baseline = json.loads(
        (ROOT / "deploy/istio/phase1-paired-artifact.json").read_bytes()
    )
    candidate = phase2_pin.selected(private)
    cleanup = json.loads((private / "cleanup-receipt.json").read_bytes())
    assert all(
        cleanup.get(key) is True
        for key in (
            "owned_resources_removed",
            "platform_specs_unchanged",
            "binding_removed_before_namespace_parameters",
        )
    )
    for stage in ("phase2_auth", "phase2_http2"):
        covered = set()
        for profile, names in GROUPS.items():
            path = private / f"receipt-{profile}-{stage}.json"
            if not path.exists():
                continue
            receipt = json.loads(path.read_bytes())
            assert receipt["stage"] == stage and set(receipt["profiles"]) == names
            assert receipt["normal_wasm_sha256"] == baseline["wasm_sha256"]
            assert receipt["candidate_wasm_sha256"] == candidate["wasm_sha256"]
            assert receipt["candidate_image"] == candidate["image"]
            assert receipt["recipient_and_probe_processes_stable"] is True
            assert receipt["platform_specs_unchanged"] is True
            covered.update(names)
        assert covered == GROUPS["all"], "Missing successful stage receipt"
    profiles = {}
    for name in sorted(GROUPS["all"]):
        observed = json.loads((private / f"phase2-{name}.json").read_bytes())
        expected = {
            "candidate_positive": 32,
            "candidate_resumed": 31,
            "two_workers": True,
            "requests_denied_before_recipient": 2,
            "responses_withheld": 2,
            "baseline_positive": 32,
            "rollback_positive": 32,
        }
        assert all(
            type(observed[k]) is type(v) and observed[k] == v
            for k, v in expected.items()
        )
        checks = json.loads((private / f"phase2-h2-{name}.json").read_bytes())
        assert all(checks.get(k) is True for k in H2_CHECKS)
        profiles[name] = dict(expected, http2={k: True for k in sorted(H2_CHECKS)})
    return {
        "format": "veilguard.phase2.mesh/1",
        "synthetic_only": True,
        "baseline_wasm_sha256": baseline["wasm_sha256"],
        "candidate_wasm_sha256": candidate["wasm_sha256"],
        "candidate_image": candidate["image"],
        "profiles": profiles,
        "owned_resources_removed": True,
        "platform_specs_unchanged": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-dir", required=True, type=Path)
    try:
        report = summary(parser.parse_args().private_dir)
    except (OSError, KeyError, ValueError, AssertionError, TypeError):
        raise SystemExit("Cannot verify complete private evidence.") from None
    print(json.dumps(report, indent=2))
