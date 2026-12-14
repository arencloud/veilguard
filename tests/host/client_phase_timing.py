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


def timed_phase_batch(port, client, path, payload, expected, count, *, batch, observations):
    handshake = TimedHandshake(client)
    intervals = []
    latencies = batch(port, handshake, path, payload, expected, count, intervals=intervals, verify_handshake=True)
    rows = observations[client]
    for (start, end), (secure_start, secure_end) in zip(intervals, handshake.intervals, strict=True):
        if not start <= secure_start <= secure_end <= end:
            raise ValueError("TLS interval exceeds the client exchange")
        rows.append((secure_start - start, secure_end - secure_start, end - secure_end))
    return latencies


def slowest_phases(observations, count, p95_ms):
    ordered = sorted((row for rows in observations.values() for row in rows), key=sum)
    if len(ordered) != count:
        raise ValueError("Expected a phase interval for every timed exchange")
    split = int(count * 0.95)
    p95_ns = sum(ordered[split - 1])
    if round(p95_ns / 1_000_000, 3) != p95_ms:
        raise ValueError("Phase intervals disagree with scored p95")
    tail = ordered[split:]
    tcp, tls, http = map(sum, zip(*tail, strict=True))
    return dict(exchanges=len(tail), p95_ns=p95_ns, minimum_ns=sum(tail[0]), total_ns=tcp + tls + http,
                tcp_ns=tcp, tls_ns=tls, http_ns=http)
