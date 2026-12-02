#!/usr/bin/env python3
"""Build and inspect a one-layer Wasm OCI image; publish only with --push."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import shutil
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default="quay.io/arencloud/veilguard")
    parser.add_argument("--phase2", action="store_true", help="Tag an experimental Phase 2 candidate")
    parser.add_argument("--push", action="store_true")
    parser.add_argument("--module", type=Path, default=ROOT / "dist/veilguard.wasm")
    args = parser.parse_args()
    if not args.repository or any(c.isspace() for c in args.repository) or ":" in args.repository:
        raise ValueError("Expected a repository without a tag")
    subprocess.run(["python3", str(ROOT / "scripts/inspect-wasm.py"), str(args.module)], cwd=ROOT, check=True)
    module = args.module.read_bytes()
    assert str(ROOT).encode() not in module and str(Path.home()).encode() not in module
    bundle = module + b"".join((ROOT / p).read_bytes() for p in
                      ["LICENSE", "NOTICE", "packaging/wasm.Dockerfile"])
    prefix = ":0.2.0-phase2-" if args.phase2 else ":0.1.0-phase1-"
    tag = args.repository + prefix + hashlib.sha256(bundle).hexdigest()[:12]
    (ROOT / "tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="package-", dir=ROOT / "tmp") as directory:
        directory = Path(directory)
        context = directory / "context"
        context.mkdir()
        (context / "plugin.wasm").write_bytes(module)
        for name in ["LICENSE", "NOTICE"]:
            shutil.copyfile(ROOT / name, context / name)

        def docker(*command):
            result = subprocess.run(["docker", *map(str, command)], cwd=ROOT,
                                    capture_output=True, timeout=180)
            if result.returncode:
                raise RuntimeError("Docker packaging or registry operation failed; output suppressed")
            return result.stdout

        docker("build", "--platform", "linux/amd64", "--provenance=false", "-f",
               "packaging/wasm.Dockerfile", "-t", tag, context)
        archive = directory / "image.tar"
        docker("image", "save", "-o", archive, tag)
        # Inspect the exact bytes Docker will publish, including layer membership.
        with tarfile.open(archive) as image:
            manifest = json.load(image.extractfile("manifest.json"))
            assert len(manifest) == 1 and len(manifest[0]["Layers"]) == 1
            layer_data = image.extractfile(manifest[0]["Layers"][0]).read()
        with tarfile.open(fileobj=io.BytesIO(layer_data)) as layer:
            files = {m.name.removeprefix("./"): m for m in layer if m.isfile()}
            assert set(files) == {"plugin.wasm", "LICENSE", "NOTICE"}
            assert layer.extractfile(files["plugin.wasm"]).read() == module
        artifact = {"experimental": True, "tag": tag,
                    "wasm_sha256": hashlib.sha256(module).hexdigest(),
                    "layout": "single-layer-compat", "published": False}
        if args.push:
            docker("push", tag)
            digests = json.loads(docker("image", "inspect", tag, "--format", "{{json .RepoDigests}}"))
            artifact["image"] = next(d for d in digests if d.startswith(args.repository + "@sha256:"))
            artifact["published"] = True
        (ROOT / "dist/artifact.json").write_text(json.dumps(artifact, indent=2) + "\n")
        print("One-layer OCI contents verified: plugin.wasm, LICENSE, NOTICE.")
        print("Published experimental artifact." if args.push else "Built locally; publication not requested.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("Artifact packaging failed:", type(error).__name__, "(no credentials or subprocess output printed)")
        raise SystemExit(1) from None
