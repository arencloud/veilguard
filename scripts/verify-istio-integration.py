#!/usr/bin/env python3
"""Verify the pinned Istio review patches in fresh, private local checkouts.

Downloads public source dependencies; never reads Kubernetes configuration,
publishes artifacts, or modifies an existing checkout or shared control plane.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "integrations/istio"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="Verify source pins and patch hashes without downloads or builds")
    args = parser.parse_args()
    pins = json.loads((BUNDLE / "pins.json").read_text())
    for name in ("api", "istio"):
        pin = pins[name]
        assert pin["repository"] == f"https://github.com/istio/{name}.git"
        assert re.fullmatch(r"[0-9a-f]{40}", pin["revision"])
        assert pin["patch"] == name + ".patch"
        assert hashlib.sha256((BUNDLE / pin["patch"]).read_bytes()).hexdigest() == pin["patch_sha256"]
    if args.check_only:
        print("Istio source pins and patch hashes verified.")
        return
    (ROOT / "tmp").mkdir(exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="istio-verify-", dir=ROOT / "tmp"))
    scratch.chmod(0o700)
    environment = os.environ.copy()
    environment["GIT_TERMINAL_PROMPT"] = "0"
    environment["GOTOOLCHAIN"] = "go" + pins["tools"]["go"]
    passed = []

    def run(stage, command, cwd=ROOT, timeout=1200):
        with (scratch / (stage + ".log")).open("wb") as log:
            result = subprocess.run(command, cwd=cwd, env=environment,
                                    stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
        if result.returncode:
            raise RuntimeError("Verification stage failed: " + stage)

    def record(stage):
        passed.append(stage)
        print(stage + " passed", flush=True)

    try:
        for name in ("api", "istio"):
            directory = scratch / name
            directory.mkdir()
            pin = pins[name]
            run(name + "-init", ["git", "init", "--quiet"], directory)
            run(name + "-remote", ["git", "remote", "add", "origin", pin["repository"]], directory)
            run(name + "-fetch", ["git", "fetch", "--depth", "1", "origin", pin["revision"]], directory)
            run(name + "-checkout", ["git", "checkout", "--detach", pin["revision"]], directory)
            patch = str(BUNDLE / pin["patch"])
            run(name + "-patch-check", ["git", "apply", "--check", "--whitespace=error", patch], directory)
            run(name + "-patch", ["git", "apply", "--whitespace=error", patch], directory)
            record(name + "-pinned-patch")
        run("api-tests", ["go", "test", "./extensions/v1alpha1", "-count=1"], scratch / "api")
        record("api-presence-round-trips")
        istio = scratch / "istio"
        # This local module replacement is not shipped in the upstream patch.
        run("api-replacement", ["go", "mod", "edit", "-replace=istio.io/api=../api"], istio)
        shutil.copyfile(BUNDLE / "emit-host-configs_test.go",
                        istio / "pilot/pkg/config/kube/extensions/veilguard_export_test.go")
        run("istio-tests", ["go", "test", "-p", "4",
                            "./pilot/pkg/config/kube/extensions", "./pilot/pkg/model",
                            "./pkg/config/validation", "./pkg/wasm", "./pkg/config/crd",
                            "-run", "Test.*(HeadersStopIteration|WasmPlugin|TrafficExtension|WasmConvert)",
                            "-count=1"], istio)
        record("istio-translation-builder-agent-and-schema")
        generated = scratch / "generated"
        generated.mkdir(mode=0o700)
        environment["VEILGUARD_HOST_CONFIG_DIR"] = str(generated)
        run("export", ["go", "test", "-p", "4", "./pilot/pkg/config/kube/extensions",
                       "-run", "TestVeilGuardExportHostOptions", "-count=1"], istio)
        record("istio-generated-host-configs")
        run("wasm-build", ["bash", "scripts/build-wasm.sh"])
        run("wasm-inspection", ["python3", "scripts/inspect-wasm.py", "dist/veilguard.wasm"])
        run("envoy-wire", ["python3", "scripts/test-istio-host-option.py", "--configs", str(generated),
                           "--image", pins["envoy_image"]])
        record("generated-config-envoy-wire-contract")
        (scratch / "summary.json").write_text(json.dumps({"passed": passed, "pins": pins}, indent=2))
        print("Local patch verification complete. No upstream submission or cluster deployment performed.")
    except Exception:
        (scratch / "summary.json").write_text(json.dumps({"passed": passed, "complete": False}, indent=2))
        raise


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("Istio integration verification failed:", type(error).__name__, "(inspect restricted tmp/istio-verify-* logs)")
        raise SystemExit(1) from None
