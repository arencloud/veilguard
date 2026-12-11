#!/usr/bin/env python3
"""Measure the protected request's Wasm header scans as synthetic field counts or value lengths vary."""
import argparse
from functools import partial
import hashlib
import importlib.util
from itertools import permutations
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


reuse = load("benchmark-connection-reuse")
wire = load("test-policy-host")
EXCHANGES = reuse.profile.WARMUP + reuse.profile.COUNT
WIDTHS = (0, 8, 32)
VALUE_BYTES = (16, 128, 1024)
BUILDS = ("two_pass", "single_pass")
OPS = ("clock_pair", "scope", "representation", "combined")
PINS = {"two_pass": "c0f727720fa1f1ec1a15d7b02f9c2aa002a1daf3a0437a6ff231a831fb6c6342",
        "single_pass": "e1e7dd644bdb863e4a55d8924bc8b68b98c61d12d5b80ce1777c20a5f34ed121"}

MAP_PIN = "bc8e13813d6b621ad7ee0445c053e14f22a5b62b18619dbedd25550c108d2c72"


def round_order(index):
    runs = [(n, build) for n in WIDTHS for build in BUILDS]
    return [runs[(index + offset) % 6] for offset in (0, 1, 5, 2, 4, 3)]


def control_order(index):
    # Four rotations balance positions and adjacent ordered pairs. Repeat the
    # rotations in reverse round order for a second complete block.
    lanes = ((16, "short"), (128, "control_a"), (1024, "long"), (128, "control_b"))
    rotation = (0, 1, 2, 3, 3, 2, 1, 0)[index]
    return [lanes[(rotation + offset) % 4] for offset in (0, 1, 3, 2)]


