"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

from pathlib import Path
import json, subprocess, time, uuid, os

if not __debug__:
    raise RuntimeError("Lab checks require Python assertions")

ROOT = Path(__file__).resolve().parents[3]
PRIVATE = Path(os.environ["VEILGUARD_LAB_DIR"]).resolve()
assert PRIVATE.is_relative_to(ROOT / "tmp") and PRIVATE.is_dir()
os.chmod(PRIVATE, 0o700)
CONTEXT = (PRIVATE / "context").read_text().strip()
STATE_PATH = PRIVATE / "state.json"
if STATE_PATH.exists():
    STATE = json.loads(STATE_PATH.read_text())
else:
    control = json.loads((PRIVATE / "control.out").read_text())["items"][0]
    token = uuid.uuid4().hex[:8]
    STATE = {
        "id": token,
        "revision": control["status"]["activeRevisionName"],
        "namespaces": {
            x: "vg-pair-" + token + "-" + x
            for x in ("sidecar", "ambient", "plain", "gateway")
        },
    }
    STATE_PATH.write_text(json.dumps(STATE))
OWNER = "veilguard.dev/lab"
IMAGE = "python:3.13-alpine@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e"


def kube(*args, doc=None, check=True, timeout=45):
    r = subprocess.run(
        ["kubectl", "--context", CONTEXT, "--request-timeout=30s", *args],
        input=json.dumps(doc) if doc is not None else None,
        text=True,
        capture_output=True,
        timeout=timeout,
    )
    with (PRIVATE / "operations.log").open("a") as log:
        log.write(r.stdout + r.stderr + "\n")
    if check and r.returncode:
        raise RuntimeError("Cluster operation failed; diagnostics retained privately")
    return r


