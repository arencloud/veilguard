#!/usr/bin/env python3
"""Compare verified full and resumed TLS 1.3 handshakes on fresh synthetic mTLS connections."""
import argparse
import hashlib
import http.client
import importlib.util
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import time
import traceback

spec = importlib.util.spec_from_file_location("study", Path(__file__).with_name("benchmark-fixture-workers.py"))
study = importlib.util.module_from_spec(spec)
spec.loader.exec_module(study)
bench = study.bench
reuse = bench.reuse
from handshake_client import HandshakeClient

MODES = ("full", "resumed")


def verify_identity(lab, retained, cli):
    policy = reuse.phase2.removal_policy()
    port = reuse.phase2.start_proxy(lab, retained, "phase2", reuse.profile.SIZE, policy, cpu_period_us=study.PERIOD)
    config = json.loads((lab.temp / (lab.proxy_names[port] + ".json")).read_bytes())
    listener = config["static_resources"]["listeners"][0]["filter_chains"][0]["transport_socket"]
    subprocess.run([cli, "tls-check"], input=json.dumps({"transport_socket": listener}).encode(),
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=5)
    original, edited = reuse.phase2.benchmark_messages(reuse.profile.SIZE)
    path = "/bench-edited?8192"
    for mode in MODES:
        client = HandshakeClient(lab.tls_client("client"), mode)

        def post(body):
            return reuse.host.request(port, path, body=body, tls_context=client, after_response=client.finish)

        # Seed on an approved edit, then independently check a block and recovery.
        status, _, body = post(original)
        assert status == 200 and body == edited
        before = lab.received()
        rejected = post(b'{"fixture":"synthetic@example.invalid"}')
        reuse.host.denied(rejected)
        assert rejected[0] == 403 and lab.received() == before
        status, _, body = post(original)
        assert status == 200 and body == edited
        reuse.verify_split_response(lab, port, "phase2", client, after_response=client.finish)
        invalid = HandshakeClient(lab.tls_client("no-spiffe"), mode)
        before = lab.received()
        for _ in range(2):
            conn = http.client.HTTPSConnection("127.0.0.1", port, context=invalid, timeout=4)
            try:
                conn.connect()
                # Early identity denials may close HTTP. Keep the TLS object live
                # until its post-handshake ticket has been collected.
                with conn.sock.makefile("rb"):
                    denied = reuse.host.exchange(conn, path, original, headers={
                        "x-forwarded-client-cert": "spiffe://example.invalid/ns/synthetic/sa/client"})
                    invalid.finish()
            finally:
                conn.close()
            reuse.host.denied(denied)
            assert denied[0] == 403 and lab.received() == before
    # Failed client authentication cannot seed a resumable HTTP session.
    foreign = reuse.host.Lab(lab.image)
    try:
        foreign.certificates()
        wrong_ca = lab.tls_client()
        wrong_ca.load_cert_chain(foreign.tls / "client.pem", foreign.tls / "client.key")
    finally:
        shutil.rmtree(foreign.temp)
    for context in (lab.tls_client(), wrong_ca):
        context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_3
        before = lab.received()
        try:
            response = reuse.host.request(port, path, body=original, tls_context=context)
        except (ssl.SSLError, ConnectionError):
            pass
        else:
            assert response[0] == 0, "Invalid TLS client reached HTTP"
        assert lab.received() == before


def run(retained, cli):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    root = reuse.host.ROOT
    previous = json.loads((root / "tests/host/cpu-headroom.json").read_bytes())
    if hashlib.sha256(retained.read_bytes()).hexdigest() != previous["wasm_sha256"]["retained"]:
        raise ValueError("Unexpected Wasm digest")
    (root / "tmp").mkdir(exist_ok=True)
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        lab = reuse.host.Lab(previous["envoy_image"])
        try:
            lab.start(bench_handling=True)
            lab.certificates()
            if index < 0:
                verify_identity(lab, retained, cli)
                reuse.verify_body_order(lab, retained, cpu_period_us=study.PERIOD)
                print("Verified TLS identity, enforcement and final-byte hold.", file=sys.stderr, flush=True)
                continue
            block = []
            for position, (mode, profile) in enumerate(bench.round_order(index, study.PROFILES, MODES)):
                if position:
                    lab.start_fixture(bench_handling=True)
                print(f"Round {index + 1}, {mode}, {profile}", file=sys.stderr, flush=True)
                stats = bench.measure_profile(lab, retained, study.PERIOD, profile, handshake_mode=mode)
                block.append(dict(handshake_mode=mode, profile=profile, **stats))
            rounds.append(block)
        except Exception:
            (lab.temp / "handshake-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Handshake study failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
    return {
        "format": "veilguard.phase2.handshakes/1", "synthetic_only": True, "envoy_image": previous["envoy_image"],
        "wasm_sha256": previous["wasm_sha256"], "handshake_modes": list(MODES), "release_handshake_mode": "full",
        "workers": 2, "clients": 4, "protocol": "HTTP/1.1", "tls_version": "TLSv1.3", "mtls": True,
        "connection_mode": "fresh", "load": "sustained", "cpu_period_us": study.PERIOD, "cpu_limit_cores": 1,
        "fixture_mode": "per_connection", "memory_limit_mib": 128, "input_bytes": reuse.profile.SIZE,
        "warmup_per_proxy": reuse.profile.WARMUP, "timed_per_proxy": reuse.profile.COUNT,
        "round_idle_seconds": 20, "target_added_p95_ms": 2, "rounds": rounds,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True)
    parser.add_argument("--cli", type=Path, required=True, help="Local VeilGuard CLI for the TLS listener check")
    args = parser.parse_args()
    print(json.dumps(run(args.retained, args.cli.resolve()), indent=2))
