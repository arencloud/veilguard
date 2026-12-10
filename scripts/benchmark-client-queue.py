#!/usr/bin/env python3
"""Measure fresh client TLS and response queue delivery on the same synthetic exchange."""
import argparse
from contextlib import contextmanager
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import time
import traceback
from typing import NamedTuple

spec = importlib.util.spec_from_file_location("release", Path(__file__).with_name("benchmark-response-release.py"))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
reuse = release.reuse
tail = reuse.worker.control.tail
PERIODS = (100000, 10000)
PROFILES = ("router", "retained", "diagnostic_control", "joined")


def round_order(index):
    lanes = [(period, profile) for period in PERIODS for profile in PROFILES]
    return [lanes[(index + shift) % 8] for shift in (0, 1, 7, 2, 6, 3, 5, 4)]


class Exchange(NamedTuple):
    total_ns: int
    tcp_ns: int
    tls_ns: int
    delivery_us: int | None


def delivery_time(headers):
    values = headers.get_all(tail.HEADER + "response", [])
    if len(values) != 1:
        raise ValueError("Missing or repeated timing header")
    _, _, source, *phases = release.release_sample(values[0].encode("ascii"), queue_timing=True)
    return phases[1] if source == b"queue" else None


def cohort(rows, threshold):
    queue = [r.delivery_us for r in rows if r.delivery_us is not None]
    total = sum(r.total_ns for r in rows)
    tcp = sum(r.tcp_ns for r in rows)
    tls = sum(r.tls_ns for r in rows)
    return {
        "exchanges": len(rows), "queue_releases": len(queue), "watchdog_releases": len(rows) - len(queue),
        "slow_queue_releases": sum(d >= threshold for d in queue),
        "total_ns": total, "tcp_ns": tcp, "tls_ns": tls, "delivery_us": sum(queue),
        "other_ns": total - tcp - tls - 1000 * sum(queue),
    }


class ClientQueueProbe:
    def __init__(self):
        self.rows = []

    def timed_batch(self, port, context, path, payload, expected, count):
        rows = []
        for _ in range(count):
            marks = []
            headers, _ = tail.client_exchange(port, context, path, payload, expected, boundaries=marks)
            (start, connected, secured, end), = marks
            delivery = delivery_time(headers)
            if delivery is not None and delivery * 1000 > end - secured:
                raise ValueError("Queue delivery exceeds the enclosing client interval")
            rows.append(Exchange(end - start, connected - start, secured - connected, delivery))
        self.rows.extend(rows)
        return [r.total_ns / 1e6 for r in rows]

    def summarize(self, sample, _throttled_us):
        ordered = sorted(self.rows, key=lambda row: row.total_ns)
        split = len(ordered) * 95 // 100
        assert len(ordered) == reuse.profile.COUNT
        assert round(ordered[split - 1].total_ns / 1e6, 3) == sample["latency_ms"]["p95"]
        queued = sorted(r.delivery_us for r in ordered if r.delivery_us is not None)
        threshold = queued[max(1, len(queued) * 95 // 100) - 1] if queued else None
        return {"queue_p95_us": threshold, "slow_client": cohort(ordered[split:], threshold),
                "other_clients": cohort(ordered[:split], threshold)}


@contextmanager
def observe(_lab, _name):
    yield ClientQueueProbe()


def run(retained, diagnostic):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    root = reuse.host.ROOT
    previous = json.loads((root / "tests/host/queue-quota.json").read_bytes())
    modules = {"retained": retained, "diagnostic": diagnostic}
    digests = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in modules.items()}
    if digests != previous["wasm_sha256"]:
        raise ValueError("Unexpected Wasm digest")
    header = tail.header_observer({"response": "%FILTER_STATE(wasm.veilguard.bench.response_sample:PLAIN)%"})
    (root / "tmp").mkdir(exist_ok=True)
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        lab = reuse.host.Lab(previous["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            if index < 0:
                for module in modules.values():
                    for period in PERIODS:
                        reuse.verify(lab, module, cpu_period_us=period)
                        reuse.verify_body_order(lab, module, cpu_period_us=period)
                print("Both modules passed enforcement and final-byte checks.", file=sys.stderr, flush=True)
                continue
            block = []
            for period, profile in round_order(index):
                joined = profile == "joined"
                module = diagnostic if profile in ("joined", "diagnostic_control") else retained
                print(f"Round {index + 1}, {period // 1000} ms, {profile}", file=sys.stderr, flush=True)
                stats = reuse.worker.measure(
                    lab, module, "router" if profile == "router" else "retained", False,
                    cpu_period_us=period, throttling=True, collect=reuse.connection_counts,
                    observer=observe if joined else None, response_observer=header if joined else None,
                )
                assert all(stats[k] == reuse.profile.WARMUP + reuse.profile.COUNT for k in
                           ("upstream_connections", "upstream_requests", "downstream_connections", "downstream_requests"))
                block.append(dict(profile=profile, cpu_period_us=period, **stats))
            rounds.append(block)
        except Exception:
            (lab.temp / "client-queue-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Client queue comparison failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
    return {
        "format": "veilguard.phase2.client-queue/1", "synthetic_only": True, "envoy_image": previous["envoy_image"],
        "wasm_sha256": digests, "workers": 2, "clients": 4, "protocol": "HTTP/1.1", "mtls": True,
        "connection_mode": "fresh", "load": "sustained", "release_period_us": 100000,
        "cpu_periods_us": list(PERIODS), "cpu_limit_cores": 1, "memory_limit_mib": 128,
        "input_bytes": reuse.profile.SIZE, "warmup_per_proxy": reuse.profile.WARMUP,
        "timed_per_proxy": reuse.profile.COUNT, "round_idle_seconds": 20, "target_added_p95_ms": 2, "rounds": rounds,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True)
    parser.add_argument("--diagnostic", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.retained, args.diagnostic), indent=2))
