#!/usr/bin/env python3
"""Synthetic paired-filter acceptance experiments; no Istio/Service Mesh patches.

Includes a deliberately incomplete chain to expose the missing-holder limitation.
Passing this suite is local evidence, not approval of a deployment or release.
"""
import argparse
import copy
import http.client
import importlib.util
import json
from pathlib import Path
import socket
import time
import traceback

spec = importlib.util.spec_from_file_location("lifecycle", Path(__file__).with_name("test-host-lifecycle.py"))
lifecycle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lifecycle)
host = lifecycle.host


def policy(role, **overrides):
    result = host.config(schema_version="phase1.v1alpha2", pair={"role": role, "revision": "lab-1"})
    result.update(overrides)
    return result


def filters(front=None, back=None, shared_vm=False):
    result = []
    for role, config in (("front", front), ("back", back)):
        bootstrap = host.envoy_config(config if config is not None else policy(role))
        hcm = bootstrap["static_resources"]["listeners"][0]["filter_chains"][0]["filters"][0]["typed_config"]
        entry = copy.deepcopy(hcm["http_filters"][0])
        entry["name"] = "veilguard." + role
        plugin = entry["typed_config"]["config"]
        del plugin["allow_on_headers_stop_iteration"]
        plugin["name"] = "veilguard." + role
        plugin["root_id"] = role
        plugin["vm_config"]["vm_id"] = "" if shared_vm else "veilguard." + role
        result.append(entry)
    return result


def proxy(lab, wasm, front=None, back=None, **kwargs):
    return lab.proxy({}, wasm, http_filters=filters(front, back), **kwargs)


def boundary(lab, wasm):
    for shared in (False, True):
        port = lab.proxy({}, wasm, http_filters=filters(shared_vm=shared))
        for chunked in (False, True):
            assert host.request(port, body=host.FIXTURE, chunked=chunked)[2] == host.FIXTURE
            before = lab.received()
            for body in (host.FIXTURE[:-1] + b"!", b"Z" * 100, b""):
                result = host.request(port, body=body, chunked=chunked)
                host.denied(result)
                assert result[0] != 503, "Ordinary rejection poisoned the VM"
            assert lab.received() == before
        before = lab.received()
        host.denied(host.request(port, body=host.FIXTURE, headers={"Content-Type": "application/json\xff"}))
        assert lab.received() == before
        assert host.request(port, body=host.FIXTURE)[2] == host.FIXTURE

        for path in ("/chunked-safe", "/blocked", "/chunked-blocked", "/slow", "/oversized", "/empty"):
            result = host.request(port, path, body=host.FIXTURE)
            if path == "/chunked-safe":
                assert result[2] == host.FIXTURE
            else:
                host.denied(result)
                assert result[0] != 503, "Ordinary response rejection poisoned the VM"
                assert host.request(port, body=host.FIXTURE)[2] == host.FIXTURE
        before = lab.received()
        with socket.create_connection(("127.0.0.1", port), timeout=4) as wire:
            wire.sendall(b"POST /safe HTTP/1.1\r\nHost: lab\r\nContent-Type: application/json\r\nContent-Length: 30\r\n\r\n" + host.FIXTURE[:-1])
            time.sleep(0.15)
            assert lab.received() == before, "Pending headers escaped"
            wire.sendall(b"!")
            response = http.client.HTTPResponse(wire)
            response.begin()
            host.denied((response.status, dict(response.getheaders()), response.read()))
            assert lab.received() == before


def direction_and_identity(lab, wasm):
    for direction in ("request", "response"):
        port = proxy(lab, wasm, policy("front", direction=direction), policy("back", direction=direction))
        result = host.request(port, body=host.FIXTURE if direction == "request" else None)
        assert result[2] == host.FIXTURE
        if direction == "response":
            host.denied(host.request(port, "/blocked"))
        else:
            before = lab.received()
            host.denied(host.request(port, body=b"!"))
            assert lab.received() == before
    lab.certificates()
    port = proxy(lab, wasm, policy("front", require_peer_identity=True),
                 policy("back", require_peer_identity=True), tls=True)
    assert host.request(port, body=host.FIXTURE, tls_context=lab.tls_client("client"))[2] == host.FIXTURE
    before = lab.received()
    for client in (None, "no-spiffe"):
        host.denied(host.request(port, body=host.FIXTURE, tls_context=lab.tls_client(client),
                                 headers={"x-forwarded-client-cert": "synthetic"}))
    assert lab.received() == before

