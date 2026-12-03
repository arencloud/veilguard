#!/usr/bin/env python3
"""Run synthetic acceptance in owned, disposable namespaces; retain evidence privately.

Read docs/src/mesh-acceptance.md before use. This is a destructive test of its
own disposable proxies, never a production installer or an automatic certifier.
"""

import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
HELPERS = ROOT / "tests/mesh/lab"
sys.path.insert(0, str(HELPERS))
import phase2_pin
PHASE2_STAGES = ("phase2_auth", "phase2_http2")
STAGES = (
    "setup",
    "raw_client",
    "admission_setup",
    "worker_identity",
    "body_auth",
    "h2_auth",
    "fault_auth",
    "lifecycle_auth",
    "artifact_auth",
    "boundary_auth",
)


def prepare(private, settings, candidate):
    if (private / "state.json").exists() or (private / "phase2-profile").exists():
        raise ValueError("Preparation requires a new private directory")
    config = json.loads(settings.read_text())
    if set(config) != {"context", "control_plane"}:
        raise ValueError("Expected an explicit context and control_plane reference")
    context = config["context"]
    ref = config["control_plane"]
    if not isinstance(context, str) or not context or context.startswith("-"):
        raise ValueError("Invalid context")
    if set(ref) - {"resource", "name", "namespace"} or not all(
        isinstance(v, str) and v and not v.startswith("-") for v in ref.values()
    ):
        raise ValueError("Invalid control-plane reference")
    (private / "context").write_text(context)

    def read(*args):
        r = subprocess.run(
            [
                "kubectl",
                "--context",
                context,
                "--request-timeout=30s",
                "get",
                *args,
                "-o",
                "json",
            ],
            capture_output=True,
            timeout=45,
        )
        if r.returncode:
            (private / "prepare-error.log").write_bytes(r.stderr)
            raise RuntimeError("Read-only cluster preflight failed")
        return json.loads(r.stdout)

    scope = ["-n", ref["namespace"]] if ref.get("namespace") else []
    control = read(ref["resource"], ref["name"], *scope)
    assert control["status"]["activeRevisionName"]
    assert control["spec"]["values"]["meshConfig"]["discoverySelectors"]
    (private / "control.out").write_text(json.dumps({"items": [control]}))
    (private / "control-reference.json").write_text(json.dumps(ref))
    (private / "crd-before.json").write_text(
        json.dumps(read("crd", "wasmplugins.extensions.istio.io"))
    )
    for source, name in (
        ("phase1-paired-artifact.json", "artifact.json"),
        ("lab/phase1-fault-artifact.json", "fault-artifact.json"),
    ):
        (private / name).write_bytes((ROOT / "deploy/istio" / source).read_bytes())
    (private / "phase2-profile").write_text(candidate + "\n")
    print(
        "Private baseline prepared; no cluster resource has been changed.", flush=True
    )


def unchanged(m):
    baseline = json.loads((m.PRIVATE / "crd-before.json").read_text())
    assert m.get("crd", "wasmplugins.extensions.istio.io")["spec"] == baseline["spec"]
    ref = json.loads((m.PRIVATE / "control-reference.json").read_text())
    scope = ["-n", ref["namespace"]] if ref.get("namespace") else []
    before = json.loads((m.PRIVATE / "control.out").read_text())["items"][0]
    assert m.get(ref["resource"], ref["name"], *scope)["spec"] == before["spec"]


def cleanup(m):
    # Remove our scoped admission binding FIRST. Missing parameters otherwise
    # deliberately deny WasmPlugin deletion during namespace termination.
    name = "veilguard-lab-" + m.STATE["id"]
    for kind in ("validatingadmissionpolicybinding", "validatingadmissionpolicy"):
        r = m.kube("get", kind, name, "-o", "json", check=False)
        if r.returncode == 0:
            assert (
                json.loads(r.stdout)["metadata"]["labels"].get(m.OWNER) == m.STATE["id"]
            )
            m.kube("delete", kind, name)
        elif "NotFound" not in r.stderr:
            raise RuntimeError("Cannot verify admission resource ownership")
    for kind, namespace in m.STATE["namespaces"].items():
        r = m.kube("get", "namespace", namespace, "-o", "json", check=False)
        if r.returncode == 0:
            m.owned(kind)
            m.kube("delete", "namespace", namespace, "--wait=false")
        elif "NotFound" not in r.stderr:
            raise RuntimeError("Cannot verify namespace ownership")
    import time

    deadline = time.monotonic() + 180
    while True:
        remaining = []
        for namespace in m.STATE["namespaces"].values():
            r = m.kube("get", "namespace", namespace, check=False)
            if r.returncode == 0:
                remaining.append(namespace)
            elif "NotFound" not in r.stderr:
                raise RuntimeError("Cannot verify namespace removal")
        if not remaining:
            break
        assert time.monotonic() < deadline, "Owned cleanup did not complete"
        time.sleep(2)
    unchanged(m)
    print(
        "Owned lab resources removed; recorded CRD and control-plane specifications unchanged.",
        flush=True,
    )


