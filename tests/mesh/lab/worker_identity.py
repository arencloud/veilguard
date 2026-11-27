"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import json
import time
from profiles import Profile, selected_profiles
from raw_probes import raw_probe
from identity import tls_preflight
import re


def workers(p):
    port = 15006 if p.kind == "sidecar" else 15008 if p.kind == "ambient" else 8080
    stats = json.loads(p.agent("GET", "stats?format=json"))
    out = {0: 0, 1: 0}
    for entry in stats["stats"]:
        pattern = (
            r"listener\..*main_internal\.worker_([01])\.downstream_cx_total"
            if p.kind == "ambient"
            else r"listener\..*_" + str(port) + r"\.worker_([01])\.downstream_cx_total"
        )
        match = re.fullmatch(pattern, entry.get("name", ""))
        if match:
            out[int(match[1])] += entry["value"]
    return out


if __name__ == "__main__":
    results = {}
    for kind, gateway in selected_profiles():
        p = Profile(kind, gateway)
        p.install()
        tls_preflight(p)
        p.guard(False)
        deadline = time.monotonic() + 60
        while not raw_probe(p)[0]["fixture"]:
            assert time.monotonic() < deadline, (
                "Raw authenticated baseline did not converge"
            )
            time.sleep(3)
        before = workers(p)
        samples = raw_probe(p, count=32, version="TLSv1_3", resume=True, parallel=4)
        after = workers(p)
        result = {
            "accepted": sum(x["fixture"] for x in samples),
            "attempts": len(samples),
            "resumed": sum(x.get("session_reused", False) for x in samples),
            "both_workers_received_multiple_connections": all(
                after[k] - before[k] >= 2 for k in before
            ),
            "error_types": sorted(
                set(x["error_type"] for x in samples if "error_type" in x)
            ),
        }
        results[p.name] = result
        (m.PRIVATE / ("worker-identity-" + p.name + ".json")).write_text(
            json.dumps(result, indent=2)
        )
        print(p.name, json.dumps(result), flush=True)
        assert (
            result["accepted"] == 32
            and result["resumed"] == 31
            and result["both_workers_received_multiple_connections"]
        ), "Worker/resumption acceptance failed"
        p.guard(True)
