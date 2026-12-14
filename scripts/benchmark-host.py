#!/usr/bin/env python3
"""Reproducible synthetic comparison; aggregate timings only, no host identity.

Includes full TLS handshake cost. Results characterize this fixture and container
budget, not DLP scanning throughput or production capacity.
"""

import argparse
import concurrent.futures
from contextlib import contextmanager
import http.client
from functools import partial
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


TLS_PHASES = ("tcp", "tls", "http")
HTTP_PHASES = ("setup_and_write", "wait_for_headers", "read_and_close")


def request_batch(port, context, path, payload, expected, count, *, intervals=None, http_boundaries=None, observe_response=None, verify_handshake=False, headers=None, first_slot=None):
    samples = []
    for index in range(count):
        request_headers = headers if first_slot is None else {**(headers or {}), "x-veilguard-lab-slot": str(first_slot + index)}
        marks = [] if http_boundaries is not None else None
        start = time.perf_counter_ns()
        response = host.request(port, path, body=payload, headers=request_headers, tls_context=context, http_marks=marks,
                                preserve_headers=observe_response is not None,
                                after_response=context.finish if verify_handshake else None)
        end = time.perf_counter_ns()
        samples.append((end - start) / 1_000_000)
        if intervals is not None:
            intervals.append((start, end))
        assert response[0] == 200 and response[2] == expected, f"Synthetic response mismatch (status {response[0]})"
        if http_boundaries is not None:
            written, headers_read = marks
            http_boundaries.append((start, written, headers_read, end))
        if observe_response is not None:
            observe_response(response[1])
    return samples


def http_phase_exchange(port, context, path, payload, expected, *, boundaries, observe_response=None):
    request_batch(port, context, path, payload, expected, 1, http_boundaries=boundaries, observe_response=observe_response)


@contextmanager
def persistent_clients(port, contexts):
    """One fresh, authenticated downstream socket per client across warmup and timed load."""
    clients = {ctx: http.client.HTTPSConnection("127.0.0.1", port, timeout=4, context=ctx) for ctx in contexts}
    sockets = {}

    def batch(destination, context, path, payload, expected, count, *, intervals=None):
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
            end = time.perf_counter_ns()
            samples.append((end - start) / 1_000_000)
            if intervals is not None:
                intervals.append((start, end))
            assert response[0] == 200 and response[2] == expected, "Synthetic persistent response mismatch"
            assert conn.sock is sock and sock.fileno() >= 0, "Downstream socket closed during batch"
        return samples

    try:
        yield batch
    finally:
        for conn in clients.values():
            conn.close()


def scheduled_client(index, clients, rate, epoch, warmup, timed, send_one, *, keep_warmup=False):
    """Stagger client slots on one monotonic clock. Keep late requests on their original schedule."""
    observations = []
    for sequence in range(warmup + timed):
        slot = index + sequence * clients
        due = epoch + slot * 1_000_000_000 // rate
        while (remaining := due - time.perf_counter_ns()) > 0:
            time.sleep(remaining / 1_000_000_000)
        start, end = send_one()
        assert due <= start <= end
        if keep_warmup or sequence >= warmup:
            observations.append((due, start, end))
    return observations


def start_delay_parts(batches, warmup, rate):
    """Intersect each start-delay interval with its own client's preceding exchange."""
    assert warmup > 0
    fields = ("requests", "overlaps_previous", "delay_ns", "before_previous_ns", "in_flight_ns", "after_previous_ns")
    totals = {group: dict.fromkeys(fields, 0) for group in ("all", "late_by_slot")}
    for batch in batches:
        for index in range(warmup, len(batch)):
            due, start, _ = batch[index]
            _, prev_start, prev_end = batch[index - 1]
            assert prev_start <= prev_end <= start and due <= start
            delay = start - due
            before = max(0, prev_start - due)
            overlap = max(0, prev_end - max(due, prev_start))
            after = start - max(due, prev_end)
            assert before + overlap + after == delay
            groups = ("all", "late_by_slot") if delay * rate >= 1_000_000_000 else ("all",)
            for group in groups:
                counts = totals[group]
                counts["requests"] += 1
                counts["overlaps_previous"] += overlap > 0
                counts["delay_ns"] += delay
                counts["before_previous_ns"] += before
                counts["in_flight_ns"] += overlap
                counts["after_previous_ns"] += after
    return totals