def fields(n, value_bytes=16):
    value = ("synthetic-canary" * ((value_bytes + 15) // 16))[:value_bytes]
    return {f"x-lab-field-{index:02}": value for index in range(n)}


def parse_logs(raw):
    totals = {op: {"calls": 0, "elapsed_ns": 0} for op in OPS}
    width = {"min": None, "max": 0, "sum": 0}
    ordinary = []
    for line in raw.splitlines():
        message = line.partition(b"wasm log ")[2].partition(b": ")[2]
        if not message.startswith(b"vg_headers"):
            ordinary.append(line)
            continue
        if not re.fullmatch(rb"vg_headers(?: [0-9]{1,20}){12}", message):
            raise ValueError("Malformed header timing record")
        low, high, count_sum, *pairs, invalid = map(int, message.split()[1:])
        if invalid or not 0 < low <= high:
            raise ValueError("Invalid clock or header width")
        snapshots = pairs[2] + pairs[6]  # scope-only and combined calls each see one map
        if not low * snapshots <= count_sum <= high * snapshots:
            raise ValueError("Inconsistent header widths")
        width["min"] = min(low, width["min"]) if width["min"] is not None else low
        width["max"] = max(width["max"], high)
        width["sum"] += count_sum
        for op, calls, elapsed in zip(OPS, pairs[::2], pairs[1::2], strict=True):
            totals[op]["calls"] += calls
            totals[op]["elapsed_ns"] += elapsed
    return totals, width, b"\n".join(ordinary)


def parse_map_logs(raw):
    totals = {op: {"calls": 0, "elapsed_ns": 0} for op in ("clock_pair", "map_read")}
    other = []
    for line in raw.splitlines():
        message = line.partition(b"wasm log ")[2].partition(b": ")[2]
        if not message.startswith(b"vg_request_map"):
            other.append(line)
            continue
        if not re.fullmatch(rb"vg_request_map(?: [0-9]{1,20}){5}", message):
            raise ValueError("Malformed request-map timing record")
        clocks, clock_ns, reads, read_ns, invalid = map(int, message.split()[1:])
        if invalid or clocks != reads or not reads:
            raise ValueError("Invalid request-map timing counts")
        for op, elapsed in (("clock_pair", clock_ns), ("map_read", read_ns)):
            totals[op]["calls"] += reads
            totals[op]["elapsed_ns"] += elapsed
    return totals, b"\n".join(other)


def collect(lab, port, *, build):
    n = 2 * EXCHANGES
    wanted = (2 * n, n, n, 0) if build != "single_pass" else (n, 0, 0, n)
    expected_events = [wire.expected_event(side, "fields_removed") for side in ("request", "response")] * EXCHANGES
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        time.sleep(0.05)
        logs = subprocess.run(["docker", "logs", lab.proxy_names[port]], capture_output=True, check=True, timeout=10)
        raw = logs.stdout + logs.stderr
        extra = {}
        if build == "request_map":
            reads, raw = parse_map_logs(raw)
            if reads["map_read"]["calls"] != n:
                continue
            extra["map_operations"] = reads
        totals, width, ordinary = parse_logs(raw)
        if tuple(totals[op]["calls"] for op in OPS) == wanted:
            wire.validate_events(ordinary, expected_events, timing_events=False, unordered=True)
            return dict(reuse.connection_counts(lab, port), operations=totals, observed_fields=width, **extra)
    raise ValueError("Incomplete header timings")


def preflight(lab, module, cases):
    policy = reuse.phase2.removal_policy()
    port = reuse.phase2.start_proxy(lab, module, "phase2", reuse.profile.SIZE, policy)
    ctx = lab.tls_client("client")
    original, edited = reuse.phase2.benchmark_messages(reuse.profile.SIZE)
    for headers in cases.values():
        result = reuse.host.request(port, "/bench-edited?8192", body=original, headers=headers, tls_context=ctx)
        assert result[0] == 200 and result[2] == edited
        before = lab.received()
        for path, reason in (("/outside", "scope"), ("/bench-edited", "headers")):
            result = reuse.host.request(port, path, body=original, headers=dict(headers, **{"Content-Type": "text/plain"}),
                                       tls_context=ctx)
            reuse.host.denied(result)
            assert result[0] == 403 and result[1].get("x-veilguard-reason") == reason and lab.received() == before
    reuse.verify_body_order(lab, module)


def check_widths(block):
    base = next(row["observed_fields"] for row in block if row["extra_fields"] == 0)
    for row in block:
        extra = row["extra_fields"]
        assert row["observed_fields"] == {"min": base["min"] + extra, "max": base["max"] + extra,
                                         "sum": base["sum"] + 2 * EXCHANGES * extra}, "Unexpected snapshot width"


def run(modules, *, value_study=False, repeat_control=False):
    value_study = value_study or repeat_control
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    digests = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in modules.items()}
    map_study = set(modules) == {"request_map"}
    if value_study and not map_study:
        raise ValueError("Value-length study requires the request-map module")
    cases = ({n: fields(8, n) for n in VALUE_BYTES} if value_study else {n: fields(n) for n in WIDTHS})
    if digests != ({"request_map": MAP_PIN} if map_study else PINS):
        raise ValueError("Unexpected header timing module")
    root = reuse.host.ROOT
    image = json.loads((root / "tests/host/single-pass.json").read_bytes())["envoy_image"]
    (root / "tmp").mkdir(exist_ok=True)
    rounds = []
    for index in range(-1, 8 if repeat_control else 6):
        if index >= 0:
            time.sleep(20)
        lab = reuse.host.Lab(image)
        try:
            lab.start(bench_handling=True)
            lab.certificates()
            if index < 0:
                for module in modules.values():
                    preflight(lab, module, cases)
                print("Preflight passed all header cases and final-byte holds.", file=sys.stderr, flush=True)
                continue
            block = []
            if repeat_control:
                order = [(n, "request_map", label) for n, label in control_order(index)]
            else:
                pairs = ([(n, "request_map") for n in list(permutations(cases))[index]]
                         if map_study else round_order(index))
                order = [(n, build, None) for n, build in pairs]
            for n, build, label in order:
                if value_study or block:
                    lab.start_fixture(bench_handling=True, field_value_bytes=n if value_study else None)
                unit = "bytes per added field" if value_study else "additional fields"
                print(f"Round {index + 1}, {build}, {n} {unit}", file=sys.stderr, flush=True)
                stats = reuse.worker.measure(lab, modules[build], "retained", False, handshake_mode="full",
                                             scheduler_wait=repeat_control, request_headers=cases[n], collect=partial(collect, build=build))
                assert all(stats[k] == EXCHANGES for k in ("upstream_connections", "upstream_requests",
                                                           "downstream_connections", "downstream_requests"))
                block.append(dict(build=build, extra_fields=len(cases[n]), operations=stats["operations"],
                                  observed_fields=stats["observed_fields"], handshakes=stats["handshakes"],
                                  success_events={"request": EXCHANGES, "response": EXCHANGES}))
                if map_study:
                    block[-1]["map_operations"] = stats["map_operations"]
                if value_study:
                    block[-1].update(value_bytes=n, fixture_verified_requests=EXCHANGES)
                if repeat_control:
                    block[-1].update(lane=label, workers_total_us=stats["workers_total_us"],
                                     workers_runqueue_us=stats["workers_runqueue_us"],
                                     worker_timeslices=stats["worker_timeslices"])
            if value_study:
                for row in block:
                    assert row["observed_fields"] == {"min": 16, "max": 17, "sum": 33 * EXCHANGES}
            else:
                check_widths(block)
            rounds.append(block)
        except Exception:
            (lab.temp / "header-timing-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Header timing study failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
    schema = "veilguard.phase2.request-map-timing/1" if map_study else "veilguard.phase2.header-timing/1"
    settings = {"extra_field_counts": WIDTHS}
    if value_study:
        schema = "veilguard.phase2.request-value-timing/1"
        settings = {"extra_field_counts": [8], "value_lengths_bytes": VALUE_BYTES}
    if repeat_control:
        schema = "veilguard.phase2.request-value-controls/1"
    return {"format": schema, "synthetic_only": True, "envoy_image": image,
            "wasm_sha256": digests, **settings, "workers": 2, "clients": 4,
            "protocol": "HTTP/1.1", "tls_version": "TLSv1.3", "mtls": True, "handshake_mode": "full",
            "connection_mode": "fresh", "cpu_quota_us": 100000, "cpu_period_us": 100000,
            "memory_limit_mib": 128, "input_bytes": reuse.profile.SIZE, "round_idle_seconds": 20,
            "warmup_per_proxy": reuse.profile.WARMUP, "timed_per_proxy": reuse.profile.COUNT, "rounds": rounds}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--two-pass", type=Path)
    parser.add_argument("--single-pass", type=Path)
    parser.add_argument("--request-map", type=Path)
    studies = parser.add_mutually_exclusive_group()
    studies.add_argument("--repeat-128", action="store_true", help="repeat the 128-byte case and collect worker scheduler totals")
    studies.add_argument("--vary-value-bytes", action="store_true", help="keep eight fields and vary their value lengths")
    options = vars(parser.parse_args())
    repeat_control = options.pop("repeat_128")
    value_study = options.pop("vary_value_bytes")
    modules = {name: path for name, path in options.items() if path is not None}
    if (value_study or repeat_control) and set(modules) != {"request_map"}:
        parser.error("Value-length studies require --request-map")
    if set(modules) != set(BUILDS) and set(modules) != {"request_map"}:
        parser.error("Supply --request-map or both --two-pass and --single-pass")
    print(json.dumps(run(modules, value_study=value_study, repeat_control=repeat_control), indent=2))
