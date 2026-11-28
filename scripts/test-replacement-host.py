#!/usr/bin/env python3
"""Phase 2 fixed replacement on stock Envoy. Only synthetic traffic uses loopback."""
import argparse
import importlib.util
import copy
from pathlib import Path
import time

spec = importlib.util.spec_from_file_location("paired", Path(__file__).with_name("test-paired-host.py"))
paired = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paired)
from fixture import REPLACEMENT_INPUT, REPLACEMENT_OUTPUT, VALIDATORS


def run(lab):
    configs = [paired.policy(role, schema_version="phase2.replacement-probe",
                             mode="replacement_probe", max_body_bytes=128)
               for role in ("front", "back")]
    port = paired.proxy(lab, paired.host.ROOT / "dist/veilguard-replacement-probe.wasm", *configs)
    headers = {name: "synthetic-stale" for name in VALIDATORS}
    for chunked in (False, True):
        path = "/chunked-replacement" if chunked else "/replacement"
        status, received, body = paired.host.request(port, path, body=REPLACEMENT_INPUT,
                                                     headers=headers, chunked=chunked)
        assert status == 200 and body == REPLACEMENT_OUTPUT, "HTTP/1 replacement failed"
        received = {k.lower(): v for k, v in received.items()}
        assert not set(received).intersection(k.lower() for k in VALIDATORS)
        if "content-length" in received:
            assert int(received["content-length"]) == len(REPLACEMENT_OUTPUT)
    print("Fixed and chunked HTTP/1 replacement observed in both directions.", flush=True)

    before = lab.received()
    client = paired.h2_probe.Client("127.0.0.1", port)
    try:
        def start(stream, payload, end=True, path="/replacement"):
            client.start(stream, payload, end=end, path=path, length=len(REPLACEMENT_INPUT),
                         headers=[(k.lower(), v) for k, v in headers.items()])
        start(1, REPLACEMENT_INPUT[:-1], end=False)
        time.sleep(0.1)
        assert lab.received() == before
        client.finish(1, REPLACEMENT_INPUT[-1:])
        client.receive([1])
        result = client.records[1]
        assert result["status"] == 200 and result["body"] == REPLACEMENT_OUTPUT
        assert not result["reset"] and not result["stale_validator"] and lab.received() == before + 1

        start(3, REPLACEMENT_INPUT[:-1] + b"!")
        client.receive([3])
        assert client.denied(3) and lab.received() == before + 1
        start(5, REPLACEMENT_INPUT, path="/replacement-invalid")
        client.receive([5])
        assert client.denied(5) and lab.received() == before + 2
        start(7, REPLACEMENT_INPUT[:-1], end=False)
        client.receive([7])
        assert client.denied(7) and lab.received() == before + 2
        start(9, REPLACEMENT_INPUT)
        client.receive([9])
        assert client.records[9]["body"] == REPLACEMENT_OUTPUT and lab.received() == before + 3
    finally:
        client.close()
    print("HTTP/2 replacement, pending headers, rejected bodies, timeout and recovery passed.")

    lab.certificates()
    secure = [dict(config, require_peer_identity=True, identity_source="validated_mtls_listener")
              for config in configs]
    tls_port = paired.proxy(lab, paired.host.ROOT / "dist/veilguard-replacement-probe.wasm",
                            *secure, tls=True, require_client_certificate=True)
    status, _, body = paired.host.request(tls_port, "/replacement", body=REPLACEMENT_INPUT,
                                         headers=headers, tls_context=lab.tls_client("client"))
    assert status == 200 and body == REPLACEMENT_OUTPUT
    print("Mandatory mutual TLS replacement passed.")

    for role_index in (0, 1):
        for fault in ("withhold_replacement", "expire_after_replacement"):
            injected = copy.deepcopy(configs)
            injected[role_index]["lab_fault"] = fault
            fault_port = paired.proxy(lab, paired.host.ROOT / "dist/veilguard-replacement-probe-fault.wasm",
                                      *injected)
            before = lab.received()
            wire = paired.h2_probe.Client("127.0.0.1", fault_port)
            try:
                wire.start(1, REPLACEMENT_INPUT, path="/replacement", length=len(REPLACEMENT_INPUT))
                wire.receive([1])
                assert wire.denied(1), "Failed edit exposed original headers or bytes"
                record = wire.records[1]
                assert not record["stale_validator"] and b"{" not in record["body"]
                if role_index == 0:
                    reason = b"body-edit" if fault == "withhold_replacement" else b"timeout"
                    assert record["edit_failure_reason"] == reason
                assert lab.received() == before + role_index, "Unexpected recipient header count"
            finally:
                wire.close()
    print("Withheld writes and deadlines after write verification denied in both directions.")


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
