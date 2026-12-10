#!/usr/bin/env python3
"""Verify policy agreement and recipient-visible JSON edits under mutual TLS."""
import argparse
from collections import Counter
from contextlib import closing
import copy
import http.client
import importlib.util
import json
import re
import shutil
import socket
import subprocess
import time
import urllib.request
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
        port = paired.proxy(lab, lab.module,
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

def removal_port(lab, policy, direction, *, back_policy=None, fault=None, workers=1, **overrides):
    configs = [paired.policy(role, schema_version="phase2.removal-alpha1", mode="json_removal",
                             direction=direction, max_body_bytes=policy["limits"]["max_body_bytes"],
                             require_peer_identity=True, identity_source="validated_mtls_listener",
                             policy=document, **overrides) for role, document in (("front", policy),
                                                                     ("back", policy if back_policy is None else back_policy))]
    module = lab.module
    if fault:
        module = lab.fault_module
        role_index, name = fault
        configs[role_index]["lab_fault"] = name
    return paired.proxy(lab, module, *configs, workers=workers,
                        tls=True, require_client_certificate=True, wasm_info=True)


def assert_response_withheld(lab, context, port, path):
    # Preserve bytes received before a reset. A high-level HTTP client's exception
    # alone cannot prove that the original response headers or body stayed held.
    before = lab.received()
    observed = bytearray()
    with socket.create_connection(("127.0.0.1", port), timeout=4) as tcp:
        with context.wrap_socket(tcp, server_hostname="127.0.0.1") as wire:
            wire.sendall(b"GET " + path + b" HTTP/1.1\r\nHost: lab\r\nConnection: close\r\n\r\n")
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
                   (b"x-lab-protected", b"synthetic-private", b"customer", b"email", b"synthetic-canary", b"private key"))


def removal(lab):
    policy = json.loads((paired.host.ROOT / "examples/phase2/policy.json").read_text())
    port = removal_port(lab, policy, "response")
    context = lab.tls_client("client")
    status, headers, body = paired.host.request(port, "/demo", tls_context=context)
    assert status == 200 and body == b'{"customer":{"name":"Example"},"count":9007199254740993}'
    assert headers.get("cache-control") == "no-store"

    assert_response_withheld(lab, context, port, b"/demo?duplicate")
    assert_events(lab, port, [expected_event("response", reason)
                              for reason in ("fields_removed", "inspection_rejected")])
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
        assert received.get("cache-control") == "no-store"
    # Send distinct wire fields. A dict of request headers loses repeated names.
    with closing(http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=4)) as conn:
        conn.putrequest("POST", "/replacement?repeated")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("X-Lab-Retain", "synthetic-keep")
        conn.putheader("Content-Length", str(len(payload)))
        for name in VALIDATORS:
            conn.putheader(name, "synthetic-first")
            conn.putheader(name.swapcase(), "synthetic-second")
        conn.endheaders(payload)
        received = conn.getresponse()
        assert received.status == 200 and received.read() == REPLACEMENT_OUTPUT
        assert all(name not in received.headers for name in VALIDATORS)
        assert received.headers["X-Lab-Protected"] == "synthetic-header-sentinel"
        assert received.headers.get_all("Cache-Control") == ["no-store"]
        assert all(length == str(len(REPLACEMENT_OUTPUT))
                   for length in received.headers.get_all("Content-Length", []))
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
    success = [expected_event(direction, "fields_removed") for direction in ("request", "response")]
    assert_events(lab, port, success * 3 + [expected_event("request", "inspection_rejected")] * 6)
    print("Both directions removed repeated validators and preserved framing. Six denied requests delivered zero headers.")

