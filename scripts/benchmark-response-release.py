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


def logger(joined):
    config = reuse.completion_logger(body_end=True)
    if joined:
        source = config["typed_config"]["log_format"]["text_format_source"]
        source["inline_string"] = (source["inline_string"].rstrip("\n")
                                   + " %FILTER_STATE(wasm.veilguard.bench.response_sample:PLAIN)%\n")
    return config


def stream_stats(data, expected, *, joined):
    lines = data.splitlines()
    if not expected or len(lines) != expected:
        raise ValueError("Incomplete response release batch")
    rows = []
    for line in lines:
        sample = ()
        if joined:
            parts = line.rsplit(b" ", 3)
            if (len(parts) != 4 or parts[3] not in (b"tick", b"queue")
                    or not all(re.fullmatch(rb"[0-9]{1,8}", field) for field in parts[1:3])):
                raise ValueError("Invalid response release sample")
            line, evaluate, wait, source = parts
            sample = (int(evaluate), int(wait), source)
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
        for field, values in fields.items():
            stats[field] = {"sum_us": sum(values), "p95_us": p95(values)}
        result[name] = stats
    return result


def run(retained, diagnostic):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    evidence = reuse.host.ROOT / "tests/host"
    pin = json.loads((evidence / "throttle-phases.json").read_bytes())
    modules = {"retained": retained, "diagnostic": diagnostic}
    digests = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in modules.items()}
    assert digests == {"retained": pin["wasm_sha256"], "diagnostic": DIAGNOSTIC_SHA256}
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        lab = reuse.host.Lab(pin["envoy_image"])
        try:
            lab.start()
            lab.certificates()
            if index < 0:
                for module in modules.values():
                    reuse.verify(lab, module)
                    reuse.verify_body_order(lab, module)
                print("Both builds passed enforcement and final-byte preflights.", file=sys.stderr, flush=True)
                continue
            block = []
            for shift in (0, 1, 3, 2):
                build, mode = LANES[(index + shift) % len(LANES)]
                print(f"Round {index + 1}, {build}, {mode}", file=sys.stderr, flush=True)
                observed = mode != "off"
                joined = mode == "joined"
                collect = (partial(reuse.collect_stream_stats, summarize=partial(stream_stats, joined=joined))
                           if observed else reuse.connection_counts)
                result = reuse.worker.measure(lab, modules[build], "retained", False, collect=collect,
                                              access_log=logger(joined) if observed else None, throttling=True,
                                              scheduled_rate=550, attribute_delay=True)
                assert all(result[key] == reuse.profile.WARMUP + reuse.profile.COUNT for key in
                           ("upstream_connections", "upstream_requests", "downstream_connections", "downstream_requests"))
                block.append(dict(build=build, observation=mode, **result))
            rounds.append(block)
        except Exception:
            (lab.temp / "response-release-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Response release study failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
    return {"format": "veilguard.phase2.response-release/1", "synthetic_only": True, "envoy_image": pin["envoy_image"],
            "wasm_sha256": digests, "workers": 2, "clients": 4, "protocol": "HTTP/1.1", "mtls": True,
            "connection_mode": "fresh", "scheduled_requests_per_second": 550,
            "cpu_quota_us": 100000, "cpu_period_us": 100000, "memory_limit_mib": 128,
            "input_bytes": reuse.profile.SIZE, "warmup_per_proxy": reuse.profile.WARMUP,
            "timed_per_proxy": reuse.profile.COUNT, "round_idle_seconds": 20, "rounds": rounds}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True)
    parser.add_argument("--diagnostic", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.retained, args.diagnostic), indent=2))
