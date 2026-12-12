#!/usr/bin/env python3
"""Verify V8 Wasm function attribution on disposable, synthetic Envoy proxies."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import runpy
import ssl
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("profile", ROOT / "scripts/benchmark-worker-profile.py")
profile = importlib.util.module_from_spec(spec)
spec.loader.exec_module(profile)
function_names = runpy.run_path(str(ROOT / "tests/host/guest-symbols/guest_names.py"))["function_names"]
CONTROL_SHA = "8690b826a770ba51a063c6dd80e6ff65c4d71bb3b1066a0a75fa3ab9a1180553"


class ProfileLab(profile.reuse.host.Lab):
    def __init__(self, image, helper, calibration):
        super().__init__(image)
        self.helper = helper
        self.calibration = calibration

    def launch_proxy(self, name, options, args):
        # The target stays PID 1. Configure V8 once during startup and detach before warmup.
        gate = 'while test ! -f /tmp/vg-profiler-armed; do sleep .05; done; exec "$@"'
        self.docker("run", "-d", "--name", name, *options, "--entrypoint", "sh", self.image, "-c", gate,
                    "sh", "/usr/local/bin/envoy", *args)
        cmd = ["docker", "run", "--rm", "--network", "none", "--pid", "container:" + name,
               "--read-only", "--tmpfs", "/tmp:rw,nosuid,nodev,size=16m", "--cap-drop", "ALL",
               "--cap-add", "SYS_PTRACE", "-e", f"VG_CALIBRATION_NO_INLINE={int(self.calibration)}",
               "--entrypoint", "gdb", self.helper, "-nx", "-batch", "-x", "/guest-profile.gdb"]
        with (self.temp / "startup-debugger.log").open("ab") as log:
            subprocess.run(cmd, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=60)


def checked_module(directory, digest):
    module = directory / "dist/veilguard-wakeup.wasm"
    binary = module.read_bytes()
    if hashlib.sha256(binary).hexdigest() != digest:
        raise ValueError("Unexpected pilot module")
    names = function_names(binary, (directory / "link.map").read_text())
    return module, names


def display_names(names, indices):
    ids = sorted(indices)
    decoded = subprocess.check_output(["c++filt"], input="".join(names[i] + "\n" for i in ids), text=True).splitlines()
    result = []
    for idx, label in zip(ids, decoded, strict=True):
        # Export compact public symbol names only. Function index remains the identity.
        if len(label) > 250 or not re.fullmatch(r"[a-zA-Z0-9_:<>, &().*+;{}'=~#\[\]-]+", label):
            label = None
        result.append(dict(index=idx, name=label))
    return result


def run(builds, helper):
    if not __debug__:
        raise ValueError("Enable traffic assertions")
    pin = json.loads((ROOT / "tests/host/worker-profile.json").read_text())
    (ROOT / "tmp").mkdir(exist_ok=True)
    digests = dict(control=CONTROL_SHA, retained=pin["wasm_sha256"])
    modules = {lane: checked_module(builds / lane, digest) for lane, digest in digests.items()}
    helper_id = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", helper], text=True).strip()
    control_indices = [i for i, name in modules["control"][1].items() if "symbol_pilot_spin" in name]
    if len(control_indices) != 1 or any("symbol_pilot_spin" in n for n in modules["retained"][1].values()):
        raise ValueError("Invalid positive control")
    used = {k: set() for k in modules}
    runs = []
    for i, lane in enumerate(("control", "control", "retained", "retained")):
        print(f"Starting {lane} symbolization run {i+1}", file=sys.stderr, flush=True)
        module, names = modules[lane]
        modes = ("on", "off", "off", "on") if i % 2 else ("off", "on", "on", "off")
        lab = ProfileLab(pin["envoy_image"], helper_id, calibration=i == 0)
        try:
            lab.start(bench_handling=True)
            lab.certificates()
            row = profile.measure(lab, module, lane, modes, helper_id, guest_symbols=True)
        finally:
            lab.close()
        result = row["profile"]
        counts = {int(idx): n for idx, n in result["function_samples"].items()}
        coverage = result["coverage"]
        if (not counts.keys() <= names.keys() or sum(counts.values()) != coverage.get("resolved", 0)
                or sum(coverage.values()) != sum(result["worker_samples"]) or not counts):
            raise ValueError("Incomplete guest symbol evidence")
        row["v8_inlining"] = "disabled" if i == 0 else "default"
        if i == 0:
            hot = counts.get(control_indices[0], 0)
            if hot < 10 or 2 * hot <= sum(counts.values()):
                raise ValueError(f"Known control received {hot} of {sum(counts.values())} resolved samples; "
                                 f"coverage={coverage}")
        used[lane].update(counts)
        runs.append(row)
    return dict(format="veilguard.phase2.guest-symbols/1", synthetic_only=True, wasm_sha256=digests,
                envoy_image=pin["envoy_image"], profiler_image=helper_id, frequency_hz=199,
                known_control_index=control_indices[0],
                first_defined_index={k: min(v[1]) for k, v in modules.items()},
                definition_counts={k: len(v[1]) for k, v in modules.items()},
                symbols={k: display_names(v[1], used[k]) for k, v in modules.items()}, runs=runs)


def extended_profile(builds, helper):
    if not __debug__:
        raise ValueError("Enable traffic assertions")
    ref = json.loads((ROOT / "tests/host/guest-symbols-repeat.json").read_bytes())
    digest = ref["wasm_sha256"]["retained"]
    module, names = checked_module(builds / "retained", digest)
    helper_id = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", helper], text=True).strip()
    (ROOT / "tmp").mkdir(exist_ok=True)
    runs, sampled = [], set()
    for i in range(6):
        print(f"Starting extended retained-filter run {i + 1}/6", file=sys.stderr, flush=True)
        modes = ("on", "off", "off", "on") if i % 2 else ("off", "on", "on", "off")
        for attempt in range(2):
            if i or attempt:
                time.sleep(20)
            lab = ProfileLab(ref["envoy_image"], helper_id, calibration=False)
            try:
                lab.start(bench_handling=True)
                lab.certificates()
                row = profile.measure(lab, module, "retained", modes, helper_id,
                                      guest_symbols=True, requests_per_client=512)
                break
            except ssl.SSLEOFError:
                print(f"TLS EOF in run {i + 1}, attempt {attempt + 1}", file=sys.stderr, flush=True)
                if attempt:
                    raise
            finally:
                lab.close()
        row["discarded_tls_eof_runs"] = attempt
        sampled.update(int(idx) for idx in row["profile"]["function_samples"])
        runs.append(row)
    record = dict(format="veilguard.phase2.extended-guest-profile/1", synthetic_only=True, wasm_sha256=digest,
                  envoy_image=ref["envoy_image"], profiler_image=helper_id, frequency_hz=199, v8_inlining="default",
                  first_defined_index=min(names), definition_count=len(names), symbols=display_names(names, sampled),
                  runs=runs)
    profile.windows.script("summarize-rate-sweep").summarize(record)
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--builds", type=Path, required=True)
    parser.add_argument("--helper", default="veilguard-lab-cpu-profiler:guest-symbols")
    parser.add_argument("--extended", action="store_true", help="measure six retained proxies with longer windows")
    args = parser.parse_args()
    study = extended_profile if args.extended else run
    print(json.dumps(study(args.builds, args.helper), indent=2))