def route_admission(lab):
    policy = json.loads((paired.host.ROOT / "examples/phase2/policy.json").read_bytes())
    original_rule = policy["routes"][0]
    ctx = lab.tls_client("client")
    payload = b'{"customer":{"email":1}}'
    edited = b'{"customer":{"name":"Example"},"count":9007199254740993}'
    for direction in ("request", "response", "both"):
        sides = ("request", "response") if direction == "both" else (direction,)
        policy["routes"] = [dict(original_rule, id=side, direction=side) for side in sides]
        port = removal_port(lab, policy, direction)
        events = []
        for method, path, media, reason in [
            ("GET", "/demo?scope", "application/json", None),
            ("POST", "/demo?scope", "application/json", None),
            ("PUT", "/demo", "application/json", "scope"),
            ("POST", "/Demo", "application/json", "scope"),
            ("POST", "/demo/child", "application/json", "scope"),
            ("POST", "/outside?/demo", "application/json", "scope"),
            ("POST", "/demo", "text/plain", None if direction == "response" else "headers"),
            ("PUT", "/demo", "text/plain", "scope"),
            ("POST", "/outside", "text/plain", "scope"),
        ]:
            before = lab.received()
            with closing(http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=4)) as conn:
                conn.request(method, path, body=payload, headers={"Content-Type": media, "Connection": "close"})
                reply = conn.getresponse()
                body = reply.read()
                if reason is None:
                    assert reply.status == 200 and lab.received() == before + 1
                    if direction != "request":
                        assert body == edited
                    events.extend(expected_event(side, "fields_removed") for side in sides)
                else:
                    paired.host.denied((reply.status, dict(reply.getheaders()), body))
                    assert reply.status == 403 and reply.getheader("x-veilguard-reason") == reason
                    assert lab.received() == before
                    events.append(expected_event("request", "inspection_rejected"))
        assert_events(lab, port, events)
    # The front protects only responses, so the back must see the request.
    # Both roles admit /demo; the back must reject the binding before media.
    configs = []
    for role, side in (("front", "response"), ("back", "request")):
        document = dict(policy, routes=[dict(original_rule, id=side, direction=side)])
        configs.append(paired.policy(role, schema_version="phase2.removal-alpha1", mode="json_removal",
                                     direction=side, max_body_bytes=document["limits"]["max_body_bytes"],
                                     require_peer_identity=True, identity_source="validated_mtls_listener",
                                     policy=document))
    port = paired.proxy(lab, lab.module, *configs, tls=True, require_client_certificate=True, wasm_info=True)
    before = lab.received()
    result = paired.host.request(port, "/demo", body=payload, headers={"Content-Type": "text/plain"}, tls_context=ctx)
    paired.host.denied(result)
    assert result[0] == 403 and result[1].get("x-veilguard-reason") == "pair-mismatch"
    assert lab.received() == before
    assert_events(lab, port, [expected_event("request", "enforcement_failed")])
    print("All 27 route/media cases and the overlapping pair-mismatch denial passed.")


def expected_event(direction, reason):
    action = "redact" if reason == "fields_removed" else "block"
    return dict(schema_version="v1alpha1", action=action, direction=direction, reason=reason)


def event_bytes(event):
    return json.dumps(event, separators=(",", ":")).encode()


def assert_events(lab, port, expected, *, unordered=False):
    logs = subprocess.run(["docker", "logs", lab.proxy_names[port]], check=True,
                          capture_output=True, timeout=15)
    validate_events(logs.stdout + logs.stderr, expected, timing_events=getattr(lab, "timing_events", False), unordered=unordered)


def validate_events(raw, expected, *, timing_events, unordered=False):
    for canary in (b"synthetic-canary", b"spiffe://example.invalid", b"synthetic-header-sentinel",
                   b"demo@example.invalid", b"synthetic-demo-1"):
        assert canary not in raw.lower(), "Private synthetic value entered proxy diagnostics"
    # Check every guest emission in full, including duplicate, missing and extra records.
    records = []
    timing = Counter()
    for line in raw.splitlines():
        if b"wasm log " not in line:
            continue
        _, separator, message = line.split(b"wasm log ", 1)[1].partition(b": ")
        assert separator, "Unexpected guest diagnostic"
        if timing_events and message.startswith(b"vg_bench "):
            match = re.fullmatch(rb"vg_bench (request|response) [0-9]{1,8} [0-9]{1,8} (tick|queue)", message)
            assert match, "Unexpected timing diagnostic"
            timing[match[1].decode()] += 1
        else:
            assert message.startswith(b"{"), "Unexpected guest diagnostic"
            records.append(message)
    if timing_events:
        assert timing == Counter(e["direction"] for e in expected if e["action"] == "redact"), "Timing count mismatch"
    encoded = [event_bytes(e) for e in expected]
    matches = Counter(records) == Counter(encoded) if unordered else records == encoded
    assert matches, f"Unexpected decision sequence ({len(records)} observed, {len(expected)} expected)"



