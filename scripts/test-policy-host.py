#!/usr/bin/env python3
"""Verify policy agreement and recipient-visible JSON edits under mutual TLS."""
import argparse
import copy
import importlib.util
import json
import socket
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

def removal_port(lab, policy, direction):
    configs = [paired.policy(role, schema_version="phase2.removal-alpha1", mode="json_removal",
                             direction=direction, max_body_bytes=policy["limits"]["max_body_bytes"],
                             require_peer_identity=True, identity_source="validated_mtls_listener",
                             policy=policy) for role in ("front", "back")]
    return paired.proxy(lab, paired.host.ROOT / "dist/veilguard-paired.wasm", *configs,
                        tls=True, require_client_certificate=True)


def removal(lab):
    policy = json.loads((paired.host.ROOT / "examples/phase2/policy.json").read_text())
    port = removal_port(lab, policy, "response")
    context = lab.tls_client("client")
    status, headers, body = paired.host.request(port, "/demo", tls_context=context)
    assert status == 200 and body == b'{"customer":{"name":"Example"},"count":9007199254740993}'
    assert headers.get("cache-control") == "no-store"

    # Preserve bytes received before a reset. A high-level HTTP client's exception
    # alone cannot prove that the original response headers or body stayed held.
    before = lab.received()
    observed = bytearray()
    with socket.create_connection(("127.0.0.1", port), timeout=4) as tcp:
        with context.wrap_socket(tcp, server_hostname="127.0.0.1") as wire:
            wire.sendall(b"GET /demo?duplicate HTTP/1.1\r\nHost: lab\r\nConnection: close\r\n\r\n")
            while True:
                try:
                    chunk = wire.recv(4096)
                except ConnectionResetError:
                    break
                if not chunk:
                    break
                observed.extend(chunk)
                assert len(observed) < 4096
    assert lab.received() == before + 1
    assert not observed or observed.startswith(b"HTTP/1.1 403 ")
    assert not any(marker in observed.lower() for marker in
                   (b"x-lab-protected", b"synthetic-private", b"customer", b"email"))
    print("Response-only rule preserved the large integer and withheld duplicate-key response headers and bytes.")

    # The existing fixture produces a successful response only if the upstream
    # actually received the expected redacted request and no stale validators.
    rule = policy["routes"][0]
    rule["path"] = "/replacement"
    policy["routes"].append(dict(rule, id="synthetic-request", direction="request"))
    port = removal_port(lab, policy, "both")
    from fixture import REPLACEMENT_OUTPUT, VALIDATORS
    headers = {name: "synthetic-stale" for name in VALIDATORS}
    payload = b' { "customer" : {"name":"Example","email":[false,null,2]}, "count":2 } '
    for chunked in (False, True):
        status, received, body = paired.host.request(port, "/replacement", body=payload, headers=headers,
                                                     chunked=chunked, tls_context=context)
        assert status == 200 and body == REPLACEMENT_OUTPUT
        assert not {k.lower() for k in received}.intersection(k.lower() for k in VALIDATORS)
    before = lab.received()
    for path, data, fields in [
        ("/replacement", b'{"customer":{"email":{"a":1,"a":2}}}', {}),
        ("/replacement", b'{"customer":{}}', {}),
        ("/unselected", payload, {}), ("/replacement", payload, {"Signature-Input": "synthetic"}),
        ("/replacement", payload, {"Content-Encoding": "gzip"}), ("/replacement", payload, {"Range": "bytes=0-8"}),
    ]:
        result = paired.host.request(port, path, body=data, headers=fields, tls_context=context)
        paired.host.denied(result)
        assert result[0] == 403 and lab.received() == before
    print("Both directions edited on the wire. Six negative requests left the upstream header count unchanged.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    (paired.host.ROOT / "tmp").mkdir(exist_ok=True)
    lab = paired.host.Lab(parser.parse_args().image)
    try:
        lab.start()
        run(lab)
        removal(lab)
    finally:
        lab.close()
