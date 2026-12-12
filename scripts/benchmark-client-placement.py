#!/usr/bin/env python3
"""Compare duplicate routers or matched filter/router pairs with the client on either vCPU."""

import argparse
from contextlib import contextmanager, nullcontext
from functools import partial
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
import traceback

spec = importlib.util.spec_from_file_location("release", Path(__file__).with_name("benchmark-sustained-release.py"))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
reuse = release.reuse


@contextmanager
def pin_client(cpu):
    previous = os.sched_getaffinity(0)
    try:
        os.sched_setaffinity(0, {cpu})
        yield
    finally:
        os.sched_setaffinity(0, previous)


def check_fixture(lab, name, cpuset, mask):
    effective = lab.docker("exec", name, "cat", "/sys/fs/cgroup/cpuset.cpus.effective")
    pid = int(lab.docker("inspect", "--format", "{{.State.Pid}}", name))
    if effective != cpuset or os.sched_getaffinity(pid) != mask:
        raise ValueError("Unexpected fixture CPU placement")


def run(module, kind, *, matched=False, default_vs_shared=False):
    matched = matched or default_vs_shared
    if not __debug__:
        raise ValueError("Enable assertions for traffic and placement checks")
    pin = json.loads((reuse.host.ROOT / "tests/host/queue-workers-450.json").read_bytes())
    if hashlib.sha256(module.read_bytes()).hexdigest() != pin["wasm_sha256"]["retained"]:
        raise ValueError("Unexpected retained artifact for the router harness")
    runner = release.linux_runner_info(kind, reuse.host.FIXTURE_IMAGE)
    cpus = sorted(os.sched_getaffinity(0))
    if runner["logical_cpus"] != 2 or len(cpus) != 2:
        raise ValueError("This placement comparison requires two eligible vCPUs on a two-vCPU runner")
    proxy_cpu, fixture_cpu = cpus
    default_mask = frozenset(cpus)
    # The kernel uses the same canonical spelling for status and effective cpusets.
    default_cpuset = next(line.split()[1] for line in Path("/proc/self/status").read_text().splitlines()
                          if line.startswith("Cpus_allowed_list:"))
    runner["clock_ticks_per_second"] = os.sysconf("SC_CLK_TCK")
    (reuse.host.ROOT / "tmp").mkdir(exist_ok=True)
    if matched:
        comparison = "default" if default_vs_shared else "other"
        lanes = dict(router_a="shared_router", retained_a=f"{comparison}_router",
                     router_b="shared_retained", retained_b=f"{comparison}_retained")
        wire = release.load_wire_checks()
        lab = reuse.host.Lab(pin["envoy_image"], bounded_proxy_log=True)
        try:
            lab.start(bench_handling=True)
            lab.certificates()
            reuse.verify(lab, module)
            reuse.verify_body_order(lab, module)
            release.verify_decoder(lab, module, wire)
        except Exception:
            (lab.temp / "placement-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Placement preflight failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
        print("Retained filter passed enforcement and final-byte checks.", file=sys.stderr, flush=True)
    else:
        lanes = dict(router_a="shared_a", retained_a="other_a", router_b="shared_b", retained_b="other_b")
    rounds = []
    for index in range(8):
        idle, total = release.linux_idle_ticks()
        time.sleep(20)
        end_idle, end_total = release.linux_idle_ticks()
        if not 0 <= end_idle - idle <= end_total - total or end_total == total:
            raise ValueError("Invalid Linux idle interval")
        runner["pre_round_idle_percent"].append(round(100 * (end_idle - idle) / (end_total - total), 2))
        block = []
        lab = reuse.host.Lab(pin["envoy_image"], bounded_proxy_log=matched)
        try:
            lab.start(bench_handling=True)
            lab.certificates()
            for position in release.double_control_order(index):
                lane = lanes[position]
                if block:
                    lab.start_fixture(bench_handling=True)
                name = lab.name + "-fixture"
                inherited = lane.startswith("default_")
                if not inherited:
                    lab.docker("update", "--cpuset-cpus", str(fixture_cpu), name)
                fixture_set = default_cpuset if inherited else str(fixture_cpu)
                fixture_mask = default_mask if inherited else {fixture_cpu}
                check_fixture(lab, name, fixture_set, fixture_mask)
                cpu = proxy_cpu if lane.startswith("shared_") else fixture_cpu
                profile = "retained" if lane.endswith("_retained") else "router"
                collect = reuse.connection_counts
                if matched:
                    collect = partial(release.collect_events, wire=wire, exchanges=272, filter_enabled=profile == "retained")
                print(f"Round {index + 1}, {lane}", file=sys.stderr, flush=True)
                with nullcontext() if inherited else pin_client(cpu):
                    result = reuse.worker.measure(
                        lab, module, profile, False, cpuset=None if inherited else str(proxy_cpu),
                        expected_cpuset=default_cpuset if inherited else str(proxy_cpu),
                        client_cpu=default_mask if inherited else cpu, workers=2, scheduler_wait=True, throttling=True, handshake_mode="full",
                        component_cpu=True, collect=collect,
                    )
                check_fixture(lab, name, fixture_set, fixture_mask)
                if any(result[key] != 272 for key in ("upstream_connections", "upstream_requests",
                                                      "downstream_connections", "downstream_requests")):
                    raise ValueError("Incomplete placement traffic")
                block.append(dict(profile=lane, **result))
        except Exception:
            (lab.temp / "placement-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Placement benchmark failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
        rounds.append(block)
    study = (dict(format="veilguard.phase2.matched-placement/1", proxy="retained_and_router", proxy_log_driver="json-file",
                  wasm_sha256=pin["wasm_sha256"]["retained"], target_added_p95_ms=2) if matched else
             dict(format="veilguard.phase2.client-placement/1", proxy="plain_router"))
    placement = dict(proxy="first", fixture="second", shared="first", other="second")
    if default_vs_shared:
        study["format"] = "veilguard.phase2.default-vs-shared/1"
        placement = dict(default=dict(proxy="both", fixture="both", client="both"),
                         shared=dict(proxy="first", fixture="second", client="first"))
    return dict(**study, synthetic_only=True, runner=runner,
                envoy_image=pin["envoy_image"], fixture_image=reuse.host.FIXTURE_IMAGE,
                placement=placement,
                workers=2, clients=4, protocol="HTTP/1.1", mtls=True, tls_version="TLSv1.3", handshake_mode="full",
                input_bytes=reuse.profile.SIZE, memory_limit_mib=128, cpu_quota_us=100000, cpu_period_us=100000,
                fixture_mode="per_connection", connection_mode="fresh", load="sustained", round_idle_seconds=20,
                warmup_per_proxy=reuse.profile.WARMUP, timed_per_proxy=reuse.profile.COUNT, rounds=rounds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True, help="Pinned retained Wasm artifact")
    experiment = parser.add_mutually_exclusive_group()
    experiment.add_argument("--matched", action="store_true", help="Pair the retained filter with a plain router at each pinned client placement")
    experiment.add_argument("--default-vs-shared", action="store_true", help="Compare matched pairs at inherited placement and pinned proxy-sharing")
    parser.add_argument("--linux-runner", choices=("vm", "physical"), required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.retained, args.linux_runner, matched=args.matched, default_vs_shared=args.default_vs_shared), indent=2))
