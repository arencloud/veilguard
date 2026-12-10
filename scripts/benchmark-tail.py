#!/usr/bin/env python3
"""Attribute the slowest synthetic 8 KiB exchanges on the local pinned Envoy host."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import importlib.util
import json
from pathlib import Path
import re
import statistics
import sys
import time
import traceback

PROFILES = ("router", "qualified", "fast_poll", "wakeup")
STAGES = (
    "tcp",
    "tls",
    "request_evaluate",
    "request_wait",
    "before_upstream_other",
    "upstream_to_headers",
    "response_evaluate",
    "response_wait",
    "body_and_close",
    "remaining",
)
HEADER = "x-veilguard-lab-"


def observer(paired):
    # This downstream-most local filter runs after the response holder. Only
    # closed timing fields are formatted. No IDs are needed to join samples.
    fields = {
        "before": "%COMMON_DURATION(DS_RX_BEG:US_TX_BEG:us)%",
        "upstream": "%COMMON_DURATION(US_TX_BEG:US_RX_BEG:us)%",
    }
    if paired:
        for direction in ("request", "response"):
            fields[direction] = (
                f"%FILTER_STATE(wasm.veilguard.bench.{direction}_sample:PLAIN)%"
            )
    return header_observer(fields)


def header_observer(fields):
    mutations = [
        {
            "append": {
                "header": {"key": HEADER + key, "value": value},
                "append_action": "OVERWRITE_IF_EXISTS_OR_ADD",
            }
        }
        for key, value in fields.items()
    ]
    return {
        "name": "envoy.filters.http.header_mutation",
        "typed_config": {
            "@type": "type.googleapis.com/envoy.extensions.filters.http.header_mutation.v3.HeaderMutation",
            "mutations": {"response_mutations": mutations},
        },
    }


def read_us(headers, field):
    values = headers.get_all(HEADER + field, [])
    if len(values) != 1 or not re.fullmatch(r"[0-9]{1,8}", values[0]):
        raise ValueError("Missing or invalid synthetic timing")
    return int(values[0])


def upstream_timings(headers):
    return read_us(headers, "before"), read_us(headers, "upstream")


def stages(headers, paired):
    result = {"upstream_to_headers": read_us(headers, "upstream")}
    before = read_us(headers, "before")
    for direction in ("request", "response"):
        values = headers.get_all(HEADER + direction, [])
        if paired:
            if len(values) != 1:
                raise ValueError("Missing or duplicate holder timing field")
            match = re.fullmatch(r"([0-9]{1,8}) ([0-9]{1,8}) (tick|queue)", values[0])
            if not match:
                raise ValueError("Invalid holder timing field")
            evaluate, wait, source = match.groups()
        else:
            assert not values
            evaluate, wait, source = 0, 0, "router"
        result[direction + "_evaluate"] = int(evaluate)
        result[direction + "_wait"] = int(wait)
        result[direction + "_source"] = source
    result["before_upstream_other"] = (
        before - result["request_evaluate"] - result["request_wait"]
    )
    return result


def client_exchange(port, context, path, original, expected, *, boundaries=None, http_boundaries=None, lab_slot=None, verify_handshake=False):
    # HTTPConnection.connect supplies the same TCP setup (including TCP_NODELAY)
    # as HTTPSConnection. Time its verified TLS wrap separately.
    start = time.perf_counter_ns()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        conn.connect()
        connected = time.perf_counter_ns()
        conn.sock = context.wrap_socket(conn.sock, server_hostname=conn.host)
        secured = time.perf_counter_ns()
        if not verify_handshake:
            assert not conn.sock.session_reused
        request_headers = {"Content-Type": "application/json"}
        if lab_slot is not None:
            request_headers["x-veilguard-lab-slot"] = str(lab_slot)
        conn.request("POST", path, body=original, headers=request_headers)
        if http_boundaries is not None:
            written = time.perf_counter_ns()
        response = conn.getresponse()
        headers_read = time.perf_counter_ns()
        body = response.read()
        if verify_handshake:
            context.finish()
    finally:
        conn.close()
    end = time.perf_counter_ns()
    assert response.status == 200 and body == expected
    if boundaries is not None:
        boundaries.append((start, connected, secured, end))
    if http_boundaries is not None:
        http_boundaries.append((start, connected, secured, written, headers_read, end))
    return response.headers, dict(
        total=(end - start) // 1000,
        tcp=(connected - start) // 1000,
        tls=(secured - connected) // 1000,
        body_and_close=(end - headers_read) // 1000,
    )


def exchange(port, context, path, original, expected, paired):
    headers, sample = client_exchange(port, context, path, original, expected)
    sample.update(stages(headers, paired))
    # All cross-clock terms are elapsed durations. Preserve signed residuals
    # rather than clipping clock or boundary discrepancies from the results.
    sample["remaining"] = sample["total"] - sum(sample[key] for key in STAGES[:-1])
    return sample


def cohort(samples):
    return {
        "n": len(samples),
        "mean_us": {
            key: round(statistics.mean(row[key] for row in samples), 1)
            for key in ("total", *STAGES)
        },
        "tick_releases": {
            side: sum(row[side + "_source"] == "tick" for row in samples)
            for side in ("request", "response")
        },
    }


def diagnose(port, contexts, path, original, expected, paired, *, warmup, count):
    def batch(index, count):
        return [
            exchange(port, contexts[index], path, original, expected, paired)
            for _ in range(count)
        ]

    clients = len(contexts)
    assert count % clients == 0 and warmup % clients == 0
    with ThreadPoolExecutor(max_workers=clients) as pool:
        list(pool.map(lambda i: batch(i, warmup // clients), range(clients)))
        groups = pool.map(lambda i: batch(i, count // clients), range(clients))
        samples = [row for group in groups for row in group]
    assert len(samples) == count
    return summarize(samples)


def summarize(samples):
    samples = sorted(samples, key=lambda row: row["total"])
    split = len(samples) * 95 // 100
    post_handshake = sorted(row["total"] - row["tcp"] - row["tls"] for row in samples)
    return {
        "samples": len(samples),
        "post_handshake_p95_us": post_handshake[split - 1],
        "p95_us": samples[split - 1]["total"],
        "slowest_5pct": cohort(samples[split:]),
        "other_95pct": cohort(samples[:split]),
        "negative_residuals": {
            stage: sum(row[stage] < 0 for row in samples)
            for stage in ("before_upstream_other", "remaining")
        },
    }


def alternating_p95(batch_fn, lanes, order):
    """Use the historical 16-request windows and p95 rank for both lanes."""
    samples = {profile: [] for profile in order}
    with ThreadPoolExecutor(max_workers=4) as pool:
        def block(profile):
            port, contexts, path, original, expected = lanes[profile]

            def batch(context):
                return batch_fn(port, context, path, original, expected, 4)

            return [value for part in pool.map(batch, contexts) for value in part]

        for profile in lanes:
            block(profile)
        for window in range(16):
            for profile in (order if window % 2 == 0 else reversed(order)):
                samples[profile].extend(block(profile))
    assert all(len(times) == 256 for times in samples.values())
    return {
        profile: round(sorted(times)[len(times) * 95 // 100 - 1], 3)
        for profile, times in samples.items()
    }


def interleaved(lab, holder):
    phase2 = holder.phase2
    policy = phase2.removal_policy()
    original, edited = phase2.benchmark_messages(holder.SIZE)
    rows = []
    for index in range(4):
        names = ("fast_poll", "wakeup") if index % 2 == 0 else ("wakeup", "fast_poll")
        for name in names:
            module = (
                phase2.host.ROOT
                / "dist"
                / ("veilguard-" + name.replace("_", "-") + ".wasm")
            )
            print(f"Interleaved round {index + 1} {name}", file=sys.stderr, flush=True)
            lanes = {}
            for profile in ("router", name):
                plain = profile == "router"
                port = phase2.start_proxy(
                    lab, module, "router" if plain else "phase2", holder.SIZE, policy
                )
                lanes[profile] = (
                    port,
                    [lab.tls_client("client") for _ in range(4)],
                    "/bench-plain?8192" if plain else "/bench-edited?8192",
                    original,
                    original if plain else edited,
                )
            order = ("router", name) if index % 2 == 0 else (name, "router")
            p95 = alternating_p95(phase2.benchmark.request_batch, lanes, order)
            rows.append(
                {
                    "round": index + 1,
                    "candidate": name,
                    "samples_each": holder.COUNT,
                    "p95_ms": p95,
                    "added_p95_ms": round(p95[name] - p95["router"], 3),
                }
            )
            for port, *_ in lanes.values():
                lab.docker("rm", "-f", lab.proxy_names[port])
                lab.containers.remove(lab.proxy_names[port])
    return rows


def run(lab, qualified, holder):
    phase2 = holder.phase2
    root = phase2.host.ROOT
    pin = json.loads((root / "tests/mesh/phase2-candidate.json").read_bytes())[
        "wasm_sha256"
    ]
    modules = {"qualified": qualified}
    for key in ("fast_poll", "wakeup", "timing", "fast_poll_timing", "wakeup_timing"):
        modules[key] = root / "dist" / ("veilguard-" + key.replace("_", "-") + ".wasm")
    hashes = {
        key: hashlib.sha256(path.read_bytes()).hexdigest()
        for key, path in modules.items()
    }
    assert hashes["qualified"] == pin and len(set(hashes.values())) == len(modules)
    policy = phase2.removal_policy()
    original, edited = phase2.benchmark_messages(holder.SIZE)
    rounds = []
    for index in range(len(PROFILES)):
        order = PROFILES[index:] + PROFILES[:index]
        result = {"score": {}, "diagnostic": {}}
        for mode, profiles in (("score", order), ("diagnostic", reversed(order))):
            for name in profiles:
                paired = name != "router"
                diagnostic = mode == "diagnostic"
                key = name if paired else "qualified"
                if diagnostic and paired:
                    key = "timing" if name == "qualified" else name + "_timing"
                print(f"Round {index + 1} {mode} {name}", file=sys.stderr, flush=True)
                port = phase2.start_proxy(
                    lab,
                    modules[key],
                    "phase2" if paired else "router",
                    holder.SIZE,
                    policy,
                    observer=observer(paired) if diagnostic else None,
                )
                contexts = [lab.tls_client("client") for _ in range(4)]
                args = (
                    port,
                    contexts,
                    "/bench-edited?8192" if paired else "/bench-plain?8192",
                    original,
                    edited if paired else original,
                )
                if diagnostic:
                    sample = diagnose(
                        *args, paired, warmup=holder.WARMUP, count=holder.COUNT
                    )
                else:
                    sample = phase2.benchmark.measure(*args)
                    assert sample["successful_requests"] == holder.COUNT
                result[mode][name] = sample
                lab.docker("rm", "-f", lab.proxy_names[port])
                lab.containers.remove(lab.proxy_names[port])
        rounds.append(result)
    return {
        "format": "veilguard.phase2.tail-benchmark/1",
        "envoy_image": lab.image,
        "wasm_sha256": hashes,
        "input_bytes": holder.SIZE,
        "clients": 4,
        "workers": 2,
        "proxy_cpus": 1,
        "memory_limit_mib": 128,
        "fresh_mtls": True,
        "warmup_per_run": holder.WARMUP,
        "samples_per_run": holder.COUNT,
        "rounds": rounds,
        "interleaved": interleaved(lab, holder),
    }


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Benchmark verification requires enabled assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qualified-module", required=True, type=Path)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location(
        "holder", Path(__file__).with_name("benchmark-holder.py")
    )
    holder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(holder)
    lab = holder.phase2.host.Lab(args.image)
    try:
        lab.start()
        lab.certificates()
        print(json.dumps(run(lab, args.qualified_module, holder), indent=2))
    except Exception:
        (lab.temp / "tail-benchmark-failure.log").write_text(traceback.format_exc())
        raise SystemExit("Benchmark failed; diagnostics retained privately.") from None
    finally:
        lab.close()