def detection(lab):
    root = paired.host.ROOT
    policy = json.loads((root / "examples/phase2/block-policy.json").read_text())
    context = lab.tls_client("client")
    response_port = removal_port(lab, policy, "response")
    assert_response_withheld(lab, context, response_port, b"/demo?marker")
    status, _, body = paired.host.request(response_port, "/demo", tls_context=context)
    assert status == 200 and body == b'{"customer":{"name":"Example"},"count":9007199254740993}'

    rule = policy["routes"][0]
    rule.update(direction="request", path="/replacement")
    port = removal_port(lab, policy, "request")
    corpus = json.loads((root / "tests/host/detector-cases.json").read_text())
    subprocess.run(["cargo", "build", "--quiet", "--locked", "-p", "veilguard-cli"], cwd=root, check=True)
    from fixture import REPLACEMENT_INPUT, marker_case
    expected_requests = []
    for case in corpus:
        payload = marker_case(case["body"], case["marker_label"]) if "marker_label" in case else case["body"]
        simulation = dict(policy=policy, target=rule["path"], direction="request",
                          content_type="application/json", body=payload)
        decision = subprocess.run([root / "target/debug/veilguard", "simulate"], capture_output=True,
                                  input=json.dumps(simulation).encode(), timeout=5)
        expected = (3, b"Block.\n") if case["block"] else (0, b"Redact.\n")
        assert (decision.returncode, decision.stdout) == expected and not decision.stderr
        event = subprocess.run([root / "target/debug/veilguard", "simulate", "--event"],
                               capture_output=True, input=json.dumps(simulation).encode(), timeout=5)
        expected_record = expected_event("request", "detector_match" if case["block"] else "fields_removed")
        assert event.returncode == expected[0] and not event.stderr
        assert event.stdout == event_bytes(expected_record) + b"\n"
        expected_requests.append(expected_record)
        before = lab.received()
        result = paired.host.request(port, rule["path"], body=payload.encode(), tls_context=context)
        if case["block"]:
            paired.host.denied(result)
            assert result[0] == 403 and lab.received() == before
        else:
            assert result[0] == 200 and result[2] == REPLACEMENT_INPUT and lab.received() == before + 1

    # Transmit a decoded match across physical HTTP/1 chunks and check the receiver
    # while the first chunk is outstanding as well as after the final decision.
    before = lab.received()
    def chunks():
        yield b'{"customer":{"name":"Example","email":"synthetic-canary@'
        time.sleep(0.08)
        assert lab.received() == before
        yield b'example.invalid"},"count":2}'
    connection = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=4)
    try:
        connection.request("POST", rule["path"], body=chunks(), headers={"Content-Type": "application/json"},
                           encode_chunked=True)
        response = connection.getresponse()
        assert response.status == 403 and response.getheader("x-veilguard-reason") == "json-rejected"
        paired.host.denied((response.status, dict(response.getheaders()), response.read()))
        assert lab.received() == before
    finally:
        connection.close()

    skew = copy.deepcopy(policy)
    skew["routes"][0]["block_on"].remove("ascii_email")
    skew_port = removal_port(lab, policy, "request", back_policy=skew)
    before = lab.received()
    result = paired.host.request(skew_port, rule["path"], body=b'{"customer":{"name":"Example","email":true},"count":2}',
                                 tls_context=context)
    paired.host.denied(result)
    assert result[1].get("x-veilguard-reason") == "pair-mismatch" and lab.received() == before

    expected_requests.append(expected_event("request", "detector_match"))
    assert_events(lab, port, expected_requests)
    assert_events(lab, response_port, [expected_event("response", reason)
                                       for reason in ("detector_match", "fields_removed")])
    assert_events(lab, skew_port, [expected_event("request", "enforcement_failed")])
    print(f"{len(corpus)} native and Wasm detector decisions agreed. Chunk-split and response denials held.")


def multiplex(lab):
    policy = json.loads((paired.host.ROOT / "examples/phase2/block-policy.json").read_bytes())
    base = policy["routes"].pop()
    for path in ("/replacement", "/chunked-replacement"):
        for direction in ("request", "response"):
            detectors = (["private_key_marker"] if direction == "response" and path == "/replacement"
                         else base["block_on"])
            policy["routes"].append(dict(base, path=path, id=path[1:] + "-" + direction,
                                         direction=direction, block_on=detectors))
    port = removal_port(lab, policy, "both", workers=2)
    ctx = lab.tls_client("client")
    def connect(host, port):
        return ctx.wrap_socket(socket.create_connection((host, port), timeout=4), server_hostname=host)
    before = lab.received()
    result = paired.h2_probe.policy_removal("127.0.0.1", port, connect)
    assert all(result["checks"].values())
    assert lab.received() - before == result["expected_recipient_headers"]
    print("Authenticated concurrent HTTP/2 edit, split detection, cancellation and recovery passed.")


