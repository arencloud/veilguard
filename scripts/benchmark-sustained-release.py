#!/usr/bin/env python3
"""Score ordinary sustained router/filter pairs and independently observe queue releases."""

import argparse
from functools import partial
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import traceback

spec = importlib.util.spec_from_file_location("release", Path(__file__).with_name("benchmark-response-release.py"))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
reuse = release.reuse


def round_order(index):
    # Cross block order and the direction of each pair over eight rounds.
    scored = ("retained", "router") if index & 2 else ("router", "retained")
    observed = ("diagnostic", "reference_router") if index & 4 else ("reference_router", "diagnostic")
    return observed + scored if index & 1 else scored + observed


def trial_order(index):
    lanes = ("router", "retained", "source_control", "trial")
    return tuple(lanes[(index + shift) % 4] for shift in (0, 1, 3, 2))


def repeat_order(index):
    # All six permutations, with adjacent rounds in reverse execution order.
    lanes = ("router", "retained_a", "retained_b")
    rotation = index // 2 % 3
    order = lanes[rotation:] + lanes[:rotation]
    return order[::-1] if index % 2 else order


def double_control_order(index):
    lanes = ("router_a", "retained_a", "router_b", "retained_b")
    rotation = (0, 1, 2, 3, 3, 2, 1, 0)[index]
    return tuple(lanes[(rotation + offset) % 4] for offset in (0, 1, 3, 2))


def quota_order(index):
    # Each condition occupies each position once and
    # immediately follows every other condition once across the six rounds.
    lanes = [(lane, period) for period in (100000, 10000) for lane in ("router", "retained", "diagnostic")]
    return [lanes[(index + shift) % 6] for shift in (0, 1, 5, 2, 4, 3)]


def load_wire_checks():
    spec = importlib.util.spec_from_file_location("wire", Path(__file__).with_name("test-policy-host.py"))
    wire = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wire)
    return wire


def collect_events(lab, port, *, wire, exchanges, filter_enabled, span_groups=None, request_receipt=False, upstream_connect=False):
    if span_groups is None:
        counts = reuse.connection_counts(lab, port)
    else:
        join = partial(reuse.join_client_spans, groups=span_groups, request_receipt=request_receipt, upstream_connect=upstream_connect)
        counts = reuse.collect_stream_stats(lab, port, join)
    n = exchanges if filter_enabled else 0
    expected = [wire.expected_event(side, "fields_removed") for side in ("request", "response")] * n
    # Four concurrent clients can interleave the records from different streams.
    # Check every byte and multiplicity after both the CPU and client snapshots.
    wire.assert_events(lab, port, expected, unordered=True)
    return dict(counts, success_events={"request": n, "response": n})


def verify_decoder(lab, module, wire):
    from fixture import decoder_messages

    port = reuse.phase2.start_proxy(lab, module, "phase2", 8192, reuse.phase2.removal_policy())
    context = lab.tls_client("client")
    events = []
    for case in ("escaped_value", "escaped_keys"):
        original, edited = decoder_messages(case)
        assert len(original) == 8192
        status, _, body = reuse.host.request(port, "/bench-edited?" + case, body=original, tls_context=context)
        assert status == 200 and body == edited, "Escaped request or response bytes changed"
        events.extend(wire.expected_event(side, "fields_removed") for side in ("request", "response"))
    before = lab.received()
    for body, reason in [
        (br'{"fixture":{"x":1,"\u0078":2}}', "inspection_rejected"),
        (br'{"fixture":{"\u0078":1,"x":2}}', "inspection_rejected"),
        (br'{"f\u0069xture":{"sample\u0040example.invalid":true}}', "detector_match"),
    ]:
        result = reuse.host.request(port, "/bench-edited?8192", body=body, tls_context=context)
        reuse.host.denied(result)
        assert result[0] == 403 and lab.received() == before
        events.append(wire.expected_event("request", reason))
    wire.assert_events(lab, port, events)


def measure_scope_reads(lab, control, trial):
    spec = importlib.util.spec_from_file_location("calls", Path(__file__).with_name("benchmark-hostcalls.py"))
    calls = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(calls)
    siblings = {
        "control": (control.with_name("veilguard-hostcalls.wasm"),
                    "9f40cd5ce0dd263cedb85d44916059fcebf48994f87d68a581107f5854e63a9f"),
        "trial": (trial.with_name("veilguard-scope-snapshot-hostcalls.wasm"),
                  "c5a2ad4652ef2032d6202620bc0202c7a6b6ff9ec27726147cc6cd0faa5b8043"),
    }
    observations = {}
    for lane, (module, digest) in siblings.items():
        assert hashlib.sha256(module.read_bytes()).hexdigest() == digest, "Unexpected diagnostic module"
        run = reuse.worker.measure(lab, module, "retained", False, handshake_mode="full",
                                   collect=partial(calls.collect, approval=True))
        observations[lane] = {"wasm_sha256": digest, "exchanges": calls.EXCHANGES,
                              "header_identity_reads": run["hostcalls"]["header_identity_read"]["calls"]}
    return observations


