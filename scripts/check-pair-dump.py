#!/usr/bin/env python3
"""Review a private Envoy dump through the Rust CLI; emit fixed checks only.

stdin: {"pair_names": ["front-extension-name", "back-extension-name"],
        "config_dump": <locally obtained Envoy config_dump>}
Only active/static listener chains containing either named extension are checked.
This does not prove listener coverage, module provenance, or worker activation.
"""
import json
from pathlib import Path
import subprocess
import sys

MAX_BYTES = 16 * 1024 * 1024


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate")
        result[key] = value
    return result


def chains(node, names):
    if isinstance(node, dict):
        filters = node.get("http_filters")
        if isinstance(filters, list) and any(f.get("name") in names for f in filters):
            yield filters
        for value in node.values():
            yield from chains(value, names)
    elif isinstance(node, list):
        for value in node:
            yield from chains(value, names)


def main():
    if len(sys.argv) != 1:
        raise ValueError("arguments")
    raw = sys.stdin.buffer.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("size")
    document = json.loads(raw, object_pairs_hook=unique)
    if set(document) != {"pair_names", "config_dump"}:
        raise ValueError("shape")
    names = document["pair_names"]
    if not isinstance(names, list) or len(names) != 2 or not all(isinstance(n, str) and n for n in names) or names[0] == names[1]:
        raise ValueError("names")
    sections = document["config_dump"]["configs"]
    listeners = [s for s in sections if s.get("@type") == "type.googleapis.com/envoy.admin.v3.ListenersConfigDump"]
    ecds = [s for s in sections if s.get("@type") == "type.googleapis.com/envoy.admin.v3.EcdsConfigDump"]
    if len(listeners) != 1 or len(ecds) > 1:
        raise ValueError("sections")
    extensions = [e["ecds_filter"] for e in ecds[0].get("ecds_filters", [])] if ecds else []
    active = [l["active_state"] for l in listeners[0].get("dynamic_listeners", []) if "active_state" in l]
    active.extend(listeners[0].get("static_listeners", []))
    binary = Path(__file__).resolve().parents[1] / "target/debug/veilguard"
    count, passed = 0, True
    for filters in chains(active, names):
        selected = json.dumps({"pair_names": names, "http_filters": filters, "extensions": extensions}).encode()
        result = subprocess.run([str(binary), "pair-check"], input=selected, capture_output=True, timeout=10)
        if result.returncode not in (0, 3):
            raise ValueError("cli")
        passed &= result.returncode == 0
        count += 1
    passed &= count > 0
    print(json.dumps({"active_chains_checked": count, "all_selected_chains_pass": passed,
                      "artifact_verified": False, "identity_verified": False, "deployment_certified": False}))
    return 0 if passed else 3


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OSError, subprocess.SubprocessError):
        print("Invalid or unreadable private dump; no input was printed.", file=sys.stderr)
        sys.exit(2)