def premature_hints(lab):
    from fixture import REPLACEMENT_INPUT
    policy = json.loads((paired.host.ROOT / "examples/phase2/policy.json").read_bytes())
    policy["routes"][0].update(direction="request", path="/replacement")
    port = removal_port(lab, policy, "request", fault=(1, "early_wakeup_only"), buffer_timeout_ms=3000)
    context = lab.tls_client("client")
    before = lab.received()
    with socket.create_connection(("127.0.0.1", port), timeout=4) as tcp:
        with context.wrap_socket(tcp, server_hostname="127.0.0.1") as wire:
            headers = (f"POST /replacement HTTP/1.1\r\nHost: lab\r\nContent-Type: application/json\r\n"
                       f"Content-Length: {len(REPLACEMENT_INPUT)}\r\nConnection: close\r\n\r\n")
            wire.sendall(headers.encode() + REPLACEMENT_INPUT[:1])
            deadline = time.monotonic() + 2
            while True:
                url = f"http://127.0.0.1:{lab.admin_ports[port]}/stats?format=json&filter=early_hint"
                with urllib.request.urlopen(url, timeout=1) as response:
                    counts = json.load(response)["stats"]
                if sum(stat["value"] for stat in counts if stat["name"].endswith("veilguard.lab.early_hint")) == 2:
                    break
                assert time.monotonic() < deadline, "Expected both premature callbacks at the holder"
                time.sleep(0.01)
            assert lab.received() == before
            wire.sendall(REPLACEMENT_INPUT[1:])
            reply = http.client.HTTPResponse(wire)
            reply.begin()
            assert reply.status == 200 and reply.read() == REPLACEMENT_INPUT
    assert lab.received() == before + 1
    print("Two observed premature hints held all request headers. A missing final hint recovered on the tick.")


def event_failures(lab):
    policy = json.loads((paired.host.ROOT / "examples/phase2/policy.json").read_text())
    context = lab.tls_client("client")
    for direction, role in (("response", 1), ("request", 0)):
        policy["routes"][0].update(direction=direction, path="/demo" if role else "/replacement")
        for fault, reason in (("withhold_replacement", "enforcement_failed"),
                              ("expire_after_replacement", "timeout")):
            port = removal_port(lab, policy, direction, fault=(role, fault))
            if role:
                assert_response_withheld(lab, context, port, b"/demo")
            else:
                before = lab.received()
                from fixture import REPLACEMENT_INPUT
                result = paired.host.request(port, "/replacement", body=REPLACEMENT_INPUT, tls_context=context)
                paired.host.denied(result)
                assert result[0] == 403 and lab.received() == before
            assert_events(lab, port, [expected_event(direction, reason)])
    policy["routes"][0].update(direction="request", path="/replacement")
    port = removal_port(lab, policy, "request")
    before = lab.received()
    with socket.create_connection(("127.0.0.1", port), timeout=4) as tcp:
        with context.wrap_socket(tcp, server_hostname="127.0.0.1") as wire:
            wire.sendall(b"POST /replacement HTTP/1.1\r\nHost: lab\r\nContent-Type: application/json\r\n"
                         b"Content-Length: 42\r\nConnection: close\r\n\r\n{")
            response = http.client.HTTPResponse(wire)
            response.begin()
            assert response.status == 403 and response.getheader("x-veilguard-reason") == "timeout"
            paired.host.denied((response.status, dict(response.getheaders()), response.read()))
    assert lab.received() == before
    assert_events(lab, port, [expected_event("request", "timeout")])
    print("Both directions emitted a single block after failed write verification or an expired deadline.")