SNAPSHOT_PINS = {
    "scope-snapshot": ("cce9edac6f52c443e5397345bade6aeada10187cfefc9b93d2b208a91340d5db",
                       "9fc0477309fe91d2916bf6e3a2c8f9a17b3a49fe9dceb6ffb70d9c4adeebe779"),
    "single-pass": ("f19c666c1a6a64479934422d3fd796a8ada89336c29647981f26a2bd0bd73d0e",
                    "38c535748045aced2c8c5a07b69a1d5f4e3960e60e9098a333a68758b3c246f6"),
}

RETAINED_TRIAL_PINS = {
    "readback-words": "16f12b51e91601c6bd70803b06e3d1596c3fdd170148043e1911c8eacbc51f35",
    "lto": "ab7483eb7cf1d1a9f8305a08b9158e55a2d5f48a536ce9cc530b082f6341962e",
    "opt-size": "c99cea824cb0460b9ed20793d0c909f77a907ac6eec7d3ad60864cfc5cd0c69f",
}

TRIAL_PINS = {
    "success-events": {
        "source_control": "176ccc283c39b31d72c6d1118df3842b27c4a7280d4dcd6c534f8147d8277cd9",
        "trial": "46bbd9247e9b8981c8c29c07abfc09a6f72db3d95e30b01e1bd3f5b1b0008eec",
    },
    "rule-reuse": {
        "source_control": "971e474f7d916e3f8743c851ff9a4addb6ee11d7bda105960bec4078e73b6312",
        "trial": "17091bc391968babd129bf9e3e267b85891277749d83f64f6597c04ba951b7fe",
    },
    "borrowed-strings": {
        "source_control": "4f586c6de439da2754c2a2b527be3965a63ef864a8573c396fd10853c8ff9d81",
        "trial": "2f3603abc0bedbfed7f4af70f6eb517177bd6604086cc91871377e6351cf2490",
    },
}


def linux_idle_ticks():
    from linux_window_cpu import cpu_ticks

    _, idle, total = cpu_ticks()
    return idle, total


def linux_runner_info(kind, fixture_image):
    if platform.system() != "Linux" or platform.machine() not in ("aarch64", "arm64"):
        raise ValueError("Arm64 Linux is required for this comparison")
    # Ensure client and engine use the same kernel. Never emit the boot identifier.
    boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    engine_id = subprocess.check_output(["docker", "run", "--rm", "--network", "none", fixture_image,
                                         "cat", "/proc/sys/kernel/random/boot_id"], text=True).strip()
    arch = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Architecture}}", fixture_image],
                                   text=True).strip()
    if not boot_id or engine_id != boot_id or arch != "arm64":
        raise ValueError("Expected a local arm64 engine and fixture")
    cpu_lines = Path("/proc/stat").read_text().splitlines()
    cpus = sum(line.startswith("cpu") and line[3:4].isdigit() for line in cpu_lines)
    return dict(kind=kind, os="linux", arch="arm64", logical_cpus=cpus, pre_round_idle_percent=[])


