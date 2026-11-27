#!/usr/bin/env python3
"""Measure stock-host callback feasibility with synthetic data and fixed counters.

A passing test reproduces the blocker, NOT a passing Phase 1 protection gate.
The callback microscope is a separate lab artifact, never a deployment candidate.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import socket
import time
import traceback
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("host", ROOT / "scripts/test-host.py")
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


def typed_config(mode, option):
    bootstrap = host.envoy_config(host.config())
    hcm = bootstrap["static_resources"]["listeners"][0]["filter_chains"][0]["filters"][0]["typed_config"]
    result = hcm["http_filters"][0]["typed_config"]
    plugin = result["config"]
    plugin["configuration"]["value"] = mode
    if option is None:
        del plugin["allow_on_headers_stop_iteration"]
    else:
        plugin["allow_on_headers_stop_iteration"] = option
    return result


def counters(lab, port):
    url = f"http://127.0.0.1:{lab.admin_ports[port]}/stats?format=json&filter=vg_probe_"
    with urllib.request.urlopen(url, timeout=2) as response:
        stats = json.load(response)["stats"]
    # Exact suffixes only; no arbitrary admin data in reports.
    result = {}
    for key in ("headers", "body", "end"):
        matches = [s["value"] for s in stats if s["name"].endswith("vg_probe_" + key)]
        assert len(matches) == 1, "Missing or ambiguous probe counter"
        result[key] = matches[0]
    return result


def measure(lab, wasm, direction, action, option, chunked):
    port = lab.proxy({}, wasm, http_wasm=typed_config(direction + "-" + action, option))
    before = lab.received()
    with socket.create_connection(("127.0.0.1", port), timeout=3) as wire:
        if direction == "request":
            framing = b"Transfer-Encoding: chunked" if chunked else b"Content-Length: 30"
            wire.sendall(b"POST /safe HTTP/1.1\r\nHost: lab\r\nContent-Type: application/json\r\n"
                         + framing + b"\r\n\r\n")
            # The last byte is deliberately delayed, making premature forwarding
            # observable before the complete body exists at the proxy.
            part = host.FIXTURE[:-1]
            wire.sendall(b"1d\r\n" + part + b"\r\n" if chunked else part)
        else:
            endpoint = b"/chunked-safe" if chunked else b"/safe"
            wire.sendall(b"GET " + endpoint + b" HTTP/1.1\r\nHost: lab\r\n\r\n")
        deadline = time.monotonic() + 2
        while counters(lab, port)["headers"] == 0:
            assert time.monotonic() < deadline, "Probe never received headers"
            time.sleep(0.02)
        time.sleep(0.15)
        if direction == "request":
            # Full body not yet sent. No inspection algorithm can have decided it.
            if action == "continue":
                deadline = time.monotonic() + 2
                while lab.received() == before and time.monotonic() < deadline:
                    time.sleep(0.02)
            headers_escaped = lab.received() > before
            wire.sendall(b"1\r\n!\r\n0\r\n\r\n" if chunked else b"!")
        else:
            wire.settimeout(0.25)
            try:
                received = wire.recv(4096)
            except socket.timeout:
                received = b""
            headers_escaped = b"synthetic-header-sentinel" in received.lower()
            if action == "continue":
                assert received.startswith(b"HTTP/1.1 200"), "Expected original response headers"
            else:
                assert received == b"", "Paused response emitted bytes"
        expected_callbacks = option is True or action == "continue"
        deadline = time.monotonic() + 2
        while expected_callbacks and counters(lab, port)["end"] == 0:
            assert time.monotonic() < deadline, "Expected body EOS callback missing"
            time.sleep(0.02)
        if not expected_callbacks:
            time.sleep(0.25)
        observed = counters(lab, port)
        assert observed["headers"] == 1
        assert (observed["body"] > 0) == expected_callbacks
        assert observed["end"] == int(expected_callbacks)
        assert headers_escaped == (action == "continue"), "Unexpected header forwarding"
        if direction == "request" and action == "pause":
            assert lab.received() == before, "Request headers escaped after final byte"
    return dict(direction=direction, action=action, host_option=option,
                chunked=chunked, body_callback=expected_callbacks,
                headers_escaped=headers_escaped)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--probe", type=Path, default=ROOT / "target/callback-probe/wasm32-unknown-unknown/release/veilguard_callback_probe.wasm")
    parser.add_argument("--wasm", type=Path, default=ROOT / "dist/veilguard.wasm")
    args = parser.parse_args()
    (ROOT / "tmp").mkdir(exist_ok=True)
    lab = host.Lab(args.image)
    try:
        lab.start()
        results = []
        for direction in ("request", "response"):
            for option, action in ((None, "pause"), (False, "pause"),
                                   (None, "continue"), (True, "pause")):
                for chunked in (False, True):
                    results.append(measure(lab, args.probe, direction, action, option, chunked))
        # The real adapter must retain its bounded fail-closed behavior with the
        # field absent, independently of the deliberately permissive lab probe.
        for direction in ("request", "response"):
            config = typed_config("unused", None)
            config["config"]["configuration"]["value"] = json.dumps(host.config(direction))
            port = lab.proxy({}, args.wasm, http_wasm=config)
            before = lab.received()
            for chunked in (False, True):
                result = (host.request(port, body=host.FIXTURE, chunked=chunked)
                          if direction == "request" else
                          host.request(port, "/chunked-safe" if chunked else "/safe"))
                host.denied(result)
                assert result[1].get("x-veilguard-reason") == "timeout"
            if direction == "request":
                assert lab.received() == before
        (lab.temp / "stock-summary.json").write_text(json.dumps(results, indent=2))
        print("Stock-host feasibility checks passed (16 callback cases, 4 adapter denials).")
        print("Default Pause: no body callbacks. Early Continue: original headers escape.")
        print("Phase 1 whole-message protection gate remains OPEN.")
    except Exception:
        (lab.temp / "failure.log").write_text(traceback.format_exc())
        raise SystemExit("Stock-host check failed; inspect private tmp/host-* diagnostics.") from None
    finally:
        lab.close()


if __name__ == "__main__":
    main()