def approval_rollback(lab, previous):
    """Update each role independently and verify in-flight policy snapshots."""
    from fixture import benchmark_messages

    if lab.module.read_bytes() == previous.read_bytes():
        raise ValueError("Binary rollback requires two distinct modules")
    policy = json.loads((paired.host.ROOT / "examples/phase2/block-policy.json").read_bytes())
    rule = dict(policy["routes"][0], path="/bench-edited", remove_json_pointers=["/fixture"])
    policy["routes"] = [dict(rule, id=side, direction=side) for side in ("request", "response")]
    configs = [paired.policy(
        role, schema_version="phase2.removal-alpha1", mode="json_removal", direction="both",
        max_body_bytes=4096, buffer_timeout_ms=4000, require_peer_identity=True,
        identity_source="validated_mtls_listener", policy=policy,
    ) for role in ("front", "back")]
    payload, edited = benchmark_messages(30)
    path = "/bench-edited?30"
    ctx = lab.tls_client("client")
    for index, config in enumerate(configs):
        port = paired.proxy(lab, previous, *configs, dynamic=True, dynamic_index=index,
                            tls=True, require_client_certificate=True)
        lab.wait_extension_version(port, "1")

        def exchange():
            return paired.host.request(port, path, body=payload, tls_context=ctx)

        status, _, body = exchange()
        assert status == 200 and body == edited
        # The existing private ECDS directory is mounted read-only in this proxy.
        shutil.copyfile(lab.module, lab.dynamic[port]["directory"] / "trial.wasm")
        lab.update_extension(port, config, "2", module_path="/ecds/trial.wasm")
        lab.wait_extension_version(port, "2")
        status, _, body = exchange()
        assert status == 200 and body == edited

        # Hold a partial stream from the mixed-binary generation. A fresh request
        # under the same revision but different policy contents must be denied.
        before = lab.received()
        with closing(http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=5)) as conn:
            conn.putrequest("POST", path)
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(len(payload)))
            conn.endheaders(payload[:1])
            admin = lab.admin_ports[port]
            stat_name = "http.lab.downstream_rq_active"
            stats_url = f"http://127.0.0.1:{admin}/stats?filter=^http.lab.downstream_rq_active$&format=json"
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                with urllib.request.urlopen(stats_url, timeout=1) as resp:
                    stats = json.load(resp)["stats"]
                if any(v["name"] == stat_name and v["value"] == 1 for v in stats):
                    break
                time.sleep(0.02)
            else:
                raise AssertionError("Partial request did not reach the listener")

            skewed = copy.deepcopy(config)
            # Re-evaluating the held body against either new rule would reject it
            # because the required member is absent. Keep the revision unchanged.
            for route in skewed["policy"]["routes"]:
                route["remove_json_pointers"] = ["/absent_after_reload"]
            lab.update_extension(port, skewed, "3", module_path="/ecds/trial.wasm")
            lab.wait_extension_version(port, "3")
            rejected = exchange()
            paired.host.denied(rejected)
            assert rejected[0] == 403 and rejected[1].get("x-veilguard-reason") == "pair-mismatch"
            assert lab.received() == before
            conn.send(payload[1:])
            response = conn.getresponse()
            assert response.status == 200 and response.read() == edited
        assert lab.received() == before + 1
        lab.update_extension(port, config, "4", module_path="/lab/module.wasm")
        lab.wait_extension_version(port, "4")
        status, _, body = exchange()
        assert status == 200 and body == edited
    print("Both roles passed mixed-binary redaction, same-revision skew denial, in-flight completion and binary rollback.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--variant", choices=("paired", "fast-poll", "wakeup", "queue-timing", "success-event", "borrowed-strings", "rule-reuse", "scope-snapshot", "single-pass"), default="paired")
    parser.add_argument("--module-dir", type=Path, default=paired.host.ROOT / "dist",
                        help="Directory holding the selected module and its fault-injection companion")
    parser.add_argument("--rollback-module", type=Path, help="Verify trial and previous modules across ECDS rollback")
    args = parser.parse_args()
    (paired.host.ROOT / "tmp").mkdir(exist_ok=True)
    lab = paired.host.Lab(args.image)
    lab.timing_events = args.variant == "queue-timing"
    module = args.module_dir.resolve() / ("veilguard-" + args.variant)
    lab.module = module.with_suffix(".wasm")
    lab.fault_module = module.with_name(module.name + "-fault.wasm")
    try:
        lab.start()
        run(lab)
        removal(lab)
        route_admission(lab)
        detection(lab)
        event_failures(lab)
        multiplex(lab)
        if args.variant in ("wakeup", "queue-timing", "success-event", "borrowed-strings", "rule-reuse", "scope-snapshot", "single-pass"):
            premature_hints(lab)
        if args.rollback_module:
            approval_rollback(lab, args.rollback_module)
    finally:
        lab.close()