def run(retained, diagnostic=None, *, trial=None, source_control=None, study="success-events", quota_comparison=False,
        linux_runner=None, window_cpu=False, component_cpu=False, bounded_proxy_log=False, per_worker=False,
        worker_connections=False, scored_workers=False, tail_phases=False, http_tail_phases=False, header_spans=False,
        request_receipt=False, upstream_connect=False):
    request_receipt = request_receipt or upstream_connect
    header_spans = header_spans or request_receipt
    http_tail_phases = http_tail_phases or header_spans
    tail_phases = tail_phases or http_tail_phases
    worker_connections = worker_connections or scored_workers
    per_worker = per_worker or worker_connections
    window_cpu = window_cpu or component_cpu or scored_workers
    if tail_phases and (study != "release-controls" or not linux_runner or window_cpu or per_worker):
        raise ValueError("Tail phases require duplicate Linux controls with ordinary worker counters")
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    if quota_comparison and (diagnostic is None or trial is not None):
        raise ValueError("Quota comparison requires the retained and diagnostic modules")
    pin = json.loads((reuse.host.ROOT / "tests/host/queue-workers-450.json").read_bytes())
    windows = 4 if study == "release-windows" else 1
    exchanges = reuse.profile.WARMUP + windows * reuse.profile.COUNT
    double_control = study in ("release-controls", "release-windows")
    if per_worker and not double_control:
        raise ValueError("Individual batch counters require duplicate release controls")
    repeat = double_control or study == "repeatability"
    if trial is None and not repeat:
        modules = {"retained": retained, "diagnostic": diagnostic}
        pins = pin["wasm_sha256"]
        study = "queue-quota" if quota_comparison else "sustained-release"
        order = round_order
        summarize = partial(release.stream_stats, joined=True, queue_timing=True)
        collectors = {"diagnostic": partial(reuse.collect_stream_stats, summarize=summarize)}
    else:
        if repeat:
            order = double_control_order if double_control else repeat_order
            modules = {"retained_a": retained, "retained_b": retained}
            pins = {lane: pin["wasm_sha256"]["retained"] for lane in modules}
        else:
            order = trial_order
            retained_pin = pin["wasm_sha256"]["retained"]
            if study in SNAPSHOT_PINS:
                source_control = retained
                control_pin, trial_pin = SNAPSHOT_PINS[study]
                pins = {"retained": control_pin, "source_control": control_pin, "trial": trial_pin}
            elif study in RETAINED_TRIAL_PINS:
                source_control = retained
                pins = {"retained": retained_pin, "source_control": retained_pin,
                        "trial": RETAINED_TRIAL_PINS[study]}
            else:
                pins = {"retained": retained_pin, **TRIAL_PINS[study]}
            modules = {"retained": retained, "source_control": source_control, "trial": trial}
        wire = load_wire_checks()
        collectors = {lane: partial(collect_events, wire=wire, exchanges=exchanges, filter_enabled=lane in modules)
                      for lane in order(0)}
    digests = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in modules.items()}
    assert digests == pins, "Unexpected Wasm digest"
    full_handshake = repeat or study == "rule-reuse" or study in RETAINED_TRIAL_PINS or study in SNAPSHOT_PINS
    diagnostics = {}
    if per_worker:
        diagnostics["per_worker_batch_counters"] = True
    if worker_connections:
        diagnostics["per_worker_connection_counts"] = True
    if scored_workers:
        diagnostics["per_worker_scored_counters"] = True
    if bounded_proxy_log:
        diagnostics.update(proxy_log_driver="json-file", fixture_image=reuse.host.FIXTURE_IMAGE)
    if window_cpu and not linux_runner:
        raise ValueError("Timed CPU measurement requires a Linux release-control runner")
    if linux_runner is not None:
        if study != "release-controls" or linux_runner not in ("vm", "physical"):
            raise ValueError("Select the duplicate-control study and Linux runner type")
        diagnostics["runner"] = linux_runner_info(linux_runner, reuse.host.FIXTURE_IMAGE)
        if window_cpu:
            diagnostics["runner"]["clock_ticks_per_second"] = os.sysconf("SC_CLK_TCK")
    rounds = []
    (reuse.host.ROOT / "tmp").mkdir(exist_ok=True)
    round_count = 12 if study == "repeatability" else (6 if quota_comparison else 8)
    for index in range(-1, round_count):
        if index >= 0:
            if linux_runner:
                idle, total = linux_idle_ticks()
            time.sleep(20)
            if linux_runner:
                end_idle, end_total = linux_idle_ticks()
                if not 0 <= end_idle - idle <= end_total - total or end_total == total:
                    raise ValueError("Invalid Linux idle interval")
                diagnostics["runner"]["pre_round_idle_percent"].append(round(100 * (end_idle - idle) / (end_total - total), 2))
        lab = reuse.host.Lab(pin["envoy_image"], bounded_proxy_log=bounded_proxy_log)
        try:
            lab.start(bench_handling=full_handshake)
            lab.certificates()
            if index < 0:
                for module in dict.fromkeys(modules.values()):
                    for period in ((100000, 10000) if quota_comparison else (None,)):
                        reuse.verify(lab, module, cpu_period_us=period)
                        reuse.verify_body_order(lab, module, cpu_period_us=period)
                    if full_handshake or study == "borrowed-strings":
                        verify_decoder(lab, module, wire)
                if study == "scope-snapshot":
                    diagnostics["diagnostic_reads"] = measure_scope_reads(lab, retained, trial)
                print("Filter builds passed enforcement and final-byte preflights.", file=sys.stderr, flush=True)
                continue
            block = []
            runs = quota_order(index) if quota_comparison else [(lane, None) for lane in order(index)]
            for lane, period in runs:
                if block and full_handshake:
                    lab.start_fixture(bench_handling=True)
                label = f"{lane}, {period // 1000} ms" if quota_comparison else lane
                print(f"Round {index + 1}, {label}", file=sys.stderr, flush=True)
                observe = lane == "diagnostic"
                profile = "router" if lane in ("router", "reference_router", "router_a", "router_b") else "retained"
                span_groups = None
                collect = collectors.get(lane, reuse.connection_counts)
                access_log = release.logger(True) if observe else None
                if header_spans and lane.endswith("_b"):
                    span_groups = {}
                    collect = partial(collect, span_groups=span_groups, request_receipt=request_receipt, upstream_connect=upstream_connect)
                    access_log = reuse.completion_logger(body_end=True, lab_slots=True, request_receipt=request_receipt,
                                                       upstream_connect=upstream_connect)
                result = reuse.worker.measure(
                    lab, modules.get(lane, retained), profile, False, workers=2, throttling=True,
                    scheduler_wait=double_control, windows=windows, window_cpu=window_cpu, component_cpu=component_cpu,
                    tail_phases=tail_phases and lane.endswith("_b"), split_http=http_tail_phases and lane.endswith("_b"),
                    per_worker=per_worker, worker_connections=worker_connections, scored_workers=scored_workers,
                    collect=collect, access_log=access_log, span_groups=span_groups,
                    cpu_period_us=period, handshake_mode="full" if full_handshake else None,
                )
                assert all(result[key] == exchanges for key in
                           ("upstream_connections", "upstream_requests", "downstream_connections", "downstream_requests"))
                if quota_comparison:
                    result["cpu_period_us"] = period
                block.append(dict(profile=lane, **result))
            rounds.append(block)
        except Exception:
            (lab.temp / "sustained-release-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Sustained release benchmark failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
    cpu = ({"release_period_us": 100000, "cpu_periods_us": [100000, 10000], "cpu_limit_cores": 1}
           if quota_comparison else {"cpu_quota_us": 100000, "cpu_period_us": 100000})
    schema = "linux-window-cpu" if window_cpu else study
    if tail_phases:
        schema = "client-http-tail-phases" if http_tail_phases else "client-tail-phases"
    if header_spans:
        schema = "request-receipt" if request_receipt else "client-header-spans"
    if upstream_connect:
        schema = "upstream-connect"
    if component_cpu:
        schema = "linux-component-cpu"
    return {"format": f"veilguard.phase2.{schema}/1", "synthetic_only": True, "envoy_image": pin["envoy_image"],
            "wasm_sha256": digests, "workers": 2, "clients": 4, "protocol": "HTTP/1.1", "mtls": True,
            **({"tls_version": "TLSv1.3", "handshake_mode": "full", "fixture_mode": "per_connection"} if full_handshake else {}),
            **({"lto": {"retained": "thin", "source_control": "thin", "trial": "fat"}} if study == "lto" else {}),
            **({"opt_level": {"retained": "3", "source_control": "3", "trial": "s"}} if study == "opt-size" else {}),
            **diagnostics, "connection_mode": "fresh", "load": "sustained", **cpu,
            "memory_limit_mib": 128, "input_bytes": reuse.profile.SIZE, "warmup_per_proxy": reuse.profile.WARMUP,
            "timed_per_proxy": windows * reuse.profile.COUNT,
            **({"window_count": windows, "timed_per_window": reuse.profile.COUNT} if windows > 1 else {}), "round_idle_seconds": 20, "target_added_p95_ms": 2, "rounds": rounds}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True)
    experiment = parser.add_mutually_exclusive_group(required=True)
    experiment.add_argument("--diagnostic", type=Path)
    experiment.add_argument("--event-trial", type=Path)
    experiment.add_argument("--decoder-trial", type=Path)
    experiment.add_argument("--rule-trial", type=Path)
    experiment.add_argument("--single-pass", type=Path, help="Compare one header pass with two runs of the two-pass control")
    experiment.add_argument("--scope-trial", type=Path, help="Compare snapshot admission with two runs of the ordinary same-source build")
    experiment.add_argument("--readback-words", type=Path, help="Compare exact word-wise body readback with two release controls")
    experiment.add_argument("--opt-size", type=Path, help="Compare size optimization with two runs of the retained build")
    experiment.add_argument("--fat-lto", type=Path, help="Compare fat LTO with two runs of the retained thin-LTO file")
    experiment.add_argument("--four-windows", action="store_true", help="Run four timed windows after one warmup on each duplicate proxy")
    experiment.add_argument("--repeat-both", action="store_true", help="Run duplicate routers and retained modules with worker scheduler counters")
    experiment.add_argument("--repeat-retained", action="store_true", help="Run the same retained module twice per router")
    parser.add_argument("--window-cpu", action="store_true", help="Measure guest and worker CPU during scored Linux release windows")
    parser.add_argument("--component-cpu", action="store_true", help="Measure guest, worker, client and fixture CPU during scored Linux release windows")
    parser.add_argument("--bounded-proxy-log", action="store_true", help="Use one 4 MiB json-file log per proxy, including preflight proxies")
    parser.add_argument("--per-worker", action="store_true", help="Keep each Envoy worker's CPU and runnable-wait deltas from the whole-batch snapshots")
    parser.add_argument("--worker-connections", action="store_true", help="Include per-worker batch deltas and count downstream connections on each worker")
    phases = parser.add_mutually_exclusive_group()
    phases.add_argument("--upstream-connect", action="store_true", help="Measure the overlap of upstream TCP setup with the post-receipt forwarding interval")
    phases.add_argument("--request-receipt", action="store_true", help="Split the joined Envoy time before forwarding at receipt of the final downstream request byte")
    phases.add_argument("--header-spans", action="store_true", help="Match timed client exchanges to Envoy forwarding and response intervals")
    phases.add_argument("--http-tail-phases", action="store_true", help="Split the instrumented post-handshake HTTP interval at request write and response headers")
    phases.add_argument("--tail-phases", action="store_true", help="Compare ordinary timing (A) with TCP/TLS/HTTP timing (B) over the slowest scored exchanges")
    parser.add_argument("--scored-workers", action="store_true", help="Count connections, CPU and runnable wait per worker for the timed exchanges and the entire batch")
    parser.add_argument("--linux-runner", choices=("vm", "physical"), help="Record arm64 Linux environment and pre-round idle CPU with --repeat-both")
    parser.add_argument("--quota-comparison", action="store_true", help="Compare queue delivery at 100 and 10 ms quota periods")
    parser.add_argument("--source-control", type=Path, help="Ordinary module built at the trial revision")
    args = parser.parse_args()
    if (args.tail_phases or args.http_tail_phases or args.header_spans or args.request_receipt or args.upstream_connect) and (
            not args.repeat_both or not args.linux_runner or args.window_cpu or args.component_cpu
            or args.per_worker or args.worker_connections or args.scored_workers):
        parser.error("Client tail phase timing requires --repeat-both and --linux-runner with ordinary worker counters")
    if (args.per_worker or args.worker_connections) and not (args.repeat_both or args.four_windows):
        parser.error("Individual worker reporting requires --repeat-both or --four-windows")
    if (args.window_cpu or args.component_cpu or args.scored_workers) and not args.linux_runner:
        parser.error("Scored-window CPU measurement requires --repeat-both and --linux-runner")
    if args.linux_runner and not args.repeat_both:
        parser.error("--linux-runner requires --repeat-both")
    if args.quota_comparison and not args.diagnostic:
        parser.error("--quota-comparison requires --diagnostic")
    trial = args.event_trial or args.decoder_trial or args.rule_trial
    if trial is not None and args.source_control is None:
        parser.error("Supply --source-control with the selected trial module")
    if trial is None and args.source_control is not None:
        parser.error("--source-control applies only to --event-trial, --decoder-trial and --rule-trial")
    study = "borrowed-strings" if args.decoder_trial else "success-events"
    if args.single_pass:
        trial = args.single_pass
        study = "single-pass"
    elif args.scope_trial:
        trial = args.scope_trial
        study = "scope-snapshot"
    elif args.readback_words:
        trial = args.readback_words
        study = "readback-words"
    elif args.opt_size:
        trial = args.opt_size
        study = "opt-size"
    elif args.fat_lto:
        trial = args.fat_lto
        study = "lto"
    elif args.rule_trial:
        study = "rule-reuse"
    elif args.four_windows:
        study = "release-windows"
    elif args.repeat_both:
        study = "release-controls"
    elif args.repeat_retained:
        study = "repeatability"
    print(json.dumps(run(args.retained, args.diagnostic, trial=trial, source_control=args.source_control,
                         study=study, quota_comparison=args.quota_comparison, linux_runner=args.linux_runner,
                         window_cpu=args.window_cpu, component_cpu=args.component_cpu,
                         bounded_proxy_log=args.bounded_proxy_log, per_worker=args.per_worker,
                         worker_connections=args.worker_connections, scored_workers=args.scored_workers, tail_phases=args.tail_phases,
                         http_tail_phases=args.http_tail_phases, header_spans=args.header_spans,
                         request_receipt=args.request_receipt, upstream_connect=args.upstream_connect), indent=2))
