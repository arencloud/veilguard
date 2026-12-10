#!/usr/bin/env python3
"""Compare router, released Phase 1 and candidate under the published Phase 1 budget."""

import argparse
import hashlib
import importlib.util
import json
import sys
import traceback
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "benchmark", Path(__file__).with_name("benchmark-host.py")
)
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)
paired, host = benchmark.paired, benchmark.host
from fixture import benchmark_messages


def memory(lab, port):
    status = lab.docker("exec", lab.proxy_names[port], "cat", "/proc/1/status")
    assert any(line.split() == ["Name:", "envoy"] for line in status.splitlines())
    values = {
        line.split(":")[0]: int(line.split()[1])
        for line in status.splitlines()
        if line.startswith(("VmHWM:", "VmRSS:")) and line.endswith(" kB")
    }
    assert values.keys() == {"VmHWM", "VmRSS"}
    memory_fields = {"peak_rss_kib": values["VmHWM"], "end_rss_kib": values["VmRSS"]}
    for counter in (
        "/sys/fs/cgroup/memory.peak",
        "/sys/fs/cgroup/memory/memory.max_usage_in_bytes",
    ):
        peak = lab.docker("exec", lab.proxy_names[port], "cat", counter, check=False)
        if peak.isdecimal():
            memory_fields["cgroup_peak_kib"] = int(peak) // 1024
            break
    return memory_fields


def removal_policy():
    policy = json.loads((host.ROOT / "examples/phase2/block-policy.json").read_bytes())
    policy["limits"]["max_body_bytes"] = 65536
    rule = dict(
        policy["routes"][0], path="/bench-edited", remove_json_pointers=["/fixture"]
    )
    policy["routes"] = [
        dict(rule, id=direction, direction=direction)
        for direction in ("request", "response")
    ]
    return policy


def start_proxy(lab, module, profile, size, policy, *, observer=None, cpu_period_us=None, cpu_limit=1,
                log_decisions=True, workers=2, cpuset=None, fault_role=None, access_log=None):
    configs = [
        paired.policy(
            role,
            require_peer_identity=True,
            identity_source="validated_mtls_listener",
        )
        for role in ("front", "back")
    ]
    schemas = {"phase2": "phase2.removal-alpha1", "fixed": "phase2.fixed-8k-lab",
               "early_headers": "phase2.early-headers-8k-lab"}
    if profile in schemas:
        for config in configs:
            config.update(
                schema_version=schemas[profile],
                mode="json_removal",
                policy=policy,
                max_body_bytes=65536,
            )
            if config["pair"]["role"] == fault_role:
                config["lab_fault"] = "withhold_replacement"
    filters = [] if profile == "router" else paired.filters(*configs)
    if profile == "dispatch":
        for role, entry in zip(("front", "back"), filters, strict=True):
            entry["typed_config"]["config"]["configuration"]["value"] = "dispatch-" + role
    if observer is not None:
        filters.insert(0, observer)
    return lab.proxy(
        {},
        module,
        http_filters=filters,
        workers=workers,
        tls=True,
        require_client_certificate=True,
        memory_limit="128m",
        cpu_limit=cpu_limit,
        cpu_period_us=cpu_period_us,
        cpuset=cpuset,
        access_log=access_log,
        wasm_info=profile in schemas and log_decisions,
        listener_buffer_bytes=max(8192, size),
    )


def run(lab, baseline, candidate):
    pins = {}
    for name, module, pin in (
        ("phase1", baseline, "deploy/istio/phase1-paired-artifact.json"),
        ("phase2", candidate, "tests/mesh/phase2-candidate.json"),
    ):
        pins[name] = hashlib.sha256(module.read_bytes()).hexdigest()
        assert pins[name] == json.loads((host.ROOT / pin).read_bytes())["wasm_sha256"]
    policy = removal_policy()
    results = []
    for size in (30, 8192, 65536):
        original, edited = benchmark_messages(size)
        for name in (
            ("router", "phase1", "phase2") if size == 30 else ("router", "phase2")
        ):
            module = baseline if name == "phase1" else candidate
            port = start_proxy(lab, module, name, size, policy)
            contexts = [lab.tls_client("client") for _ in range(4)]
            editing = name == "phase2"
            path = ("/bench-edited" if editing else "/bench-plain") + "?" + str(size)
            print(f"Measuring {name} at {size} bytes", file=sys.stderr, flush=True)
            sample = benchmark.measure(
                port, contexts, path, original, edited if editing else original
            )
            results.append(
                dict(
                    profile=name,
                    input_bytes=size,
                    listener_buffer_bytes=max(8192, size),
                    **sample,
                    **memory(lab, port),
                )
            )
            lab.docker("stop", "--time", "1", lab.proxy_names[port])
    return {
        "format": "veilguard.phase2.benchmark/1",
        "synthetic_only": True,
        "envoy_image": lab.image,
        "wasm_sha256": pins,
        "workers": 2,
        "clients": 4,
        "proxy_cpus": 1,
        "memory_limit_mib": 128,
        "warmup_per_profile": 16,
        "samples_per_profile": 256,
        "fresh_mtls": True,
        "measurements": results,
    }


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Benchmark verification requires enabled Python assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--phase1-module", required=True, type=Path)
    parser.add_argument(
        "--phase2-module", type=Path, default=host.ROOT / "dist/veilguard-paired.wasm"
    )
    args = parser.parse_args()
    lab = host.Lab(args.image)
    try:
        lab.start()
        lab.certificates()
        print(json.dumps(run(lab, args.phase1_module, args.phase2_module), indent=2))
    except Exception:
        (lab.temp / "benchmark-failure.log").write_text(traceback.format_exc())
        raise SystemExit(
            "Synthetic benchmark failed; diagnostics retained privately."
        ) from None
    finally:
        lab.close()
