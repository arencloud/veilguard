#!/usr/bin/env python3
"""Compare fresh and persistent downstream HTTP/1.1 connections using the retained Wasm."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import hashlib
import http.client
import importlib.util
import json
import re
from pathlib import Path
import sys
import time
import traceback
import urllib.parse
import urllib.request

spec = importlib.util.spec_from_file_location("worker", Path(__file__).with_name("benchmark-worker-cpu.py"))
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
phase2 = worker.phase2
host = phase2.host
profile = worker.control.holder


def connection_counts(lab, port):
    # Each lane starts a new proxy. Read only these four cumulative traffic counters.
    names = {"http.lab.downstream_cx_http1_total": "downstream_connections",
             "http.lab.downstream_rq_total": "downstream_requests",
             "cluster.fixture.upstream_cx_total": "upstream_connections",
             "cluster.fixture.upstream_rq_total": "upstream_requests"}
    query = urllib.parse.urlencode({"format": "json", "filter": "downstream_cx_http1_total|downstream_rq_total|upstream_cx_total|upstream_rq_total"})
    with urllib.request.urlopen(f"http://127.0.0.1:{lab.admin_ports[port]}/stats?{query}", timeout=3) as stream:
        counters = {names[s["name"]]: s["value"] for s in json.load(stream)["stats"] if s["name"] in names}
    assert len(counters) == len(names), "Missing connection or request evidence"
    return counters


def verify(lab, module, *, workers=2, cpu_period_us=None, cpu_limit=1):
    path = "/bench-edited?8192"
    original, edited = phase2.benchmark_messages(profile.SIZE)
    port = phase2.start_proxy(lab, module, "phase2", profile.SIZE, phase2.removal_policy(), workers=workers,
                              cpu_period_us=cpu_period_us, cpu_limit=cpu_limit)
    ctx = lab.tls_client("client")
    conn = http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=4)
    try:
        conn.connect()
        sock = conn.sock
        assert sock is not None and not sock.session_reused
        conn.auto_open = False
        for _ in range(2):
            status, _, body = host.exchange(conn, path, original)
            assert status == 200 and body == edited and conn.sock is sock
        before = lab.received()
        rejected = host.exchange(conn, path, b'{"fixture":"synthetic@example.invalid"}')
        host.denied(rejected)
        assert rejected[0] == 403 and lab.received() == before
        assert ctx.session_stats()["connect_good"] == 1
    finally:
        conn.close()


SWEEP_RATES = (300, 450, 600)
DELAY_RATES = (500, 550)


def sweep_rates(index):
    # Cover all six rate orders before repeating. Each rate starts two or three rounds.
    step = 1 if index // 3 % 2 == 0 else -1
    return tuple(SWEEP_RATES[(index + step * offset) % 3] for offset in range(3))


def measure_block(lab, module, index, rate, *, attribute_delay=False):
    lanes = (("router", "fresh"), ("retained", "fresh"), ("router", "reused"), ("retained", "reused"))
    exchanges = profile.WARMUP + profile.COUNT
    row = []
    for shift in (0, 1, 3, 2):
        lane, mode = lanes[(index + shift) % 4]
        print(f"Round {index + 1}, {rate or 'unpaced'} requests/s, {lane} {mode}", file=sys.stderr, flush=True)
        result = worker.measure(lab, module, lane, False, throttling=True,
                                reuse_connections=mode == "reused", collect=connection_counts, scheduled_rate=rate,
                                attribute_delay=attribute_delay)
        assert result["downstream_connections"] == (4 if mode == "reused" else exchanges)
        assert result["upstream_connections"] == result["upstream_requests"] == result["downstream_requests"] == exchanges
        row.append(dict(profile=lane, connection_mode=mode, **result))
    return row


COMPLETION_FILE = "/tmp/veilguard-stream-times.us"
COMPLETION_SPANS = {
    "before_forward": ("DS_RX_BEG", "US_TX_BEG"),
    "upstream_first_byte": ("US_TX_BEG", "US_RX_BEG"),
    "response_forward": ("US_RX_BEG", "DS_TX_BEG"),
    "to_downstream_first_byte": ("DS_RX_BEG", "DS_TX_BEG"),
}


BODY_SPANS = {"upstream_receipt": ("US_RX_BEG", "US_RX_END"), "to_last_upstream": ("DS_RX_BEG", "US_RX_END")}


UPSTREAM_SPANS = {"upstream_send": ("US_TX_BEG", "US_TX_END"), "after_upstream_send": ("US_TX_END", "US_RX_BEG")}


def completion_logger(body_end=False, *, lab_slots=False, upstream_split=False, request_receipt=False, upstream_connect=False):
    request_receipt = request_receipt or upstream_connect
    spans = COMPLETION_SPANS | BODY_SPANS if body_end else COMPLETION_SPANS
    if upstream_split:
        spans = spans | UPSTREAM_SPANS
    fields = [f"%COMMON_DURATION({begin}:{end}:us)%" for begin, end in spans.values()]
    if request_receipt:
        fields.extend(("%COMMON_DURATION(DS_RX_BEG:DS_RX_END:ns)%", "%COMMON_DURATION(DS_RX_BEG:US_TX_BEG:ns)%"))
    if upstream_connect:
        fields.extend(("%COMMON_DURATION(DS_RX_BEG:US_CX_BEG:ns)%", "%COMMON_DURATION(DS_RX_BEG:US_CX_END:ns)%",
                       "%COMMON_DURATION(US_CX_BEG:US_CX_END:ns)%"))
    if lab_slots:
        fields.insert(0, "%REQ(X-VEILGUARD-LAB-SLOT)%")
    return {"name": "envoy.access_loggers.file", "typed_config": {
        "@type": "type.googleapis.com/envoy.extensions.access_loggers.file.v3.FileAccessLog",
        "path": COMPLETION_FILE, "log_format": {"text_format_source": {"inline_string": " ".join(fields) + "\n"}},
    }}


def completion_row(line, body_end):
    pattern = rb"[0-9]{1,8}(?: [0-9]{1,8}){5}" if body_end else rb"[0-9]{1,8}(?: [0-9]{1,8}){3}"
    if not re.fullmatch(pattern, line):
        raise ValueError("Missing or invalid completion timing")
    values = tuple(map(int, line.split()))
    # Formatting each elapsed duration independently truncates fractions of a microsecond.
    if not 0 <= values[3] - sum(values[:3]) <= 2:
        raise ValueError("Completion spans do not reconcile")
    if body_end:
        before, upstream, forward, _, receipt, total_receipt = values
        if not 0 <= total_receipt - (before + upstream + receipt) <= 2:
            raise ValueError("Upstream receipt spans do not reconcile")
        gap = forward - receipt
        values += (min(forward, receipt), max(0, gap), gap)
    return values


def split_request_receipt(receipt_ns, first_write_ns, before_forward_us):
    if first_write_ns // 1000 != before_forward_us:
        raise ValueError("Request forwarding clocks do not reconcile")
    during = min(first_write_ns, receipt_ns)
    return (receipt_ns, during, first_write_ns - during, int(first_write_ns < receipt_ns),
            int(first_write_ns == receipt_ns), int(first_write_ns > receipt_ns))


def split_upstream_connect(receipt, first_write, connect_start, connect_end, connect_duration):
    if connect_duration < 0 or connect_end - connect_start != connect_duration:
        raise ValueError("Upstream TCP connection clocks do not reconcile")
    # Clip each boundary to the post-receipt window. An early write makes the window empty.
    end = max(receipt, first_write)
    start_clip = min(end, max(receipt, connect_start))
    end_clip = min(end, max(receipt, connect_end))
    overlap = end_clip - start_clip
    return (connect_duration, start_clip - receipt, overlap, end - end_clip, int(overlap > 0))


def join_client_spans(data, expected, groups, *, fixture_ns=None, request_receipt=False, upstream_connect=False):
    request_receipt = request_receipt or upstream_connect
    timed, warmups = profile.COUNT, profile.WARMUP
    slots = [slot for group in groups.values() for slot in group]
    if expected != timed + warmups or sorted(slots) != list(range(timed)):
        raise ValueError("Incomplete client sample")
    fields = (*COMPLETION_SPANS, *BODY_SPANS, "forward_during_receipt", "forward_after_receipt")
    if fixture_ns is not None:
        if (not isinstance(fixture_ns, list) or len(fixture_ns) != timed
                or any(type(v) is not int or v < 0 for v in fixture_ns)):
            raise ValueError("Invalid or incomplete fixture handling sample")
        fields += tuple(UPSTREAM_SPANS)
    keys = [field + "_us" for field in fields]
    if request_receipt:
        keys.extend(("request_receipt_ns", "before_forward_during_receipt_ns", "before_forward_after_receipt_ns",
                     "write_before_receipt_end", "write_at_receipt_end", "write_after_receipt_end"))
    if upstream_connect:
        keys.extend(("upstream_connect_ns", "post_receipt_before_connect_ns", "post_receipt_connect_overlap_ns",
                     "post_receipt_after_connect_ns", "connect_overlap_exchanges"))
    spans = {}
    untagged = 0
    for line in data.splitlines():
        token, _, timings = line.partition(b" ")
        if upstream_connect:
            parts = timings.rsplit(b" ", 3)
            if len(parts) != 4 or any(not re.fullmatch(rb"-?[0-9]{1,14}", v) for v in parts[1:]):
                raise ValueError("Invalid upstream TCP timing")
            timings = parts[0]
            connect_start, connect_end, connect_duration = map(int, parts[1:])
        if request_receipt:
            parts = timings.rsplit(b" ", 2)
            if len(parts) != 3 or any(not re.fullmatch(rb"[0-9]{1,14}", v) for v in parts[1:]):
                raise ValueError("Invalid downstream request timing")
            timings, receipt, first_write = parts
        extra = ()
        if fixture_ns is not None:
            parts = timings.rsplit(b" ", 2)
            if len(parts) != 3 or any(not re.fullmatch(rb"[0-9]{1,8}", v) for v in parts[1:]):
                raise ValueError("Invalid upstream request timings")
            timings = parts[0]
            extra = tuple(map(int, parts[1:]))
        # Keep the component durations and omit the derived signed gap.
        values = completion_row(timings, body_end=True)[:-1]
        if extra and not 0 <= values[1] - sum(extra) <= 1:
            raise ValueError("Upstream request timings do not reconcile")
        values += extra
        if request_receipt:
            receipt_ns, write_ns = int(receipt), int(first_write)
            values += split_request_receipt(receipt_ns, write_ns, values[0])
            if upstream_connect:
                values += split_upstream_connect(receipt_ns, write_ns, connect_start, connect_end, connect_duration)
        if token == b"-":
            untagged += 1
            continue
        if not re.fullmatch(rb"0|[1-9][0-9]{0,2}", token):
            raise ValueError("Invalid lab slot")
        slot = int(token)
        if slot >= timed or slot in spans:
            raise ValueError("Unexpected or duplicate lab slot")
        spans[slot] = values
    if untagged != warmups or len(spans) != timed:
        raise ValueError("Incomplete downstream timing sample")
    result = {}
    for name, slots in groups.items():
        totals = {key: sum(spans[s][i] for s in slots) for i, key in enumerate(keys)}
        if fixture_ns is not None:
            totals["fixture_handling_ns"] = sum(fixture_ns[s] for s in slots)
        result[name] = {"exchanges": len(slots), **totals}
    return result


def completion_stats(data, expected, body_end=False):
    lines = data.splitlines()
    if not expected or len(lines) != expected:
        raise ValueError("Incomplete completion timing batch")
    rows = [completion_row(line, body_end) for line in lines]
    rank = max(1, expected * 95 // 100)
    threshold = sorted(row[3] for row in rows)[rank - 1]
    result = {"total_p95_us": threshold}
    for group, cohort in (("all", rows), ("at_or_above_total_p95", [r for r in rows if r[3] >= threshold])):
        stats = {"streams": len(cohort)}
        fields = tuple(COMPLETION_SPANS)
        if body_end:
            fields += (*BODY_SPANS, "forward_during_receipt", "forward_after_receipt", "signed_gap")
            stats["downstream_first"] = sum(row[-1] < 0 for row in cohort)
            stats["same_microsecond"] = sum(row[-1] == 0 for row in cohort)
            stats["upstream_complete_first"] = sum(row[-1] > 0 for row in cohort)
        for index, field in enumerate(fields):
            values = sorted(r[index] for r in cohort)
            stats[field] = {"sum_us": sum(values), "p95_us": values[max(1, len(values) * 95 // 100) - 1]}
        result[group] = stats
    return result


def collect_completions(lab, port, body_end=False):
    return collect_stream_stats(lab, port, partial(completion_stats, body_end=body_end))


def collect_stream_stats(lab, port, summarize):
    counters = connection_counts(lab, port)
    name = lab.proxy_names[port]
    # Flush on orderly shutdown after the client schedule and CPU counter snapshots.
    lab.docker("stop", "--time", "5", name)
    local = lab.temp / (name + "-stream-times.us")
    lab.docker("cp", name + ":" + COMPLETION_FILE, local)
    try:
        stats = summarize(local.read_bytes(), counters["downstream_requests"])
    finally:
        local.unlink(missing_ok=True)
    return dict(counters, completion=stats)


def verify_split_response(lab, port, proxy, context, *, after_response=None):
    original, edited = phase2.benchmark_messages(profile.SIZE)
    conn = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=4)
    try:
        conn.request("POST", "/bench-edited?8192-split", edited if proxy == "router" else original,
                     headers={"Content-Type": "application/json"})
        with ThreadPoolExecutor(max_workers=1) as pool:
            headers = pool.submit(conn.getresponse)
            try:
                lab.wait_ready(lab.fixture_port, "/bench-split-status")
                if proxy == "router":
                    assert headers.result(timeout=2).status == 200
                else:
                    time.sleep(0.05)
                    assert not headers.done(), "Downstream response started while final fixture byte was held"
            finally:
                release = urllib.request.Request(f"http://127.0.0.1:{lab.fixture_port}/bench-split-release", data=b"")
                with urllib.request.urlopen(release, timeout=2) as reply:
                    assert reply.status == 204
            response = headers.result(timeout=2)
            assert response.status == 200 and response.read() == (original if proxy == "router" else edited)
            if after_response is not None:
                after_response()
    finally:
        conn.close()


def verify_body_order(lab, module, *, workers=2, cpu_period_us=None, cpu_limit=1):
    """Hold the last fixture byte and independently check both event orders on the wire."""
    for proxy in ("router", "phase2"):
        port = phase2.start_proxy(lab, module, proxy, profile.SIZE, phase2.removal_policy(),
                                  workers=workers, access_log=completion_logger(body_end=True),
                                  cpu_period_us=cpu_period_us, cpu_limit=cpu_limit)
        verify_split_response(lab, port, proxy, lab.tls_client("client"))
        stats = collect_completions(lab, port, body_end=True)["completion"]["all"]
        order = "downstream_first" if proxy == "router" else "upstream_complete_first"
        assert stats["streams"] == stats[order] == 1, "Completion order disagrees with split-body preflight"


def measure_delay_phases(lab, module, index, timed_client="phase_timed"):
    lanes = (("router", "ordinary"), ("retained", "ordinary"), ("router", timed_client), ("retained", timed_client))
    exchanges = profile.WARMUP + profile.COUNT
    row = []
    for shift in (0, 1, 3, 2):
        proxy, client = lanes[(index + shift) % 4]
        print(f"Round {index + 1}, 550 requests/s, {proxy} {client}", file=sys.stderr, flush=True)
        body_end = client == "body_end_log"
        log_streams = client in ("completion_log", "body_end_log")
        result = worker.measure(lab, module, proxy, False, throttling=True,
                                collect=partial(collect_completions, body_end=body_end) if log_streams else connection_counts,
                                scheduled_rate=550, attribute_delay=True, client_timing="ordinary" if log_streams else client,
                                access_log=completion_logger(body_end) if log_streams else None)
        assert all(result[key] == exchanges for key in
                   ("upstream_connections", "upstream_requests", "downstream_connections", "downstream_requests"))
        mode = {"observation": client} if timed_client in ("completion_log", "body_end_log") else {"client": client}
        row.append(dict(profile=proxy, **mode, **result))
    return row


def run(module, matched_rate=False, rate_sweep=False, start_delay=False, delay_phases=False, http_phases=False, envoy_phases=False, stream_completion=False, body_end=False):
    rate = 200 if matched_rate else None
    phase_studies = [(delay_phases, "phase_timed", "delay-phases"), (http_phases, "http_timed", "http-phases"),
                     (envoy_phases, "envoy_timed", "envoy-phases"),
                     (stream_completion, "completion_log", "stream-completion"), (body_end, "body_end_log", "body-end")]
    selected = next(((client, name) for enabled, client, name in phase_studies if enabled), None)
    pin = json.loads((host.ROOT / "tests/host/throttle-phases.json").read_bytes())
    digest = hashlib.sha256(module.read_bytes()).hexdigest()
    assert digest == pin["wasm_sha256"], "Unexpected ordinary Wasm"
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        lab = host.Lab(pin["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            if index < 0:
                verify(lab, module)
                if body_end:
                    verify_body_order(lab, module)
                    print("Verified both completion orders against a held final byte.", file=sys.stderr, flush=True)
                print("Verified per-request enforcement on one authenticated connection.", file=sys.stderr, flush=True)
                continue
            if selected:
                rounds.append(measure_delay_phases(lab, module, index, selected[0]))
            elif rate_sweep or start_delay:
                if start_delay:
                    # Swap block order in the second set of four balanced proxy orders.
                    rates = DELAY_RATES if (index % 2 == index // 4) else DELAY_RATES[::-1]
                else:
                    rates = sweep_rates(index)
                rounds.append([{"scheduled_requests_per_second": target,
                                "runs": measure_block(lab, module, index, target, attribute_delay=start_delay)}
                               for target in rates])
            else:
                rounds.append(measure_block(lab, module, index, rate))
        except Exception:
            (lab.temp / "connection-reuse-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Connection reuse study failed; diagnostics retained privately.") from None
        finally:
            lab.close()
    if selected:
        study = {"format": f"veilguard.phase2.{selected[1]}/1", "scheduled_requests_per_second": 550,
                 "connection_mode": "fresh"}
    elif start_delay:
        study = {"format": "veilguard.phase2.start-delay/1", "scheduled_rates": DELAY_RATES}
    elif rate_sweep:
        study = {"format": "veilguard.phase2.rate-sweep/1", "scheduled_rates": SWEEP_RATES}
    elif matched_rate:
        study = {"format": "veilguard.phase2.matched-rate/1", "scheduled_requests_per_second": rate}
    else:
        study = {"format": "veilguard.phase2.connection-reuse/1"}
    return {**study, "synthetic_only": True, "envoy_image": pin["envoy_image"],
            "wasm_sha256": digest, "workers": 2, "clients": 4, "protocol": "HTTP/1.1", "mtls": True,
            "cpu_quota_us": 100000, "cpu_period_us": 100000, "memory_limit_mib": 128,
            "input_bytes": profile.SIZE, "warmup_per_proxy": profile.WARMUP, "timed_per_proxy": profile.COUNT,
            "round_idle_seconds": 20, "rounds": rounds}


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for socket continuity, TLS and wire checks.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue-module", type=Path, required=True)
    pacing = parser.add_mutually_exclusive_group()
    pacing.add_argument("--body-end", action="store_true", help="Compare final upstream and first downstream response bytes at 550 requests/s")
    pacing.add_argument("--stream-completion", action="store_true", help="Measure the first upstream to first downstream response byte on completion")
    pacing.add_argument("--envoy-phases", action="store_true", help="Measure Envoy pre-forward and upstream times at 550 requests/s")
    pacing.add_argument("--http-phases", action="store_true", help="Time ordinary HTTPS request writes and response headers at 550 requests/s")
    pacing.add_argument("--delay-phases", action="store_true", help="Split preceding fresh exchanges into TCP, TLS and HTTP at 550 requests/s")
    pacing.add_argument("--start-delay", action="store_true", help="Measure previous-exchange overlap at 500 and 550 requests/s")
    pacing.add_argument("--rate-sweep", action="store_true", help="Compare 300, 450 and 600 requests/s in each round")
    pacing.add_argument("--matched-rate", action="store_true", help="Schedule 200 requests/s for all four profiles")
    args = parser.parse_args()
    print(json.dumps(run(args.queue_module, args.matched_rate, args.rate_sweep, args.start_delay, args.delay_phases, args.http_phases, args.envoy_phases, args.stream_completion, args.body_end), indent=2))