def previous_phase_overlap(batches, phase_bounds, warmup, rate, parts, phases=TLS_PHASES):
    """Split overlap at the two internal timestamps recorded by the selected client."""
    fields = ("duration_ns", "overlap_ns", "overlapping_requests")
    totals = {group: {phase: dict.fromkeys(fields, 0) for phase in phases} for group in parts}
    assert warmup > 0
    for batch, bounds in zip(batches, phase_bounds, strict=True):
        for (_, start, end), (begin, first, second, finish) in zip(batch, bounds, strict=True):
            assert start == begin <= first <= second <= finish == end
        for index in range(warmup, len(batch)):
            due, start, _ = batch[index]
            prev = bounds[index - 1]
            assert prev[-1] <= start
            groups = ("all", "late_by_slot") if (start - due) * rate >= 1_000_000_000 else ("all",)
            for name, left, right in zip(phases, prev[:-1], prev[1:], strict=True):
                overlap = max(0, right - max(left, due))
                for group in groups:
                    stats = totals[group][name]
                    stats["duration_ns"] += right - left
                    stats["overlap_ns"] += overlap
                    stats["overlapping_requests"] += overlap > 0
    for group, stats in totals.items():
        assert sum(v["overlap_ns"] for v in stats.values()) == parts[group]["in_flight_ns"]
    return totals


def preceding_envoy_times(batches, phase_bounds, samples, warmup, rate):
    """Match server elapsed times to the same client's preceding response."""
    fields = ("requests", "before_forward_us", "upstream_first_byte_us", "client_header_wait_ns",
              "client_header_overlap_ns", "before_longer", "equal")
    totals = {group: dict.fromkeys(fields, 0) for group in ("all", "late_by_slot", "late_header_overlap")}
    assert warmup > 0
    for batch, bounds, durations in zip(batches, phase_bounds, samples, strict=True):
        assert len(batch) == len(bounds) == len(durations)
        for i in range(warmup, len(batch)):
            due, start, _ = batch[i]
            _, written, headers, end = bounds[i - 1]
            before, upstream = durations[i - 1]
            assert written <= headers <= end <= start and min(before, upstream) >= 0
            overlap = max(0, headers - max(written, due))
            late = (start - due) * rate >= 1_000_000_000
            for group, stats in totals.items():
                if group == "late_by_slot" and not late:
                    continue
                if group == "late_header_overlap" and not (late and overlap):
                    continue
                stats["requests"] += 1
                stats["before_forward_us"] += before
                stats["upstream_first_byte_us"] += upstream
                stats["client_header_wait_ns"] += headers - written
                stats["client_header_overlap_ns"] += overlap
                stats["before_longer"] += before > upstream
                stats["equal"] += before == upstream
    return totals


