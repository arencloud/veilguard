#!/usr/bin/env python3
"""Measure fresh mTLS client phases and correlate them with per-stream queue or Envoy timings."""
import argparse
from contextlib import contextmanager, nullcontext
from functools import partial
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
from threading import Lock
import time
import traceback
from typing import NamedTuple
import urllib.request

spec = importlib.util.spec_from_file_location("release", Path(__file__).with_name("benchmark-response-release.py"))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
reuse = release.reuse
tail = reuse.worker.control.tail
PERIODS = (100000, 10000)
PROFILES = ("router", "retained", "diagnostic_control", "joined")


def round_order(index, profiles=PROFILES, settings=PERIODS):
    lanes = [(setting, profile) for setting in settings for profile in profiles]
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
        slow, other = client_groups(self.rows, lambda r: r.total_ns, sample)
        queued = sorted(r.delivery_us for r in self.rows if r.delivery_us is not None)
        threshold = queued[max(1, len(queued) * 95 // 100) - 1] if queued else None
        return {"queue_p95_us": threshold, "slow_client": cohort(slow, threshold),
                "other_clients": cohort(other, threshold)}


PHASES = ("tcp", "tls", "request_write", "wait_for_headers", "read_and_close")


def client_groups(rows, duration, sample):
    ordered = sorted(rows, key=duration)
    assert len(ordered) == reuse.profile.COUNT
    split = len(ordered) * 95 // 100
    assert round(duration(ordered[split - 1]) / 1e6, 3) == sample["latency_ms"]["p95"]
    return ordered[split:], ordered[:split]


def phase_cohort(rows):
    sums = {field + "_ns": sum(r[i + 1] - r[i] for r in rows) for i, field in enumerate(PHASES)}
    return {"exchanges": len(rows), "total_ns": sum(r[-1] - r[0] for r in rows), **sums}


class PostTlsProbe:
    def __init__(self, verify_handshake=False):
        self.verify_handshake = verify_handshake
        self.rows = []

    def timed_batch(self, port, context, path, payload, expected, count):
        rows = []
        for _ in range(count):
            tail.client_exchange(port, context, path, payload, expected, http_boundaries=rows,
                                 verify_handshake=self.verify_handshake)
        if any(len(r) != 6 or tuple(sorted(r)) != r for r in rows):
            raise ValueError("Invalid client phase boundaries")
        self.rows.extend(rows)
        return [(r[-1] - r[0]) / 1e6 for r in rows]

    def summarize(self, sample, _throttled_us):
        slow, other = client_groups(self.rows, lambda r: r[-1] - r[0], sample)
        return {"slow_client": phase_cohort(slow), "other_clients": phase_cohort(other)}


class ClientSpanProbe:
    def __init__(self):
        self.lock = Lock()
        self.next_slot = 0
        self.marks = {}
        self.groups = {}

    def timed_batch(self, port, context, path, payload, expected, count):
        with self.lock:
            first = self.next_slot
            self.next_slot += count
        rows = []
        for slot in range(first, first + count):
            tail.client_exchange(port, context, path, payload, expected, http_boundaries=rows, lab_slot=slot)
        if any(len(r) != 6 or tuple(sorted(r)) != r for r in rows):
            raise ValueError("Invalid client phase boundaries")
        with self.lock:
            self.marks.update(enumerate(rows, first))
        return [(r[-1] - r[0]) / 1e6 for r in rows]

    def summarize(self, sample, _throttled_us):
        # Break ties by synthetic slot, independently of access-log arrival order.
        slow, other = client_groups(sorted(self.marks), lambda s: self.marks[s][-1] - self.marks[s][0], sample)
        self.groups = {"slow_client": slow, "other_clients": other}
        return {name: phase_cohort([self.marks[s] for s in slots]) for name, slots in self.groups.items()}

    def collect_fixture(self, lab, port):
        request = urllib.request.Request(f"http://127.0.0.1:{lab.fixture_port}/bench-take-handling", data=b"")
        with urllib.request.urlopen(request, timeout=3) as response:
            fixture_ns = json.load(response)
        return reuse.collect_stream_stats(lab, port, partial(self.join, fixture_ns=fixture_ns))

    def join(self, data, expected, *, fixture_ns=None):
        timed, warmups = reuse.profile.COUNT, reuse.profile.WARMUP
        if expected != timed + warmups or set(self.marks) != set(range(timed)) or not self.groups:
            raise ValueError("Incomplete client sample")
        fields = (*reuse.COMPLETION_SPANS, *reuse.BODY_SPANS, "forward_during_receipt", "forward_after_receipt")
        if fixture_ns is not None:
            if (not isinstance(fixture_ns, list) or len(fixture_ns) != timed
                    or any(type(v) is not int or v < 0 for v in fixture_ns)):
                raise ValueError("Invalid or incomplete fixture handling sample")
            fields += tuple(reuse.UPSTREAM_SPANS)
        spans = {}
        untagged = 0
        for line in data.splitlines():
            token, _, timings = line.partition(b" ")
            extra = ()
            if fixture_ns is not None:
                parts = timings.rsplit(b" ", 2)
                if len(parts) != 3 or any(not re.fullmatch(rb"[0-9]{1,8}", v) for v in parts[1:]):
                    raise ValueError("Invalid upstream request timings")
                timings = parts[0]
                extra = tuple(map(int, parts[1:]))
            # Keep the component durations and omit the derived signed gap.
            values = reuse.completion_row(timings, body_end=True)[:-1]
            if extra and not 0 <= values[1] - sum(extra) <= 1:
                raise ValueError("Upstream request timings do not reconcile")
            values += extra
            if token == b"-":
                untagged += 1
                continue
            if not re.fullmatch(rb"0|[1-9][0-9]{0,2}", token):
                raise ValueError("Invalid lab slot")
            slot = int(token)
            if slot not in self.marks or slot in spans:
                raise ValueError("Unexpected or duplicate lab slot")
            spans[slot] = values
        if untagged != warmups or spans.keys() != self.marks.keys():
            raise ValueError("Incomplete downstream timing sample")
        result = {}
        for name, slots in self.groups.items():
            totals = {field + "_us": sum(spans[s][i] for s in slots) for i, field in enumerate(fields)}
            if fixture_ns is not None:
                totals["fixture_handling_ns"] = sum(fixture_ns[s] for s in slots)
            result[name] = {"exchanges": len(slots), **totals}
        return result


@contextmanager
def observe_queue(_lab, _name):
    yield ClientQueueProbe()


@contextmanager
def observe_http(_lab, _name, *, verify_handshake=False):
    yield PostTlsProbe(verify_handshake)


def measure_profile(lab, retained, period, profile, *, diagnostic=None, header=None, envoy_spans=False,
                    fixture_handling=False, cpu_limit=1, handshake_mode=None):
    joined = profile == "joined"
    observer = observe_queue if joined else None
    collect = reuse.connection_counts
    access_log = None
    if profile.endswith("_timed"):
        if envoy_spans or fixture_handling:
            probe = ClientSpanProbe()
            observer = lambda _lab, _name: nullcontext(probe)
            collect = partial(reuse.collect_stream_stats, summarize=probe.join)
            if fixture_handling:
                collect = probe.collect_fixture
            access_log = reuse.completion_logger(body_end=True, lab_slots=True, upstream_split=fixture_handling)
        else:
            observer = partial(observe_http, verify_handshake=handshake_mode is not None)
    module = diagnostic if profile in ("joined", "diagnostic_control") else retained
    stats = reuse.worker.measure(
        lab, module, "router" if profile in ("router", "router_timed") else "retained", False,
        cpu_period_us=period, cpu_limit=cpu_limit, throttling=True, collect=collect, access_log=access_log,
        observer=observer,
        response_observer=header if joined else None, handshake_mode=handshake_mode,
    )
    assert all(stats[k] == reuse.profile.WARMUP + reuse.profile.COUNT for k in
               ("upstream_connections", "upstream_requests", "downstream_connections", "downstream_requests"))
    return stats


def run(retained, diagnostic=None, *, post_tls=False, envoy_spans=False, fixture_handling=False):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    if sum((post_tls, envoy_spans, fixture_handling, diagnostic is not None)) != 1:
        raise ValueError("Select exactly one study")
    root = reuse.host.ROOT
    previous = json.loads((root / "tests/host/queue-quota.json").read_bytes())
    modules = {"retained": retained}
    if diagnostic is not None:
        modules["diagnostic"] = diagnostic
    digests = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in modules.items()}
    if digests != {name: previous["wasm_sha256"][name] for name in modules}:
        raise ValueError("Unexpected Wasm digest")
    profiles = ("router", "retained", "router_timed", "retained_timed") if diagnostic is None else PROFILES
    header = tail.header_observer({"response": "%FILTER_STATE(wasm.veilguard.bench.response_sample:PLAIN)%"})
    (root / "tmp").mkdir(exist_ok=True)
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        lab = reuse.host.Lab(previous["envoy_image"])
        try:
            lab.start(bench_handling=fixture_handling and index >= 0)
            lab.certificates()
            if index < 0:
                for module in modules.values():
                    for period in PERIODS:
                        reuse.verify(lab, module, cpu_period_us=period)
                        reuse.verify_body_order(lab, module, cpu_period_us=period)
                print("Enforcement and final-byte checks passed at both periods.", file=sys.stderr, flush=True)
                continue
            block = []
            for period, profile in round_order(index, profiles):
                print(f"Round {index + 1}, {period // 1000} ms, {profile}", file=sys.stderr, flush=True)
                stats = measure_profile(lab, retained, period, profile, diagnostic=diagnostic, header=header,
                                        envoy_spans=envoy_spans, fixture_handling=fixture_handling)
                block.append(dict(profile=profile, cpu_period_us=period, **stats))
            rounds.append(block)
        except Exception:
            (lab.temp / "client-queue-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Client queue comparison failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
    study = "client-spans" if envoy_spans else "post-tls" if post_tls else "client-queue"
    if fixture_handling:
        study = "fixture-handling"
    return {
        "format": f"veilguard.phase2.{study}/1",
        "synthetic_only": True, "envoy_image": previous["envoy_image"],
        "wasm_sha256": digests, "workers": 2, "clients": 4, "protocol": "HTTP/1.1", "mtls": True,
        "connection_mode": "fresh", "load": "sustained", "release_period_us": 100000,
        "cpu_periods_us": list(PERIODS), "cpu_limit_cores": 1, "memory_limit_mib": 128,
        "input_bytes": reuse.profile.SIZE, "warmup_per_proxy": reuse.profile.WARMUP,
        "timed_per_proxy": reuse.profile.COUNT, "round_idle_seconds": 20, "target_added_p95_ms": 2, "rounds": rounds,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True)
    study = parser.add_mutually_exclusive_group(required=True)
    study.add_argument("--diagnostic", type=Path)
    study.add_argument("--post-tls", action="store_true", help="Time HTTP phases on ordinary proxies using only client clocks")
    study.add_argument("--envoy-spans", action="store_true", help="Join client phases to local Envoy spans by synthetic request slot")
    study.add_argument("--fixture-handling", action="store_true", help="Split the upstream request and match local fixture handling")
    args = parser.parse_args()
    print(json.dumps(run(args.retained, args.diagnostic, post_tls=args.post_tls, envoy_spans=args.envoy_spans,
                         fixture_handling=args.fixture_handling), indent=2))
