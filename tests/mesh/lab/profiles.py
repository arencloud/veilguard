"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import json, time, sys, subprocess

sys.path.insert(0, str(m.ROOT / "tests/host"))
import fault_evidence
from verify import verify


class Profile:
    def __init__(self, kind, gateway=None):
        self.kind = kind
        self.gateway = gateway
        self.name = gateway or kind
        self.selector = (
            "app=fixture"
            if kind == "sidecar"
            else "gateway.networking.k8s.io/gateway-name=" + (gateway or "waypoint")
        )

    def pod(self):
        pods = m.get("pods", "-n", m.ns(self.kind), "-l", self.selector)["items"]
        ready = [
            p
            for p in pods
            if not p["metadata"].get("deletionTimestamp")
            and any(
                c["type"] == "Ready" and c["status"] == "True"
                for c in p["status"].get("conditions", [])
            )
        ]
        assert len(ready) == 1
        return ready[0]

    def agent(self, method, path):
        pod = self.pod()
        for attempt in range(3):
            try:
                return m.kube(
                    "exec",
                    "-n",
                    m.ns(self.kind),
                    pod["metadata"]["name"],
                    "-c",
                    "istio-proxy",
                    "--",
                    "pilot-agent",
                    "request",
                    method,
                    path,
                ).stdout
            except (RuntimeError, subprocess.TimeoutExpired):
                if method != "GET" or attempt == 2:
                    raise
                time.sleep(1)

    def destination(self):
        return (
            m.get(
                "service",
                "-n",
                m.ns(self.kind),
                "-l",
                "gateway.networking.k8s.io/gateway-name=" + self.gateway,
            )["items"][0]["spec"]["clusterIP"]
            if self.gateway
            else m.get("service", "fixture", "-n", m.ns(self.kind))["spec"]["clusterIP"]
        )

    def plugin(self, role, **overrides):
        d = m.plugin(self.kind, role, identity=True)
        if self.kind == "ambient":
            d["spec"].pop("match", None)
            d["spec"]["targetRefs"] = [
                {"group": "", "kind": "Service", "name": "fixture"}
            ]
        if self.gateway:
            d["metadata"]["name"] = self.gateway + "-" + role
            d["spec"].pop("selector", None)
            d["spec"]["targetRefs"] = [
                {
                    "group": "gateway.networking.k8s.io",
                    "kind": "Gateway",
                    "name": self.gateway,
                }
            ]
        d["spec"]["pluginConfig"].update(overrides)
        return d

    def guard(self, enabled):
        if not self.gateway:
            m.guard(self.kind, enabled)
        elif enabled:
            m.policy(
                self.kind,
                self.gateway + "-guard",
                {
                    "targetRefs": [
                        {
                            "group": "gateway.networking.k8s.io",
                            "kind": "Gateway",
                            "name": self.gateway,
                        }
                    ],
                    "action": "DENY",
                    "rules": [{}],
                },
            )
        else:
            m.kube(
                "delete",
                "authorizationpolicy",
                self.gateway + "-guard",
                "-n",
                m.ns(self.kind),
                "--ignore-not-found",
            )

    def install(self, *, artifact=None, **overrides):
        docs = [self.plugin(role, **overrides) for role in ("front", "back")]
        for doc in reversed(docs):
            if artifact is not None:
                doc["spec"]["url"] = "oci://" + artifact["image"]
            m.apply(doc)
        configurations = [doc["spec"]["pluginConfig"] for doc in docs] if artifact else None
        deadline = time.monotonic() + 90
        while True:
            try:
                verify(self.kind, self.gateway, artifact=artifact, configurations=configurations)
                break
            except (
                AssertionError,
                KeyError,
                StopIteration,
                RuntimeError,
                subprocess.TimeoutExpired,
            ):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(2)

    def evidence(self, role, fault, label):
        stats = json.loads(self.agent("GET", "stats?format=json"))
        pod = self.pod()
        r = m.kube(
            "logs",
            "-n",
            m.ns(self.kind),
            pod["metadata"]["name"],
            "-c",
            "istio-proxy",
            "--tail=2000",
        )
        (
            m.PRIVATE / (self.name + "-" + role + "-" + fault + "-" + label + ".log")
        ).write_text(r.stdout)
        snapshot = fault_evidence.snapshot(stats, r.stdout, role, fault)
        snapshot["pod_uid"] = pod["metadata"]["uid"]
        status = next(
            x
            for x in pod["status"].get("containerStatuses", [])
            + pod["status"].get("initContainerStatuses", [])
            if x["name"] == "istio-proxy"
        )
        snapshot["container_id"] = status["containerID"]
        return snapshot

    def wait_fault(self, role, doc, artifact):
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            dump = json.loads(self.agent("GET", "config_dump"))
            e = next(
                x for x in dump["configs"] if x["@type"].endswith("EcdsConfigDump")
            )
            for x in e.get("ecds_filters", []):
                cfg = x["ecds_filter"]["typed_config"].get("config", {})
                policy = json.loads(cfg.get("configuration", {}).get("value", "{}"))
                if (
                    policy.get("pair", {}).get("role") == role
                    and policy == doc["spec"]["pluginConfig"]
                ):
                    path = cfg["vm_config"]["code"]["local"]["filename"]
                    pod = self.pod()
                    r = m.kube(
                        "exec",
                        "-n",
                        m.ns(self.kind),
                        pod["metadata"]["name"],
                        "-c",
                        "istio-proxy",
                        "--",
                        "sha256sum",
                        path,
                    )
                    if r.stdout.split()[0] == artifact["wasm_sha256"]:
                        return
            time.sleep(1)
        raise RuntimeError(
            "Fault artifact and configuration did not reach cache preflight"
        )

    def h2_count(self):
        dump = json.loads(self.agent("GET", "config_dump"))
        prefixes = set()
        e = next(x for x in dump["configs"] if x["@type"].endswith("EcdsConfigDump"))
        names = {
            x["ecds_filter"]["name"]
            for x in e.get("ecds_filters", [])
            if json.loads(
                x["ecds_filter"]["typed_config"]
                .get("config", {})
                .get("configuration", {})
                .get("value", "{}")
            ).get("pair")
        }

        def walk(x):
            if isinstance(x, dict):
                if (
                    "http_filters" in x
                    and names
                    and names <= set(f["name"] for f in x["http_filters"])
                ):
                    prefixes.add(x["stat_prefix"])
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)

        section = next(
            x for x in dump["configs"] if x["@type"].endswith("ListenersConfigDump")
        )
        for entry in section.get("dynamic_listeners", []):
            walk(entry.get("active_state", {}))
        assert prefixes, "Selected application HCM not found"
        names = {"http." + prefix + ".downstream_rq_http2_total" for prefix in prefixes}
        stats = json.loads(self.agent("GET", "stats?format=json"))
        values = [x["value"] for x in stats["stats"] if x.get("name") in names]
        return sum(values)


def selected_profiles():
    import os

    selection = os.environ.get("VEILGUARD_LAB_PROFILE", "all")
    profiles = [
        ("sidecar", None),
        ("ambient", None),
        ("gateway", "ingress"),
        ("gateway", "egress"),
    ]
    return [
        (kind, gateway)
        for kind, gateway in profiles
        if selection == "all"
        or selection == kind
        or selection == "gateways"
        and kind == "gateway"
    ]