def mismatches(lab, wasm, normal):
    # Every enforcement dimension is bound, including independent policy revision.
    for override in (
        {"pair": {"role": "back", "revision": "lab-2"}},
        {"max_body_bytes": 63}, {"max_active_streams": 7},
        {"buffer_timeout_ms": 600}, {"direction": "request"},
        {"direction": "response"},
        {"pair": {"role": "front", "revision": "lab-1"}},
        {"identity_source": "istio_peer_principal"},
        {"require_peer_identity": True}, {"unrecognized": True},
    ):
        before = lab.received()
        port = proxy(lab, wasm, back=policy("back", **override))
        host.denied(host.request(port, body=host.FIXTURE))
        assert lab.received() == before, "Mismatched pair forwarded headers"
    for chain in (list(reversed(filters())), filters()[1:]):
        before = lab.received()
        port = lab.proxy({}, wasm, http_filters=chain)
        host.denied(host.request(port, body=host.FIXTURE))
        assert lab.received() == before
    # No caller header can set the host filter-state approval.
    port = proxy(lab, wasm)
    before = lab.received()
    host.denied(host.request(port, body=host.FIXTURE[:-1] + b"!", headers={
        "veilguard.pair.request.inspector": "approved", "veilguard.pair.local_denial": "1"}))
    assert lab.received() == before
    # A normal, feature-disabled binary rejects the new schema before forwarding.
    port = proxy(lab, normal)
    result = host.request(port, body=host.FIXTURE)
    host.denied(result)
    assert result[1].get("x-veilguard-reason") == "request-rejected"
    assert lab.received() == before


def multiplex(lab, wasm):
    config = dict(buffer_timeout_ms=2000, max_active_streams=3)
    port = proxy(lab, wasm, policy("front", **config), policy("back", **config), workers=2)
    before = lab.received()
    client = lifecycle.H2Client(port)
    try:
        client.start(1, body=host.FIXTURE[:-1], end=False)
        client.start(3, body=host.FIXTURE[:-1] + b"!")
        client.start(5)
        client.receive_until([3, 5])
        host.denied(client.results[3])
        assert client.results[5][2] == host.FIXTURE, "Request multiplex positive failed"
        assert 1 not in client.results and lab.received() == before + 1
        client.connection.send_data(1, b"!", end_stream=True)
        client.flush()
        client.receive_until([1])
        host.denied(client.results[1])
        for stream in (7, 9, 11):
            client.start(stream, body=host.FIXTURE[:1], end=False)
        client.start(13)
        client.receive_until([13])
        host.denied(client.results[13])
        client.connection.reset_stream(7, error_code=8)
        client.flush()
        client.start(15)
        client.receive_until([15])
        assert client.results[15][2] == host.FIXTURE
        for stream in (9, 11):
            client.connection.reset_stream(stream, error_code=8)
        client.start(17, body=host.FIXTURE, end=False)
        client.connection.send_headers(17, [("x-lab-trailer", "synthetic")], end_stream=True)
        client.flush()
        client.receive_until([17])
        host.denied(client.results[17])
        assert lab.received() == before + 2
    finally:
        client.close()
    # Separate response concurrency from the preceding capacity-saturation test.
    port = proxy(lab, wasm)
    client = lifecycle.H2Client(port)
    try:
        for stream, path in ((1, "/slow"), (3, "/blocked"), (5, "/safe")):
            client.start(stream, path)
        client.receive_until([1, 3, 5])
        host.denied(client.results[1])
        host.denied(client.results[3])
        assert client.results[5][2] == host.FIXTURE, str([
            (stream, result[0], result[1].get("x-veilguard-reason"), result[2] == host.FIXTURE)
            for stream, result in client.results.items()
        ])
    finally:
        client.close()


def reloads(lab, wasm):
    for index, role in ((0, "front"), (1, "back")):
        config = dict(buffer_timeout_ms=10000)
        port = proxy(lab, wasm, policy("front", **config), policy("back", **config),
                     dynamic=True, dynamic_index=index)
        lab.wait_extension_version(port, "1")
        before = lab.received()
        with socket.create_connection(("127.0.0.1", port), timeout=4) as wire:
            wire.sendall(b"POST /safe HTTP/1.1\r\nHost: lab\r\nContent-Type: application/json\r\nContent-Length: 30\r\n\r\n{")
            time.sleep(0.1)
            assert lab.received() == before
            lab.update_extension(port, policy(role, **config, pair={"role": role, "revision": "lab-2"}), "2")
            lab.wait_extension_version(port, "2")
            host.denied(host.request(port, body=host.FIXTURE))
            assert lab.received() == before
            wire.sendall(host.FIXTURE[1:])
            response = http.client.HTTPResponse(wire)
            response.begin()
            assert response.status == 200 and response.read() == host.FIXTURE
        lab.update_extension(port, policy(role, **config), "3")
        lab.wait_extension_version(port, "3")
        assert host.request(port, body=host.FIXTURE)[2] == host.FIXTURE


