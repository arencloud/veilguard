#!/usr/bin/env python3
"""Compare same-stream response evaluation, approval wait and Envoy forwarding in a synthetic lab."""

import argparse
from functools import partial
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
import time
import traceback

spec = importlib.util.spec_from_file_location("reuse", Path(__file__).with_name("benchmark-connection-reuse.py"))
reuse = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reuse)

# Rebuilt with --wakeup-timing from the same source as the retained module (359272f).
DIAGNOSTIC_SHA256 = "b1de08d7d838001026c43dc5dd4418d9673aa00edc4d8f47acfc569b266f5ab8"
LANES = (("retained", "off"), ("retained", "spans"), ("diagnostic", "spans"), ("diagnostic", "joined"))


QUEUE_LANES = (("retained", "spans"), ("rebuilt", "spans"), ("diagnostic", "spans"), ("diagnostic", "joined"))
QUEUE_PINS = {
    "rebuilt": "b8c44b2bebde817ae3025cf4bca654e47c5cdeec57ccb4c6e0c770aeab5416c4",
    "diagnostic": "03b09074c9167daa741a8e15bf57709711b8b1b546751f2e485fabe799c9795d",
}
QUEUE_PHASES = ("through_enqueue", "delivery", "callback")


def logger(joined):
    config = reuse.completion_logger(body_end=True)
    if joined:
        source = config["typed_config"]["log_format"]["text_format_source"]
        source["inline_string"] = (source["inline_string"].rstrip("\n")
                                   + " %FILTER_STATE(wasm.veilguard.bench.response_sample:PLAIN)%\n")
    return config


def release_sample(raw, queue_timing):
    parts = raw.split(b" ")
    if len(parts) < 3 or parts[2] not in (b"tick", b"queue"):
        raise ValueError("Invalid response release source")
    evaluate, wait, source, *phases = parts
    expected = len(QUEUE_PHASES) if queue_timing and source == b"queue" else 0
    if len(phases) != expected or not all(re.fullmatch(rb"[0-9]{1,8}", f) for f in (evaluate, wait, *phases)):
        raise ValueError("Invalid response release sample")
    times = tuple(map(int, phases))
    if times and sum(times) != int(wait):
        raise ValueError("Queue callback durations do not reconcile")
    return int(evaluate), int(wait), source, *times


def callback_totals(group):
    by_source = {}
    for source in (b"queue", b"tick"):
        selected = [r for r in group if r[3] == source]
        sums = {"streams": len(selected), "approval_wait_us": sum(r[2] for r in selected),
                "post_receipt_us": sum(max(0, r[0]) for r in selected)}
        if source == b"queue":
            sums.update({key + "_us": sum(r[i] for r in selected) for i, key in enumerate(QUEUE_PHASES, 4)})
        by_source[source.decode()] = sums
    return by_source


