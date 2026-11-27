"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import json
import time
import traffic
from profiles import Profile, selected_profiles
import fault_evidence
from raw_probes import raw_probe
from identity import tls_preflight
from lifecycle_auth import phase, positive


def proxy_container_id(p):
    pod = p.pod()
    statuses = pod["status"].get("containerStatuses", []) + pod["status"].get(
        "initContainerStatuses", []
    )
    return next(x["containerID"] for x in statuses if x["name"] == "istio-proxy")


def run(p):
    phase(p, "maintenance")
    p.install()
    tls_preflight(p)
    p.guard(False)
    positive(p)
    results = []
    artifact = json.loads((m.PRIVATE / "fault-artifact.json").read_text())
    for role in ("front", "back"):
        for fault in ("trap_on_request", "exhaust_memory_on_request"):
            phase(p, "maintenance")
            p.guard(True)
            doc = p.plugin(role, lab_fault=fault)
            doc["spec"]["url"] = "oci://" + artifact["image"]
            m.apply(doc)
            p.wait_fault(role, doc, artifact)
            p.agent("POST", "logging?wasm=error")
            initial = p.evidence(role, fault, "before")
            initial["container_id"] = proxy_container_id(p)
            before = traffic.count(p)
            recipient = traffic.generation(p.kind, "fixture")
            p.guard(False)
            observed = []
            deadline = time.monotonic() + 60
            while True:
                observed += raw_probe(
                    p,
                    count=8,
                    parallel=4,
                    body=b'{"fixture":"veilguard-phase1"!',
                    path="/probe",
                )
                after = p.evidence(role, fault, "after")
                after["container_id"] = proxy_container_id(p)
                assert (
                    initial["pod_uid"] == after["pod_uid"]
                    and initial["container_id"] == after["container_id"]
                ), "Fault process changed during attribution"
                e = fault_evidence.compare(initial, after)
                if (
                    e["runtime_cause_verified"]
                    and after["attempts"] - initial["attempts"] >= 2
                ):
                    break
                assert time.monotonic() < deadline, (
                    "Two-worker attributed fault did not activate"
                )
            e.update(
                {
                    "role": role,
                    "fault": fault,
                    "two_worker_fault_attempts": after["attempts"] - initial["attempts"]
                    >= 2,
                    "zero_recipient_headers": traffic.count(p) == before,
                    "no_response_leak": all(
                        not x["fixture"]
                        and not x["protected_header"]
                        and x["body_is_sanitized"]
                        for x in observed
                    ),
                }
            )
            assert traffic.generation(p.kind, "fixture") == recipient, (
                "Fault recipient process changed"
            )
            assert e["zero_recipient_headers"] and e["no_response_leak"]
            p.guard(True)
            p.install()
            tls_preflight(p)
            p.guard(False)
            positive(p)
            e["recovery_accepts"] = True
            results.append(e)
            (m.PRIVATE / ("fault-auth-" + p.name + ".json")).write_text(
                json.dumps(results, indent=2)
            )
            print(
                p.name
                + " "
                + role
                + " "
                + fault
                + " attributed on two workers, closed, recovered",
                flush=True,
            )
    p.guard(True)


if __name__ == "__main__":
    profiles = selected_profiles()
    for kind, gateway in profiles:
        run(Profile(kind, gateway))