def missing_resources(lab, wasm):
    for index, role in ((0, "front"), (1, "back")):
        port = proxy(lab, wasm, dynamic=True, dynamic_index=index, initial_extension=False)
        before = lab.received()
        host.denied(host.request(port, body=host.FIXTURE))
        assert lab.received() == before
        lab.update_extension(port, policy(role), "2")
        lab.wait_extension_version(port, "2")
        assert host.request(port, body=host.FIXTURE)[2] == host.FIXTURE
        before = lab.received()
        lab.update_extension(port, policy(role, mode="deny"), "3", module_path="/lab/missing.wasm")
        deadline = time.monotonic() + 5
        while lab.extension_stat(port, "update_rejected") == 0:
            assert time.monotonic() < deadline, "Expected rejected module update"
            time.sleep(0.05)
        # Host rejection retains the earlier pair; it has NOT activated deny mode.
        assert host.request(port, body=host.FIXTURE)[2] == host.FIXTURE
        host.denied(host.request(port, body=host.FIXTURE[:-1] + b"!"))
        assert lab.received() == before + 1


def faults(lab, wasm):
    for role in ("front", "back"):
        for fault in ("trap_on_request", "exhaust_memory_on_request"):
            configs = {role: policy(role, lab_fault=fault)}
            port = proxy(lab, wasm, **configs)
            before = lab.received()
            for _ in range(2):
                host.denied(host.request(port, body=host.FIXTURE))
            assert lab.received() == before


def incomplete_chain(lab, wasm):
    # Deliberately reproduce the known unsafe installation, with synthetic data.
    # Body-time companion checks cannot undo headers already sent at header time.
    port = lab.proxy({}, wasm, http_filters=filters()[:1])
    before = lab.received()
    with socket.create_connection(("127.0.0.1", port), timeout=4) as wire:
        wire.sendall(b"POST /safe HTTP/1.1\r\nHost: lab\r\nContent-Type: application/json\r\nContent-Length: 30\r\n\r\n")
        deadline = time.monotonic() + 0.4
        while lab.received() == before and time.monotonic() < deadline:
            time.sleep(0.01)
        assert lab.received() == before + 1, "Missing-holder experiment changed; investigate"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--wasm", type=Path, default=host.ROOT / "dist/veilguard-paired.wasm")
    parser.add_argument("--fault-wasm", type=Path, default=host.ROOT / "dist/veilguard-paired-fault.wasm")
    parser.add_argument("--normal-wasm", type=Path, default=host.ROOT / "dist/veilguard.wasm")
    args = parser.parse_args()
    (host.ROOT / "tmp").mkdir(exist_ok=True)
    lab = host.Lab(args.image)
    passed = []
    stopped = set()
    try:
        lab.start()
        for name, run in (
            ("paired body boundaries, separate and shared VMs", lambda: boundary(lab, args.wasm)),
            ("direction profiles and validated mutual-TLS identity", lambda: direction_and_identity(lab, args.wasm)),
            ("configuration skew, ordering, forged headers and build isolation", lambda: mismatches(lab, args.wasm, args.normal_wasm)),
            ("HTTP/2 isolation, capacity, cancellation, trailers and timeout", lambda: multiplex(lab, args.wasm)),
            ("independent ECDS reloads preserve stream snapshots and deny skew", lambda: reloads(lab, args.wasm)),
            ("missing ECDS resources block; rejected artifact updates retain prior policy", lambda: missing_resources(lab, args.wasm)),
            ("trap and memory failure in either instance", lambda: faults(lab, args.fault_wasm)),
            ("missing-holder header escape reproduced: deployment gate OPEN", lambda: incomplete_chain(lab, args.wasm)),
        ):
            run()
            passed.append(name)
            print("Verified: " + name, flush=True)
            # Earlier groups do not participate in later cases. Avoid running
            # dozens of idle proxy VMs during timing-sensitive HTTP/2 checks.
            finished = set(lab.proxy_names.values()) - stopped
            if finished:
                lab.docker("stop", "--time", "1", *sorted(finished))
                stopped.update(finished)
        (lab.temp / "paired-summary.json").write_text(json.dumps({"passed": passed}, indent=2))
    except Exception:
        (lab.temp / "failure.log").write_text(traceback.format_exc())
        raise SystemExit("Paired host check failed; inspect private tmp/host-* diagnostics.") from None
    finally:
        lab.close()


if __name__ == "__main__":
    main()
