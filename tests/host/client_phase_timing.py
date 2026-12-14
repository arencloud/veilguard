"""Aggregate client-side phase durations for the slowest scored full handshakes."""

from time import perf_counter_ns


class TimedHandshake:
    """Observe the TLS boundary while preserving the ordinary HTTPS request path."""
    def __init__(self, client):
        self.client = client
        self.verify_mode = client.verify_mode
        self.check_hostname = client.check_hostname
        self.finish = client.finish
        self.intervals = []

    def wrap_socket(self, raw, *, server_hostname):
        start = perf_counter_ns()
        sock = self.client.wrap_socket(raw, server_hostname=server_hostname)
        end = perf_counter_ns()
        self.intervals.append((start, end))
        return sock


def timed_phase_batch(port, client, path, payload, expected, count, *, batch, observations, split_http=False):
    handshake = TimedHandshake(client)
    intervals = []
    marks = {"http_boundaries": intervals} if split_http else {"intervals": intervals}
    latencies = batch(port, handshake, path, payload, expected, count, verify_handshake=True, **marks)
    rows = observations[client]
    for interval, (secure_start, secure_end) in zip(intervals, handshake.intervals, strict=True):
        if split_http:
            start, written, headers, end = interval
            boundaries = (start, secure_start, secure_end, written, headers, end)
        else:
            start, end = interval
            boundaries = (start, secure_start, secure_end, end)
        durations = tuple(right - left for left, right in zip(boundaries, boundaries[1:]))
        if min(durations) < 0:
            raise ValueError("Phase boundaries out of order within the client exchange")
        rows.append(durations)
    return latencies


def slowest_phases(observations, count, p95_ms, *, split_http=False):
    ordered = sorted((row for rows in observations.values() for row in rows), key=sum)
    if len(ordered) != count:
        raise ValueError("Expected a phase interval for every timed exchange")
    split = int(count * 0.95)
    p95_ns = sum(ordered[split - 1])
    if round(p95_ns / 1_000_000, 3) != p95_ms:
        raise ValueError("Phase intervals disagree with scored p95")
    tail = ordered[split:]
    http = ("request_write_ns", "wait_for_headers_ns", "read_and_close_ns") if split_http else ("http_ns",)
    names = ("tcp_ns", "tls_ns", *http)
    durations = dict(zip(names, map(sum, zip(*tail, strict=True)), strict=True))
    total = sum(durations.values())
    if split_http:
        durations["http_ns"] = total - durations["tcp_ns"] - durations["tls_ns"]
    return dict(exchanges=len(tail), p95_ns=p95_ns, minimum_ns=sum(tail[0]), total_ns=total, **durations)