def stream_stats(data, expected, *, joined, queue_timing=False):
    lines = data.splitlines()
    if not expected or len(lines) != expected:
        raise ValueError("Incomplete response release batch")
    rows = []
    for line in lines:
        sample = ()
        if joined:
            parts = line.split(b" ", 6)
            if len(parts) != 7:
                raise ValueError("Missing completion or release timing")
            line = b" ".join(parts[:6])
            sample = release_sample(parts[6], queue_timing)
        spans = reuse.completion_row(line, body_end=True)
        rows.append((spans[-1], *sample))

    def p95(values):
        return sorted(values)[max(1, len(values) * 95 // 100) - 1]

    threshold = p95([max(0, row[0]) for row in rows])
    result = {"post_receipt_p95_us": threshold}
    for name, group in (("all", rows), ("at_or_above_post_receipt_p95", [r for r in rows if max(0, r[0]) >= threshold])):
        stats = {"streams": len(group), "upstream_complete_first": sum(r[0] > 0 for r in group)}
        fields = {"post_receipt": [max(0, r[0]) for r in group]}
        if joined:
            fields.update(response_evaluate=[r[1] for r in group], approval_wait=[r[2] for r in group])
            stats["release_source"] = {s.decode(): sum(r[3] == s for r in group) for s in (b"tick", b"queue")}
            if queue_timing:
                stats["by_source"] = callback_totals(group)
        for field, values in fields.items():
            stats[field] = {"sum_us": sum(values), "p95_us": p95(values)}
        result[name] = stats
    return result


def wait_for_fixture_clock(lab):
    # OpenSSL issues on the client host. Envoy validates on the Docker VM's clock.
    issued_by = int(time.time())
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if int(lab.docker("exec", lab.name + "-fixture", "date", "+%s")) > issued_by:
            return
        time.sleep(0.25)
    raise RuntimeError("Docker clock did not pass synthetic certificate issuance")


def run(retained, diagnostic, queue_control=None, *, worker_comparison=False, scheduled_rate=550):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    if scheduled_rate < 1:
        raise ValueError("Scheduled rate must be a positive number of requests per second")
    evidence = reuse.host.ROOT / "tests/host"
    pin = json.loads((evidence / "throttle-phases.json").read_bytes())
    modules = {"retained": retained, "diagnostic": diagnostic}
    lanes = LANES
    pins = {"retained": pin["wasm_sha256"], "diagnostic": DIAGNOSTIC_SHA256}
    study = "response-release"
    if queue_control is not None:
        modules["rebuilt"] = queue_control
        pins.update(QUEUE_PINS)
        lanes = QUEUE_LANES
        study = "queue-callback"
    configurations = [(build, mode, 2) for build, mode in lanes]
    counts = [2]
    if worker_comparison:
        if queue_control is not None:
            raise ValueError("Select one comparison")
        pins["diagnostic"] = QUEUE_PINS["diagnostic"]
        study = "queue-workers"
        counts = [1, 2]
        configurations = [(build, mode, n) for build, mode in (("retained", "off"), ("diagnostic", "joined")) for n in counts]
    digests = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in modules.items()}
    assert digests == pins, "Unexpected Wasm digest"
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        lab = reuse.host.Lab(pin["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            wait_for_fixture_clock(lab)
            if index < 0:
                for module in modules.values():
                    for n in counts:
                        reuse.verify(lab, module, workers=n)
                        reuse.verify_body_order(lab, module, workers=n)
                print("All builds passed enforcement and final-byte preflights.", file=sys.stderr, flush=True)
                continue
            block = []
            for shift in (0, 1, 3, 2):
                build, mode, workers = configurations[(index + shift) % len(configurations)]
                print(f"Round {index + 1}, {build}, {mode}, {workers} worker(s)", file=sys.stderr, flush=True)
                observed = mode != "off"
                joined = mode == "joined"
                summarize = partial(stream_stats, joined=joined, queue_timing=queue_control is not None or worker_comparison)
                collect = partial(reuse.collect_stream_stats, summarize=summarize) if observed else reuse.connection_counts
                result = reuse.worker.measure(lab, modules[build], "retained", False, collect=collect,
                                              access_log=logger(joined) if observed else None, throttling=True,
                                              scheduled_rate=scheduled_rate, attribute_delay=True, workers=workers)
                assert all(result[key] == reuse.profile.WARMUP + reuse.profile.COUNT for key in
                           ("upstream_connections", "upstream_requests", "downstream_connections", "downstream_requests"))
                if worker_comparison:
                    result["workers"] = workers
                block.append(dict(build=build, observation=mode, **result))
            rounds.append(block)
        except Exception:
            (lab.temp / "response-release-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Response release study failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
    return {"format": f"veilguard.phase2.{study}/1", "synthetic_only": True, "envoy_image": pin["envoy_image"],
            "wasm_sha256": digests, "workers": counts if worker_comparison else 2, "clients": 4, "protocol": "HTTP/1.1", "mtls": True,
            "connection_mode": "fresh", "scheduled_requests_per_second": scheduled_rate,
            "cpu_quota_us": 100000, "cpu_period_us": 100000, "memory_limit_mib": 128,
            "input_bytes": reuse.profile.SIZE, "warmup_per_proxy": reuse.profile.WARMUP,
            "timed_per_proxy": reuse.profile.COUNT, "round_idle_seconds": 20, "rounds": rounds}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True)
    parser.add_argument("--diagnostic", type=Path, required=True)
    parser.add_argument("--rate", type=int, default=550, help="Scheduled requests per second across all clients (default: 550)")
    study = parser.add_mutually_exclusive_group()
    study.add_argument("--worker-comparison", action="store_true", help="Compare one and two workers on the same one-CPU quota")
    study.add_argument("--queue-control", type=Path, help="Run the callback study with a source-matched uninstrumented control")
    args = parser.parse_args()
    print(json.dumps(run(args.retained, args.diagnostic, args.queue_control, worker_comparison=args.worker_comparison,
                         scheduled_rate=args.rate), indent=2))