def get(*args):
    # Retry only read-only API transport operations, never unknown mutations or
    # probe executions whose side effects may already have happened.
    for attempt in range(3):
        try:
            return json.loads(kube("get", *args, "-o", "json").stdout)
        except (RuntimeError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise
            time.sleep(1)


def ns(kind):
    return STATE["namespaces"][kind]


def metadata(name, kind=None):
    result = {"name": name, "labels": {OWNER: STATE["id"]}}
    if kind:
        result["namespace"] = ns(kind)
    return result


def owned(kind):
    assert get("namespace", ns(kind))["metadata"]["labels"].get(OWNER) == STATE["id"], (
        "Ownership check failed"
    )


def apply(doc):
    allowed = {
        "Namespace",
        "ConfigMap",
        "Deployment",
        "Service",
        "AuthorizationPolicy",
        "PeerAuthentication",
        "DestinationRule",
        "Gateway",
        "HTTPRoute",
        "NetworkPolicy",
        "WasmPlugin",
        "PodDisruptionBudget",
    }
    assert doc["kind"] in allowed, (
        "Resource kind is outside the isolated lab mutation scope"
    )
    doc.pop("status", None)
    for key in ("resourceVersion", "managedFields", "uid", "creationTimestamp"):
        doc["metadata"].pop(key, None)
    namespace = doc["metadata"].get("namespace")
    if namespace:
        kind = next(k for k, v in STATE["namespaces"].items() if v == namespace)
        owned(kind)
    else:
        assert (
            doc["kind"] == "Namespace"
            and doc["metadata"]["name"] in STATE["namespaces"].values()
        )
        r = kube("get", "namespace", doc["metadata"]["name"], "-o", "json", check=False)
        if r.returncode == 0:
            assert json.loads(r.stdout)["metadata"]["labels"].get(OWNER) == STATE["id"]
        elif "NotFound" not in r.stderr:
            raise RuntimeError("Cannot verify namespace ownership")
    kube("apply", "-f", "-", doc=doc)


def namespace(kind):
    meta = metadata(ns(kind))
    labels = meta["labels"]
    if kind in ("sidecar", "gateway"):
        labels["istio.io/rev"] = STATE["revision"]
    selectors = json.loads((PRIVATE / "control.out").read_text())["items"][0]["spec"][
        "values"
    ]["meshConfig"]["discoverySelectors"]
    labels.update(
        next(
            x["matchLabels"]
            for x in selectors
            if x.get("matchLabels")
            and "kubernetes.io/metadata.name" not in x["matchLabels"]
        )
    )
    if kind == "ambient":
        labels.update(
            {"istio.io/dataplane-mode": "ambient", "istio.io/use-waypoint": "waypoint"}
        )
    apply({"apiVersion": "v1", "kind": "Namespace", "metadata": meta})
    # Keep counters and test producers stable across voluntary descheduling.
    # Namespace deletion during explicit cleanup is not blocked by this budget.
    apply(
        {
            "apiVersion": "policy/v1",
            "kind": "PodDisruptionBudget",
            "metadata": metadata("veilguard-test-evidence", kind),
            "spec": {"minAvailable": "100%", "selector": {}},
        }
    )


def policy(kind, name, spec):
    apply(
        {
            "apiVersion": "security.istio.io/v1",
            "kind": "AuthorizationPolicy",
            "metadata": metadata(name, kind),
            "spec": spec,
        }
    )


def target(kind):
    return (
        {
            "targetRefs": [
                {
                    "group": "gateway.networking.k8s.io",
                    "kind": "Gateway",
                    "name": "waypoint",
                }
            ]
        }
        if kind == "ambient"
        else {"selector": {"matchLabels": {"app": "fixture", OWNER: STATE["id"]}}}
    )


def guard(kind, enabled=True):
    owned(kind)
    if enabled:
        policy(
            kind, "enrollment-guard", {**target(kind), "action": "DENY", "rules": [{}]}
        )
    else:
        kube(
            "delete",
            "authorizationpolicy",
            "enrollment-guard",
            "-n",
            ns(kind),
            "--ignore-not-found",
        )


def workloads(kind):
    apply(
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": metadata("fixture", kind),
            "data": {"fixture.py": (ROOT / "tests/host/fixture.py").read_text()},
        }
    )
    for name in ("fixture", "client"):
        labels = {"app": name, OWNER: STATE["id"]}
        if kind == "gateway":
            labels["sidecar.istio.io/inject"] = "false" if name == "fixture" else "true"
        container = {
            "name": "fixture",
            "image": IMAGE,
            "command": ["python", "/fixture/fixture.py", "--ipv6"]
            if name == "fixture"
            else ["python", "-c", "import time; time.sleep(28800)"],
            "securityContext": {
                "allowPrivilegeEscalation": False,
                "capabilities": {"drop": ["ALL"]},
                "runAsNonRoot": True,
                "seccompProfile": {"type": "RuntimeDefault"},
            },
            "resources": {
                "requests": {"cpu": "25m", "memory": "32Mi"},
                "limits": {"cpu": "250m", "memory": "128Mi"},
            },
        }
        spec = {"automountServiceAccountToken": False, "containers": [container]}
        if name == "fixture":
            container["ports"] = [{"containerPort": 8080}]
            container["volumeMounts"] = [
                {"name": "fixture", "mountPath": "/fixture", "readOnly": True}
            ]
            spec["volumes"] = [{"name": "fixture", "configMap": {"name": "fixture"}}]
        apply(
            {
                "apiVersion": "apps/v1",
                "kind": "Deployment",
                "metadata": metadata(name, kind),
                "spec": {
                    "replicas": 1,
                    "selector": {"matchLabels": labels},
                    "template": {
                        "metadata": {
                            "labels": labels,
                            "annotations": {
                                "proxy.istio.io/config": json.dumps(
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
                            },
                        },
                        "spec": spec,
                    },
                },
            }
        )
    apply(
        {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": metadata("fixture", kind),
            "spec": {
                "type": "ClusterIP",
                "selector": {"app": "fixture", OWNER: STATE["id"]},
                "ports": [{"name": "http", "port": 8080, "targetPort": 8080}],
            },
        }
    )


def setup():
    for kind in ("sidecar", "ambient"):
        namespace(kind)
        guard(kind)
        apply(
            {
                "apiVersion": "security.istio.io/v1",
                "kind": "PeerAuthentication",
                "metadata": metadata("strict", kind),
                "spec": {"mtls": {"mode": "STRICT"}},
            }
        )
        if kind == "ambient":
            meta = metadata("waypoint", kind)
            meta["labels"].update(
                {"istio.io/rev": STATE["revision"], "istio.io/waypoint-for": "service"}
            )
            apply(
                {
                    "apiVersion": "gateway.networking.k8s.io/v1",
                    "kind": "Gateway",
                    "metadata": meta,
                    "spec": {
                        "gatewayClassName": "istio-waypoint",
                        "listeners": [
                            {"name": "mesh", "port": 15008, "protocol": "HBONE"}
                        ],
                    },
                }
            )
        else:
            apply(
                {
                    "apiVersion": "networking.istio.io/v1",
                    "kind": "DestinationRule",
                    "metadata": metadata("fixture-mtls", kind),
                    "spec": {
                        "host": "fixture." + ns(kind) + ".svc.cluster.local",
                        "trafficPolicy": {"tls": {"mode": "ISTIO_MUTUAL"}},
                    },
                }
            )
        workloads(kind)
    print(
        "Isolated sidecar and ambient fixtures created behind deny barriers.",
        flush=True,
    )


def ready(kind):
    deploys = get("deployments", "-n", ns(kind))["items"]
    return bool(deploys) and all(
        x.get("status", {}).get("availableReplicas", 0) >= 1 for x in deploys
    )


def wait_ready():
    deadline = time.monotonic() + 180
    while not all(ready(k) for k in ("sidecar", "ambient")):
        if time.monotonic() > deadline:
            for k in ("sidecar", "ambient"):
                kube("get", "events", "-n", ns(k), "-o", "json", check=False)
            raise RuntimeError(
                "Lab readiness timed out; diagnostics retained privately"
            )
        time.sleep(3)
    print("Isolated fixture deployments are ready.", flush=True)


JOB_INSTANCES = {}
JOB_TRANSPORT_RETRIES = 0


def exec_python(kind, app, script):
    global JOB_TRANSPORT_RETRIES
    deadline = time.monotonic() + 30
    while True:
        pods = get("pods", "-n", ns(kind), "-l", "app=" + app)["items"]
        ready = [
            x
            for x in pods
            if x["status"]["phase"] == "Running"
            and not x["metadata"].get("deletionTimestamp")
            and any(
                c["type"] == "Ready" and c["status"] == "True"
                for c in x["status"].get("conditions", [])
            )
        ]
        if len(ready) == 1:
            break
        assert time.monotonic() < deadline, "Expected one ready owned probe workload"
        time.sleep(1)
    pod = ready[0]
    container = next(
        x for x in pod["status"]["containerStatuses"] if x["name"] == "fixture"
    )
    key = (pod["metadata"]["uid"], container["containerID"])
    helper = (ROOT / "tests/mesh/job.py").read_text()
    nonce = uuid.uuid4().hex
    deadline = time.monotonic() + 120

    def same_process():
        current = get("pod", pod["metadata"]["name"], "-n", ns(kind))
        status = next(
            x for x in current["status"]["containerStatuses"] if x["name"] == "fixture"
        )
        assert (current["metadata"]["uid"], status["containerID"]) == key, (
            "Probe process was replaced; job cannot be replayed"
        )

    def invoke(code):
        r = kube(
            "exec",
            "-n",
            ns(kind),
            pod["metadata"]["name"],
            "-c",
            "fixture",
            "--",
            "python",
            "-c",
            helper + "\n" + code,
            timeout=35,
        )
        return json.loads(r.stdout)

    while key not in JOB_INSTANCES:
        same_process()
        try:
            report = invoke("print(json.dumps({'instance':instance()}))")
            assert len(report["instance"]) == 32
            JOB_INSTANCES[key] = report["instance"]
        except (RuntimeError, subprocess.TimeoutExpired):
            assert time.monotonic() < deadline, "Private job bootstrap transport failed"
            time.sleep(1)
    code = (
        "launch("
        + repr(script)
        + ","
        + repr(nonce)
        + ",expected_instance="
        + repr(JOB_INSTANCES[key])
        + ")"
    )
    while True:
        same_process()
        try:
            report = invoke(code)
        except (RuntimeError, subprocess.TimeoutExpired):
            # The SAME nonce recovers a lost result without rerunning the probe.
            JOB_TRANSPORT_RETRIES += 1
            assert time.monotonic() < deadline, "Private job transport did not recover"
            time.sleep(1)
            continue
        if report.get("complete"):
            assert report.get("exit_code") == 0, (
                "Synthetic pod job failed; diagnostics remain in the owned pod"
            )
            return json.loads(report["output"])
        assert time.monotonic() < deadline, "Synthetic pod job did not complete"
        time.sleep(1)


def stats(kind):
    return exec_python(
        kind,
        "fixture",
        "import json,urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8080/stats').read().decode())",
    ).get("received_headers", 0)


def request(
    kind, body='{"fixture":"veilguard-phase1"}', path="/safe", destination=None
):
    script = """import http.client,json
try:
 c=http.client.HTTPConnection(%r,8080,timeout=5)
 c.request('POST',%r,body=%r.encode(),headers={'Content-Type':'application/json'})
 r=c.getresponse(); b=r.read(8192);h=dict(r.getheaders())
 print(json.dumps({'status':r.status,'fixture':b==b'{\"fixture\":\"veilguard-phase1\"}','protected_header':any(k.lower()=='x-lab-protected' for k in h),'reason':h.get('x-veilguard-reason')}))
except Exception: print(json.dumps({'status':0,'fixture':False,'protected_header':False,'reason':None}))
""" % (
        destination or get("service", "fixture", "-n", ns(kind))["spec"]["clusterIP"],
        path,
        body,
    )
    return exec_python(kind, "client", script)


def plugin(kind, role, identity=False, revision="lab-1", mode="synthetic_probe"):
    artifact = json.loads((PRIVATE / "artifact.json").read_text())
    cfg = {
        "schema_version": "phase1.v1alpha2",
        "mode": mode,
        "direction": "both",
        "max_body_bytes": 64,
        "max_active_streams": 8,
        "buffer_timeout_ms": 1500,
        "require_peer_identity": identity,
        "identity_source": "istio_peer_principal"
        if kind == "ambient"
        else "validated_mtls_listener",
        "acknowledge_lab_only": True,
        "pair": {"role": role, "revision": revision},
    }
    spec = {
        **target(kind),
        "url": "oci://" + artifact["image"],
        "type": "HTTP",
        "phase": "STATS",
        "priority": 110 if role == "front" else 100,
        "pluginName": "veilguard-" + role,
        "failStrategy": "FAIL_CLOSE",
        "pluginConfig": cfg,
    }
    spec["match"] = [
        {
            "mode": "SERVER" if kind == "sidecar" else "CLIENT_AND_SERVER",
            "ports": [{"number": 8080}],
        }
    ]
    return {
        "apiVersion": "extensions.istio.io/v1alpha1",
        "kind": "WasmPlugin",
        "metadata": metadata("veilguard-" + role, kind),
        "spec": spec,
    }


if __name__ == "__main__":
    setup()
    wait_ready()
