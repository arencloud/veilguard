"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import time
import subprocess


def health(p):
    address = p.pod()["status"]["podIP"]
    script = (
        "import http.client,json\ntry:\n c=http.client.HTTPConnection("
        + repr(address)
        + ",15021,timeout=1);c.request('GET','/healthz/ready');r=c.getresponse();r.read(1024);print(json.dumps({'ready':r.status==200,'connected':True}));c.close()\nexcept OSError:print(json.dumps({'ready':False,'connected':False}))"
    )
    # API transport errors are not evidence that the network barrier is closed.
    # Retry this read-only health observation; only an actual result can count.
    for attempt in range(3):
        try:
            return m.exec_python("sidecar", "raw-client", script)
        except (RuntimeError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise
            time.sleep(1)


def network_barrier(p, enabled):
    name = p.name + "-maintenance"
    if enabled:
        key, value = p.selector.split("=", 1)
        m.apply(
            {
                "apiVersion": "networking.k8s.io/v1",
                "kind": "NetworkPolicy",
                "metadata": m.metadata(name, p.kind),
                "spec": {
                    "podSelector": {"matchLabels": {key: value}},
                    "policyTypes": ["Ingress"],
                    "ingress": [],
                },
            }
        )
    else:
        m.owned(p.kind)
        m.kube(
            "delete", "networkpolicy", name, "-n", m.ns(p.kind), "--ignore-not-found"
        )


def wait_barrier(p):
    deadline = time.monotonic() + 60
    consecutive = 0
    while consecutive < 3:
        result = health(p)
        consecutive = consecutive + 1 if not result["connected"] else 0
        assert time.monotonic() < deadline, (
            "Independent network barrier did not converge"
        )
    print(p.name + " independent ingress barrier verified", flush=True)


def restart(p):
    old = p.pod()
    old_status = next(
        x
        for x in old["status"].get("containerStatuses", [])
        + old["status"].get("initContainerStatuses", [])
        if x["name"] == "istio-proxy"
    )
    m.owned(p.kind)
    if p.kind == "sidecar":
        m.kube(
            "exec",
            "-n",
            m.ns(p.kind),
            old["metadata"]["name"],
            "-c",
            "istio-proxy",
            "--",
            "/bin/sh",
            "-c",
            "kill -TERM 1",
            check=False,
        )
    else:
        # The recipient is a separate pod. Replacing only this owned proxy pod
        # tests a genuinely cold boot without accumulating container crash backoff.
        m.kube(
            "delete",
            "pod",
            old["metadata"]["name"],
            "-n",
            m.ns(p.kind),
            "--grace-period=10",
            "--wait=false",
        )
    deadline = time.monotonic() + 420
    while True:
        pods = m.get("pods", "-n", m.ns(p.kind), "-l", p.selector)["items"]
        if len(pods) == 1:
            new = pods[0]
            status = next(
                (
                    x
                    for x in new["status"].get("containerStatuses", [])
                    + new["status"].get("initContainerStatuses", [])
                    if x["name"] == "istio-proxy"
                ),
                {},
            )
            if (
                status.get("ready")
                and status.get("containerID") != old_status["containerID"]
                and (
                    (
                        p.kind == "sidecar"
                        and new["metadata"]["uid"] == old["metadata"]["uid"]
                        and status["restartCount"] > old_status["restartCount"]
                    )
                    or (
                        p.kind != "sidecar"
                        and new["metadata"]["uid"] != old["metadata"]["uid"]
                    )
                )
            ):
                break
        assert time.monotonic() < deadline, (
            "Owned proxy restart did not complete within bounded kubelet backoff allowance"
        )
        time.sleep(2)
    print(p.name + " old proxy process and connections replaced", flush=True)
