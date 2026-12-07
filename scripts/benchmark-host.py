#!/usr/bin/env python3
"""Reproducible synthetic comparison; aggregate timings only, no host identity.

Includes full TLS handshake cost. Results characterize this fixture and container
budget, not DLP scanning throughput or production capacity.
"""

import argparse
import concurrent.futures
from contextlib import contextmanager
import http.client
import hashlib
import importlib.util
import json
from pathlib import Path
import statistics
import time
import traceback

spec = importlib.util.spec_from_file_location(
    "paired", Path(__file__).with_name("test-paired-host.py")
)
paired = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paired)
host = paired.host


def request_batch(port, context, path, payload, expected, count, *, intervals=None):
    samples = []
    for _ in range(count):
        start = time.perf_counter_ns()
        response = host.request(port, path, body=payload, tls_context=context)
        end = time.perf_counter_ns()
        samples.append((end - start) / 1_000_000)
        if intervals is not None:
            intervals.append((start, end))
        assert response[0] == 200 and response[2] == expected, f"Synthetic response mismatch (status {response[0]})"
    return samples


@contextmanager
def persistent_clients(port, contexts):
    """One fresh, authenticated downstream socket per client across warmup and timed load."""
    clients = {ctx: http.client.HTTPSConnection("127.0.0.1", port, timeout=4, context=ctx) for ctx in contexts}
    sockets = {}

    def batch(destination, context, path, payload, expected, count):
        assert destination == port
        conn = clients[context]
        if context not in sockets:
            conn.connect()
            assert conn.sock is not None and not conn.sock.session_reused
            conn.auto_open = False
            sockets[context] = conn.sock
        sock = sockets[context]
        samples = []
        for _ in range(count):
            assert conn.sock is sock and sock.fileno() >= 0, "Downstream socket changed before request"
            start = time.perf_counter_ns()
            response = host.exchange(conn, path, payload)
            samples.append((time.perf_counter_ns() - start) / 1_000_000)
            assert response[0] == 200 and response[2] == expected, "Synthetic persistent response mismatch"
            assert conn.sock is sock and sock.fileno() >= 0, "Downstream socket closed during batch"
        return samples

    try:
        yield batch
    finally:
        for conn in clients.values():
            conn.close()


def measure(port, contexts, path, payload, expected, *, batch_fn=request_batch, timed_batch_fn=None):
    def batch(index, count, fn):
        return fn(port, contexts[index], path, payload, expected, count)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda index: batch(index, 4, batch_fn), range(4)))
        start = time.perf_counter()
        samples = sorted(
            x
            for batch_result in pool.map(
                lambda index: batch(index, 64, timed_batch_fn or batch_fn), range(4)
            )
            for x in batch_result
        )
        elapsed = time.perf_counter() - start
    return {
        "successful_requests": len(samples),
        "elapsed_seconds": round(elapsed, 3),
        "requests_per_second": round(len(samples) / elapsed, 2),
        "latency_ms": {
            "median": round(statistics.median(samples), 3),
            "p95": round(samples[int(len(samples) * 0.95) - 1], 3),
            "p99": round(samples[int(len(samples) * 0.99) - 1], 3),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    lab = host.Lab(args.image)
    module = host.ROOT / "dist/veilguard-paired.wasm"
    try:
        lab.start()
        lab.certificates()
        result = {
            "format": "veilguard.phase1.benchmark/1",
            "synthetic_only": True,
            "image": args.image,
            "wasm_sha256": hashlib.sha256(module.read_bytes()).hexdigest(),
            "profile": {
                "proxy_cpus": 1,
                "proxy_memory_limit_mib": 128,
                "workers": 2,
                "protocol": "HTTP/1.1",
                "tls": "fresh mutually authenticated connections",
                "body_bytes": 30,
                "measured_requests": 256,
                "concurrent_clients": 4,
            },
            "measurements": {},
        }
        for name in ("baseline", "paired"):
            filters = (
                []
                if name == "baseline"
                else paired.filters(
                    *[
                        paired.policy(
                            role,
                            require_peer_identity=True,
                            identity_source="validated_mtls_listener",
                        )
                        for role in ("front", "back")
                    ]
                )
            )
            port = lab.proxy(
                {},
                module,
                http_filters=filters,
                workers=2,
                tls=True,
                require_client_certificate=True,
                memory_limit="128m",
                cpu_limit=1,
            )
            contexts = [lab.tls_client("client") for _ in range(4)]

            result["measurements"][name] = measure(port, contexts, "/safe", host.FIXTURE, host.FIXTURE)
            lab.docker("stop", "--time", "1", lab.proxy_names[port])
        (lab.temp / "benchmark-summary.json").write_text(
            json.dumps(result, indent=2) + "\n"
        )
        print(json.dumps(result), flush=True)
    except Exception:
        (lab.temp / "benchmark-failure.log").write_text(traceback.format_exc())
        raise SystemExit(
            "Synthetic benchmark failed; private diagnostics retained"
        ) from None
    finally:
        lab.close()


if __name__ == "__main__":
    main()