def main():
    if not __debug__:
        raise SystemExit("Mesh acceptance requires enabled Python assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-dir", required=True, type=Path)
    parser.add_argument("--candidate", choices=phase2_pin.PINS, help="Phase 2 candidate selected during prepare")
    parser.add_argument(
        "--settings", type=Path, help="private JSON used only by prepare"
    )
    parser.add_argument(
        "--stage",
        choices=("prepare", "all", "acceptance", "cleanup", *STAGES, *PHASE2_STAGES),
        required=True,
    )
    parser.add_argument(
        "--profile", choices=("all", "sidecar", "ambient", "gateways"), default="all"
    )
    parser.add_argument("--acknowledge-isolated-lab", action="store_true")
    args = parser.parse_args()
    if args.candidate is not None and args.stage != "prepare":
        parser.error("--candidate is selected during prepare")
    private = args.private_dir.resolve()
    if not private.is_relative_to(ROOT / "tmp") or private == ROOT / "tmp":
        parser.error(
            "Private directory must be below this repository's ignored tmp directory"
        )
    os.umask(0o077)
    private.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(private, 0o700)
    os.environ["VEILGUARD_LAB_DIR"] = str(private)
    os.environ["VEILGUARD_LAB_PROFILE"] = args.profile
    try:
        if args.stage == "prepare":
            if args.settings is None:
                raise ValueError("Preparation requires private settings")
            prepare(private, args.settings, args.candidate or "qualified")
            return
        if not args.acknowledge_isolated_lab:
            raise ValueError("Explicit isolated-lab acknowledgment required")
        import lab as m

        if args.stage == "cleanup":
            receipt = private / "cleanup-receipt.json"
            receipt.unlink(missing_ok=True)
            cleanup(m)
            receipt.write_text(
                json.dumps(
                    {
                        "owned_resources_removed": True,
                        "platform_specs_unchanged": True,
                        "binding_removed_before_namespace_parameters": True,
                    },
                    indent=2,
                )
            )
            return
        unchanged(m)
        stages = (
            STAGES
            if args.stage == "all"
            else STAGES[3:]
            if args.stage == "acceptance"
            else (args.stage,)
        )
        for stage in stages:
            retries_before = m.JOB_TRANSPORT_RETRIES
            measured = stage not in ("setup", "raw_client", "admission_setup")
            receipt = private / ("receipt-" + args.profile + "-" + stage + ".json")
            receipt.unlink(missing_ok=True)
            if measured:
                from traffic import generation
                from profiles import selected_profiles

                kinds = {kind for kind, _ in selected_profiles()}
                before = {kind: generation(kind, "fixture") for kind in kinds}
                before["probe"] = generation("sidecar", "raw-client")
            if measured and stage not in PHASE2_STAGES:
                # Fault/body tests intentionally change the pair. They run only
                # in owned synthetic namespaces, behind their independent guards.
                from lifecycle_auth import phase
                from profiles import Profile, selected_profiles

                for kind in {kind for kind, _ in selected_profiles()}:
                    phase(
                        Profile(kind, "ingress" if kind == "gateway" else None),
                        "maintenance",
                    )
            runpy.run_path(str(HELPERS / (stage + ".py")), run_name="__main__")
            unchanged(m)
            if measured:
                after = {kind: generation(kind, "fixture") for kind in kinds}
                after["probe"] = generation("sidecar", "raw-client")
                assert before == after, (
                    "Evidence invalidated by recipient or probe process replacement"
                )
                normal = json.loads((private / "artifact.json").read_text())
                if stage in PHASE2_STAGES:
                    candidate = phase2_pin.selected(private)
                    stage_artifact = {
                        "candidate_wasm_sha256": candidate["wasm_sha256"],
                        "candidate_image": candidate["image"],
                    }
                else:
                    faults = json.loads((private / "fault-artifact.json").read_bytes())
                    stage_artifact = {"fault_wasm_sha256": faults["wasm_sha256"]}
                receipt.write_text(
                    json.dumps(
                        {
                            "stage": stage,
                            "profiles": [
                                gateway or kind for kind, gateway in selected_profiles()
                            ],
                            "normal_wasm_sha256": normal["wasm_sha256"],
                            **stage_artifact,
                            "recipient_and_probe_processes_stable": True,
                            "platform_specs_unchanged": True,
                            "probe_transport_retries": m.JOB_TRANSPORT_RETRIES
                            - retries_before,
                        },
                        indent=2,
                    )
                )
        print(
            "Requested isolated test stages passed; evidence remains private. Run cleanup when finished."
        )
    except Exception:
        diagnostic = traceback.format_exc()
        # End only the fixed synthetic generators. Keep cluster barriers and
        # resources intact for private investigation; never mask the failure.
        if "m" in locals() and (private / "state.json").exists():
            try:
                from profiles import selected_profiles

                names = [gateway or kind for kind, gateway in selected_profiles()]
                script = (
                    "import json;from pathlib import Path;names="
                    + repr(names)
                    + "\nfor name in names:Path('/tmp/'+name+'-stop').touch()\nprint(json.dumps({'stopping':True}))"
                )
                m.exec_python("sidecar", "raw-client", script)
            except Exception:
                diagnostic += "\nSynthetic generator cancellation also failed; use owned cleanup.\n"
        (private / (args.profile + "-" + args.stage + "-error.log")).write_text(
            diagnostic
        )
        raise SystemExit(
            "Isolated mesh operation failed; diagnostics retained privately and barriers preserved."
        ) from None


if __name__ == "__main__":
    main()
