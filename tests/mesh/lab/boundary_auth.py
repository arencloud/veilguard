"""Verify workload permissions and bounded direct-recipient bypass controls."""

import lab as m
import json
import time
import traffic
from profiles import Profile, selected_profiles
from identity import tls_preflight
from lifecycle_auth import phase, positive


def direct(p, destination):
    script = (
        "import types,json\nprobe=types.ModuleType('probe')\nexec("
        + repr((m.ROOT / "tests/host/probe.py").read_text())
        + ",probe.__dict__)\nprint(json.dumps(probe.observe("
        + repr(destination)
        + ",path='/probe',body=b'{\"fixture\":\"veilguard-phase1\"!')))"
    )
    return m.exec_python(
        "ambient" if p.kind == "ambient" else "sidecar",
        "client" if p.kind == "ambient" else "raw-client",
        script,
    )


def run(p):
    phase(p, "maintenance")
    p.install()
    tls_preflight(p)
    p.guard(False)
    positive(p)
    accounts = {"default", p.pod()["spec"]["serviceAccountName"]}
    for account in accounts:
        identity = "system:serviceaccount:" + m.ns(p.kind) + ":" + account
        for resource, namespaced in (
            ("configmaps", True),
            ("wasmplugins.extensions.istio.io", True),
            ("networkpolicies.networking.k8s.io", True),
            ("namespaces", False),
            ("validatingadmissionpolicies.admissionregistration.k8s.io", False),
            ("validatingadmissionpolicybindings.admissionregistration.k8s.io", False),
        ):
            for verb in ("create", "update", "patch", "delete"):
                scope = ["-n", m.ns(p.kind)] if namespaced else []
                r = m.kube(
                    "auth",
                    "can-i",
                    verb,
                    resource,
                    *scope,
                    "--as",
                    identity,
                    check=False,
                )
                assert r.returncode == 1 and r.stdout.strip() == "no", (
                    "Workload can mutate enforcement controls"
                )

    fixture = next(
        x
        for x in m.get("pods", "-n", m.ns(p.kind), "-l", "app=fixture")["items"]
        if not x["metadata"].get("deletionTimestamp")
    )
    pod_ip = fixture["status"]["podIP"]
    if p.kind in ("ambient", "gateway"):
        resource = "authorizationpolicy" if p.kind == "ambient" else "networkpolicy"
        name = "waypoint-only" if p.kind == "ambient" else "gateway-recipient-only"
        existing = m.kube(
            "get", resource, name, "-n", m.ns(p.kind), "-o", "json", check=False
        )
        if existing.returncode:
            assert "NotFound" in existing.stderr
            assert direct(p, pod_ip)["fixture"], (
                "Missing unprotected direct-path positive control"
            )
        else:
            assert (
                json.loads(existing.stdout)["metadata"]["labels"].get(m.OWNER)
                == m.STATE["id"]
            )
    if p.kind == "ambient":
        # This value is used only in private manifests. No certificate or key
        # leaves the client. The URI trust domain is never included in reports.
        domain = m.exec_python(
            "sidecar",
            "raw-client",
            "import ssl,json;c=ssl._ssl._test_decode_cert('/certs/cert-chain.pem');"
            "u=next(v for k,v in c['subjectAltName'] if k=='URI');"
            "print(json.dumps({'domain':u.removeprefix('spiffe://').split('/ns/',1)[0]}))",
        )["domain"]
        principal = (
            domain
            + "/ns/"
            + m.ns(p.kind)
            + "/sa/"
            + p.pod()["spec"]["serviceAccountName"]
        )
        m.policy(
            p.kind,
            "waypoint-only",
            {
                "selector": {"matchLabels": {"app": "fixture", m.OWNER: m.STATE["id"]}},
                "action": "ALLOW",
                "rules": [{"from": [{"source": {"principals": [principal]}}]}],
            },
        )
    elif p.kind == "gateway":
        m.apply(
            {
                "apiVersion": "networking.k8s.io/v1",
                "kind": "NetworkPolicy",
                "metadata": m.metadata("gateway-recipient-only", p.kind),
                "spec": {
                    "podSelector": {"matchLabels": {"app": "fixture"}},
                    "policyTypes": ["Ingress"],
                    "ingress": [
                        {
                            "from": [
                                {
                                    "podSelector": {
                                        "matchExpressions": [
                                            {
                                                "key": "gateway.networking.k8s.io/gateway-name",
                                                "operator": "In",
                                                "values": ["ingress", "egress"],
                                            }
                                        ]
                                    }
                                }
                            ],
                            "ports": [{"protocol": "TCP", "port": 8080}],
                        }
                    ],
                },
            }
        )
    # Sidecar STRICT mTLS rejects direct plaintext on the protected workload.
    deadline = time.monotonic() + 60
    while direct(p, pod_ip)["fixture"]:
        assert time.monotonic() < deadline, "Direct-recipient barrier did not converge"
    before = traffic.count(p)
    destinations = [pod_ip]
    if p.kind == "gateway":
        destinations.append(
            m.get("service", "fixture", "-n", m.ns(p.kind))["spec"]["clusterIP"]
        )
    for destination in destinations:
        for _ in range(3):
            r = direct(p, destination)
            assert (
                not r["fixture"]
                and not r["protected_header"]
                and r["body_is_sanitized"]
            )
    assert traffic.count(p) == before, "Direct negative request reached the recipient"
    positive(p)
    result = {
        "workload_cannot_edit_controls": True,
        "direct_recipient_denied": True,
        "negative_recipient_headers": 0,
        "protected_route_recovers": True,
    }
    (m.PRIVATE / ("boundary-auth-" + p.name + ".json")).write_text(
        json.dumps(result, indent=2)
    )
    print(
        p.name + " direct-recipient boundary and workload permissions verified",
        flush=True,
    )
    p.guard(True)


if __name__ == "__main__":
    for kind, gateway in selected_profiles():
        run(Profile(kind, gateway))
