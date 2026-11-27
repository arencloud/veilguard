"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import time, json

m.setup()
m.wait_ready()
m.namespace("gateway")
for name in ("ingress", "egress"):
    ref = {
        "targetRefs": [
            {"group": "gateway.networking.k8s.io", "kind": "Gateway", "name": name}
        ]
    }
    m.policy("gateway", name + "-guard", {**ref, "action": "DENY", "rules": [{}]})
    meta = m.metadata(name, "gateway")
    meta["labels"]["istio.io/rev"] = m.STATE["revision"]
    meta["annotations"] = {"networking.istio.io/service-type": "ClusterIP"}
    m.apply(
        {
            "apiVersion": "gateway.networking.k8s.io/v1",
            "kind": "Gateway",
            "metadata": meta,
            "spec": {
                "gatewayClassName": "istio",
                "listeners": [
                    {
                        "name": "http",
                        "port": 8080,
                        "protocol": "HTTPS",
                        "tls": {
                            "mode": "Terminate",
                            "options": {
                                "gateway.istio.io/tls-terminate-mode": "ISTIO_MUTUAL"
                            },
                        },
                    }
                ],
            },
        }
    )
    m.apply(
        {
            "apiVersion": "gateway.networking.k8s.io/v1",
            "kind": "HTTPRoute",
            "metadata": m.metadata(name, "gateway"),
            "spec": {
                "parentRefs": [{"name": name}],
                "rules": [{"backendRefs": [{"name": "fixture", "port": 8080}]}],
            },
        }
    )
m.workloads("gateway")
d = m.get("deployment", "client", "-n", m.ns("gateway"))
d["spec"]["template"]["metadata"]["labels"]["sidecar.istio.io/inject"] = "true"
d.pop("status", None)
m.apply(d)
for name in ("ingress", "egress"):
    deadline = time.monotonic() + 120
    while True:
        services = m.get(
            "services",
            "-n",
            m.ns("gateway"),
            "-l",
            "gateway.networking.k8s.io/gateway-name=" + name,
        )["items"]
        if services:
            break
        assert time.monotonic() < deadline
        time.sleep(2)
    host = (
        services[0]["metadata"]["name"] + "." + m.ns("gateway") + ".svc.cluster.local"
    )
    m.apply(
        {
            "apiVersion": "networking.istio.io/v1",
            "kind": "DestinationRule",
            "metadata": m.metadata(name + "-mtls", "gateway"),
            "spec": {
                "host": host,
                "trafficPolicy": {
                    "tls": {"mode": "ISTIO_MUTUAL"},
                    "connectionPool": {"http": {"h2UpgradePolicy": "UPGRADE"}},
                },
            },
        }
    )

deadline = time.monotonic() + 180
while not m.ready("gateway"):
    if time.monotonic() > deadline:
        raise RuntimeError("Gateway readiness failed; diagnostics private")
    time.sleep(3)
print("Four isolated proxy attachments ready behind deny policies.", flush=True)

for kind, name in [
    ("ambient", "waypoint"),
    ("gateway", "ingress"),
    ("gateway", "egress"),
]:
    ds = m.get("deployments", "-n", m.ns(kind))["items"]
    d = next(
        d
        for d in ds
        if d["spec"]["template"]["metadata"]["labels"].get(
            "gateway.networking.k8s.io/gateway-name"
        )
        == name
    )
    d["spec"]["template"]["metadata"].setdefault("annotations", {})[
        "proxy.istio.io/config"
    ] = json.dumps(
        {
            "concurrency": 2,
            "proxyStatsMatcher": {
                "inclusionRegexps": [
                    ".*downstream_(cx|rq)_http[12]_total",
                    ".*worker_.*downstream_cx_total",
                ]
            },
        }
    )
    d.pop("status", None)
    m.apply(d)
d = m.get("destinationrule", "fixture-mtls", "-n", m.ns("sidecar"))
d["spec"]["trafficPolicy"]["connectionPool"] = {"http": {"h2UpgradePolicy": "UPGRADE"}}
m.apply(d)
deadline = time.monotonic() + 180
while True:
    ds = [
        d
        for kind in ("sidecar", "ambient", "gateway")
        for d in m.get("deployments", "-n", m.ns(kind))["items"]
    ]
    if all(
        d.get("status", {}).get("observedGeneration", 0) >= d["metadata"]["generation"]
        and d["status"].get("updatedReplicas") == 1
        and d["status"].get("availableReplicas") == 1
        and d["status"].get("replicas") == 1
        for d in ds
    ):
        break
    assert time.monotonic() < deadline
    time.sleep(3)
print(
    "Authenticated isolated profiles ready; two workers configured per proxy.",
    flush=True,
)
