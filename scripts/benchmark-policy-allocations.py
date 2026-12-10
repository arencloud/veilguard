#!/usr/bin/env python3
"""Count native evaluator allocations on the same synthetic inputs as the proxy study."""
import importlib.util
import json
from pathlib import Path
import subprocess


def main():
    spec = importlib.util.spec_from_file_location(
        "phase2", Path(__file__).with_name("benchmark-phase2.py")
    )
    phase2 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(phase2)
    original, edited = phase2.benchmark_messages(8192)
    # Keep wire length fixed and retain the original spelling in the expected output.
    messages = (original, edited)
    cases = {
        "sustained": messages,
        "escaped_value": tuple(body.replace(b"x" * 6, br"\u0078", 1) for body in messages),
        "escaped_keys": tuple(
            body.replace(b"padding", br"p\u0061dding")
            .replace(b"fixture", br"f\u0069xture")
            .replace(b"x" * 10, b"", 1)
            for body in messages
        ),
    }
    policy = phase2.removal_policy()
    profiles = {}
    for profile, flags in [("owned", []), ("borrowed", ["--features", "lab-borrowed-strings"])]:
        profiles[profile] = {}
        command = [
            "cargo", "run", "--quiet", "--release", "--locked", "-p", "veilguard-policy",
            "--example", "policy_allocations", *flags,
        ]
        for case, (body, expected) in cases.items():
            fixture = dict(policy=policy, original=body.decode(), edited=expected.decode())
            result = subprocess.run(
                command, cwd=phase2.host.ROOT, input=json.dumps(fixture), capture_output=True, text=True
            )
            if result.returncode:
                raise SystemExit(f"Native allocation probe failed for {profile}/{case} (exit {result.returncode})")
            profiles[profile][case] = json.loads(result.stdout)
    report = {"format": "veilguard.phase2.policy-allocations/1", "input_bytes": 8192, "profiles": profiles}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
