"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import json, subprocess


def verify(kind, gateway=None, *, artifact=None, configurations=None):
    selector = (
        "app=fixture"
        if kind == "sidecar"
        else "gateway.networking.k8s.io/gateway-name=" + (gateway or "waypoint")
    )
    pods = m.get("pods", "-n", m.ns(kind), "-l", selector)["items"]
    pods = [
        x
        for x in pods
        if not x["metadata"].get("deletionTimestamp")
        and any(
            c["type"] == "Ready" and c["status"] == "True"
            for c in x["status"].get("conditions", [])
        )
    ]
    assert len(pods) == 1
    r = m.kube(
        "exec",
        "-n",
        m.ns(kind),
        pods[0]["metadata"]["name"],
        "-c",
        "istio-proxy",
        "--",
        "pilot-agent",
        "request",
        "GET",
        "config_dump",
    )
    tag = kind + "-" + (gateway or "fixture")
    (m.PRIVATE / (tag + "-active.json")).write_text(r.stdout)
    d = json.loads(r.stdout)
    e = next(x for x in d["configs"] if x["@type"].endswith("EcdsConfigDump"))
    ext = [x["ecds_filter"] for x in e.get("ecds_filters", [])]
    assert len(ext) == 2, "Expected exactly two experimental extensions"
    expected = (artifact or json.loads((m.PRIVATE / "artifact.json").read_text()))["wasm_sha256"]
    for extension in ext:
        path = extension["typed_config"]["config"]["vm_config"]["code"]["local"][
            "filename"
        ]
        r = m.kube(
            "exec",
            "-n",
            m.ns(kind),
            pods[0]["metadata"]["name"],
            "-c",
            "istio-proxy",
            "--",
            "sha256sum",
            path,
        )
        assert r.stdout.split()[0] == expected, (
            "Cached guest bytes do not match selected artifact"
        )
    roles = {}
    for extension in ext:
        config = json.loads(extension["typed_config"]["config"]["configuration"]["value"])
        roles[config["pair"]["role"]] = (extension["name"], config)
    names = [roles[role][0] for role in ("front", "back")]
    if configurations is not None:
        active = [roles[role][1] for role in ("front", "back")]
        assert active == configurations, "Active guest configuration has not converged"
    chains = []

    def walk(x):
        if isinstance(x, dict):
            if "http_filters" in x and any(
                f["name"] in names for f in x["http_filters"]
            ):
                chains.append(x["http_filters"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    listeners = next(
        x for x in d["configs"] if x["@type"].endswith("ListenersConfigDump")
    )
    for x in listeners.get("dynamic_listeners", []):
        walk(x.get("active_state", {}))
    for x in listeners.get("static_listeners", []):
        walk(x)
    assert chains, "No active HTTP chain contains the pair"
    for i, c in enumerate(chains):
        data = json.dumps({"pair_names": names, "http_filters": c, "extensions": ext})
        (m.PRIVATE / (tag + "-chain-" + str(i) + ".json")).write_text(data)
        checked = subprocess.run(
            ["target/debug/veilguard", "pair-check"],
            input=data,
            text=True,
            capture_output=True,
        )
        assert checked.returncode == 0, "Selected chain did not pass static checks"
    assert all(
        not x["typed_config"]["config"].get("allow_on_headers_stop_iteration", False)
        for x in ext
    )
    return len(chains)