def measure_scheduled(port, contexts, path, payload, expected, batch_fn, rate, *,
                      attribute_delay=False, phase_exchange=None, phase_names=TLS_PHASES, envoy_reader=None):
    clients = len(contexts)
    assert phase_exchange is None or attribute_delay
    phase_bounds = [[] for _ in contexts] if phase_exchange else None
    envoy_samples = [[] for _ in contexts] if envoy_reader else None
    assert envoy_reader is None or (phase_exchange and phase_names == HTTP_PHASES)
    # The same uninterrupted schedule covers warmup and timed traffic.
    with concurrent.futures.ThreadPoolExecutor(max_workers=clients) as pool:
        epoch = time.perf_counter_ns() + 50_000_000

        def run(index):
            exchange = phase_exchange
            if envoy_reader:
                def collect(headers):
                    envoy_samples[index].append(envoy_reader(headers))
                exchange = partial(exchange, observe_response=collect)

            def send_one():
                if exchange:
                    bounds = phase_bounds[index]
                    exchange(port, contexts[index], path, payload, expected, boundaries=bounds)
                    return bounds[-1][0], bounds[-1][-1]
                intervals = []
                batch_fn(port, contexts[index], path, payload, expected, 1, intervals=intervals)
                interval, = intervals
                return interval

            return scheduled_client(index, clients, rate, epoch, 4, 64, send_one, keep_warmup=attribute_delay)

        batches = list(pool.map(run, range(clients)))
    first_timed = 4 if attribute_delay else 0
    timings = [sample for batch in batches for sample in batch[first_timed:]]

    def p95_ms(values):
        return round(sorted(values)[int(len(timings) * 0.95) - 1] / 1_000_000, 3)

    starts = [start for _, start, _ in timings]
    lags = [start - due for due, start, _ in timings]
    elapsed = max(end for _, _, end in timings) - min(due for due, _, _ in timings)
    sample = {
        "successful_requests": len(timings),
        "requests_per_second": round(len(timings) * 1_000_000_000 / elapsed, 2),
        "latency_ms": {"p95": p95_ms(end - start for _, start, end in timings)},
        "schedule": {
            "starts_per_second": round((len(starts) - 1) * 1_000_000_000 / (max(starts) - min(starts)), 2),
            "start_lag_p95_ms": p95_ms(lags),
            "start_lag_max_ms": round(max(lags) / 1_000_000, 3),
            "late_by_slot": sum(lag * rate >= 1_000_000_000 for lag in lags),
            "scheduled_to_end_p95_ms": p95_ms(end - due for due, _, end in timings),
        },
    }
    if attribute_delay:
        parts = start_delay_parts(batches, first_timed, rate)
        assert parts["all"]["requests"] == len(timings)
        assert parts["late_by_slot"]["requests"] == sample["schedule"]["late_by_slot"]
        sample["schedule"]["start_delay"] = parts
        if phase_exchange:
            sample["schedule"]["previous_phases"] = previous_phase_overlap(batches, phase_bounds, first_timed, rate, parts, phase_names)
        if envoy_reader:
            totals = preceding_envoy_times(batches, phase_bounds, envoy_samples, first_timed, rate)
            for group in ("all", "late_by_slot"):
                assert totals[group]["requests"] == parts[group]["requests"]
                assert totals[group]["client_header_overlap_ns"] == sample["schedule"]["previous_phases"][group]["wait_for_headers"]["overlap_ns"]
            sample["schedule"]["preceding_envoy"] = totals
    return sample


def warm_clients(pool, contexts, batch):
    list(pool.map(lambda client: batch(client, 4), contexts))


def timed_window(pool, contexts, batch, *, requests_per_client=64):
    start = time.perf_counter()
    samples = sorted(x for group in pool.map(lambda client: batch(client, requests_per_client), contexts) for x in group)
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


def measure_windows(port, contexts, path, payload, expected, *, windows, batch_fn=request_batch, timed_batch_fn=None,
                    window_fn=timed_window):
    if windows < 1:
        raise ValueError("Expected at least one timed window")

    def warm(client, count):
        return batch_fn(port, client, path, payload, expected, count)

    def timed(client, count):
        return (timed_batch_fn or batch_fn)(port, client, path, payload, expected, count)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        warm_clients(pool, contexts, warm)
        return [window_fn(pool, contexts, timed) for _ in range(windows)]


def measure(port, contexts, path, payload, expected, *, batch_fn=request_batch, timed_batch_fn=None):
    return measure_windows(port, contexts, path, payload, expected, windows=1, batch_fn=batch_fn,
                           timed_batch_fn=timed_batch_fn)[0]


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
