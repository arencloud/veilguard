#!/usr/bin/env python3
"""Verify compile-only pair agreement with authenticated synthetic requests."""
import argparse
import copy
import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("paired", Path(__file__).with_name("test-paired-host.py"))
paired = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paired)


def run(lab):
    lab.certificates()
    policy = json.loads((paired.host.ROOT / "examples/phase2/policy.json").read_text())
    changed = copy.deepcopy(policy)
    changed["routes"][0]["remove_json_pointers"] = ["/customer/name"]
    invalid = copy.deepcopy(policy)
    invalid["routes"][0]["remove_json_pointers"] = ["/customer", "/customer/email"]
    for peer_policy, reason in [(policy, "policy-compiled"), (changed, "pair-mismatch"),
                                 (invalid, None)]:
        configs = [paired.policy(role, schema_version="phase2.compiler-alpha1", mode="compile_only",
                                 max_body_bytes=4096, require_peer_identity=True,
                                 identity_source="validated_mtls_listener", policy=document)
                   for role, document in [("front", policy), ("back", peer_policy)]]
        port = paired.proxy(lab, paired.host.ROOT / "dist/veilguard-paired.wasm",
                            *configs, tls=True, require_client_certificate=True)
        before = lab.received()
        result = paired.host.request(port, "/demo", body=paired.host.FIXTURE,
                                     tls_context=lab.tls_client("client"))
        paired.host.denied(result)
        actual = result[1].get("x-veilguard-reason")
        if reason is not None and actual != reason:
            known = ("request-rejected", "pair-mismatch", "policy-compiled", "pair-missing", "incomplete")
            raise AssertionError(f"Expected {reason}, observed {actual if actual in known else 'other'}, status {result[0]}")
        assert lab.received() == before, "Request headers reached the synthetic recipient"
    print("Matched and same-revision skewed policies distinguished. All three cases held recipient headers.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    (paired.host.ROOT / "tmp").mkdir(exist_ok=True)
    lab = paired.host.Lab(parser.parse_args().image)
    try:
        lab.start()
        run(lab)
    finally:
        lab.close()
