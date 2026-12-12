#!/usr/bin/env python3
"""Compare duplicate plain-router latency with the client on either of two vCPUs."""

import argparse
from contextlib import contextmanager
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


def check_fixture(lab, name, cpu):
    effective = lab.docker("exec", name, "cat", "/sys/fs/cgroup/cpuset.cpus.effective")
    pid = int(lab.docker("inspect", "--format", "{{.State.Pid}}", name))
    if effective != str(cpu) or os.sched_getaffinity(pid) != {cpu}:
        raise ValueError("Unexpected fixture CPU placement")


def run(module, kind):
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
    runner["clock_ticks_per_second"] = os.sysconf("SC_CLK_TCK")
    lanes = dict(router_a="shared_a", retained_a="other_a", router_b="shared_b", retained_b="other_b")
    (reuse.host.ROOT / "tmp").mkdir(exist_ok=True)
    rounds = []
    for index in range(8):
        idle, total = release.linux_idle_ticks()
        time.sleep(20)
        end_idle, end_total = release.linux_idle_ticks()
        if not 0 <= end_idle - idle <= end_total - total or end_total == total:
            raise ValueError("Invalid Linux idle interval")
        runner["pre_round_idle_percent"].append(round(100 * (end_idle - idle) / (end_total - total), 2))
        block = []
        lab = reuse.host.Lab(pin["envoy_image"])
        try:
            lab.start(bench_handling=True)
            lab.certificates()
            for position in release.double_control_order(index):
                lane = lanes[position]
                if block:
                    lab.start_fixture(bench_handling=True)
                name = lab.name + "-fixture"
                lab.docker("update", "--cpuset-cpus", str(fixture_cpu), name)
                check_fixture(lab, name, fixture_cpu)
                cpu = proxy_cpu if lane.startswith("shared_") else fixture_cpu
                print(f"Round {index + 1}, {lane}", file=sys.stderr, flush=True)
                with pin_client(cpu):
                    result = reuse.worker.measure(
                        lab, module, "router", False, cpuset=str(proxy_cpu), expected_cpuset=str(proxy_cpu),
                        client_cpu=cpu, workers=2, scheduler_wait=True, throttling=True, handshake_mode="full",
                        component_cpu=True, collect=reuse.connection_counts,
                    )
                check_fixture(lab, name, fixture_cpu)
                if any(result[key] != 272 for key in ("upstream_connections", "upstream_requests",
                                                      "downstream_connections", "downstream_requests")):
                    raise ValueError("Incomplete plain-router traffic")
                block.append(dict(profile=lane, **result))
        except Exception:
            (lab.temp / "placement-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Placement benchmark failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
        rounds.append(block)
    return dict(format="veilguard.phase2.client-placement/1", synthetic_only=True, runner=runner,
                envoy_image=pin["envoy_image"], fixture_image=reuse.host.FIXTURE_IMAGE, proxy="plain_router",
                placement=dict(proxy="first", fixture="second", shared="first", other="second"),
                workers=2, clients=4, protocol="HTTP/1.1", mtls=True, tls_version="TLSv1.3", handshake_mode="full",
                input_bytes=reuse.profile.SIZE, memory_limit_mib=128, cpu_quota_us=100000, cpu_period_us=100000,
                fixture_mode="per_connection", connection_mode="fresh", load="sustained", round_idle_seconds=20,
                warmup_per_proxy=reuse.profile.WARMUP, timed_per_proxy=reuse.profile.COUNT, rounds=rounds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True, help="Pinned file mounted by the plain-router harness")
    parser.add_argument("--linux-runner", choices=("vm", "physical"), required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.retained, args.linux_runner), indent=2))
