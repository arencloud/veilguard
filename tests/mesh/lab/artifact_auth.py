"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import json
import time
import traffic
from profiles import Profile, selected_profiles
from raw_probes import raw_probe
from identity import tls_preflight
from lifecycle_auth import phase, positive
from worker_identity import workers


def mismatch_events(p):
    pod = p.pod()
    r = m.kube(
        "logs",
        "-n",
        m.ns(p.kind),
        pod["metadata"]["name"],
        "-c",
        "istio-proxy",
        "--tail=2000",
    )
    (m.PRIVATE / (p.name + "-artifact-agent.log")).write_text(r.stdout)
    return sum(
        "does not match:" in line and "checksum" in line
        for line in r.stdout.splitlines()
    )


def blocked_workers(p):
    deadline = time.monotonic() + 75
    while True:
        before = workers(p)
        records = raw_probe(p, count=32, parallel=4)
        after = workers(p)
        if all(
            not x["fixture"] and not x["protected_header"] and x["body_is_sanitized"]
            for x in records
        ) and all(after[k] - before[k] >= 2 for k in before):
            return
        assert time.monotonic() < deadline, "Desired denial did not reach both workers"
        time.sleep(2)


def run(p):
    phase(p, "maintenance")
    p.install()
    tls_preflight(p)
    p.guard(False)
    positive(p)
    before = traffic.start(p)
    results = {}
    artifact = json.loads((m.PRIVATE / "artifact.json").read_text())
    for case in ("invalid_configuration", "oci_digest_mismatch", "missing_oci_image"):
        p.guard(True)
        phase(p, "maintenance")
        doc = p.plugin("front")
        if case == "invalid_configuration":
            doc["spec"]["pluginConfig"]["unrecognized_synthetic_field"] = True
        elif case == "oci_digest_mismatch":
            doc["spec"].update(
                {
                    "url": "oci://" + artifact["tag"],
                    "sha256": "0" * 64,
                    "imagePullPolicy": "Always",
                }
            )
        else:
            doc["spec"]["url"] = (
                "oci://" + artifact["image"].split("@")[0] + "@sha256:" + "0" * 64
            )
        initial = mismatch_events(p)
        m.apply(doc)
        if case == "invalid_configuration":
            p.wait_fault("front", doc, artifact)
        elif case == "oci_digest_mismatch":
            deadline = time.monotonic() + 90
            while mismatch_events(p) <= initial:
                assert time.monotonic() < deadline, (
                    "Agent checksum mismatch was not attributed"
                )
                time.sleep(2)
        p.guard(False)
        blocked_workers(p)
        p.guard(True)
        p.install()
        tls_preflight(p)
        p.guard(False)
        positive(p)
        results[case] = {"both_workers_deny": True, "recovery_accepts": True}
        if case == "oci_digest_mismatch":
            results[case]["agent_checksum_mismatch_attributed"] = True
        print(
            p.name + " " + case + " denied across both workers and recovered",
            flush=True,
        )
    results["continuous_negative_traffic"] = traffic.stop(p, before)
    (m.PRIVATE / ("artifact-auth-" + p.name + ".json")).write_text(
        json.dumps(results, indent=2)
    )
    p.guard(True)


if __name__ == "__main__":
    profiles = selected_profiles()
    for kind, gateway in profiles:
        run(Profile(kind, gateway))
