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
    from fixture import decoder_messages
    cases = {"sustained": phase2.benchmark_messages(8192)}
    cases.update((name, decoder_messages(name)) for name in ("escaped_value", "escaped_keys"))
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
