"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import json
import time
import io, zipfile, base64

packages = next((m.ROOT / ".tools/host-tests/lib").glob("python*/site-packages"))
stream = io.BytesIO()
with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
    for name in ("h2", "hpack", "hyperframe"):
        for f in (packages / name).rglob("*.py"):
            z.write(f, str(f.relative_to(packages)))
assert len(stream.getvalue()) < 700000
m.apply(
    {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": m.metadata("probe-tools", "sidecar"),
        "binaryData": {"h2.zip": base64.b64encode(stream.getvalue()).decode()},
    }
)
d = m.get("deployment", "client", "-n", m.ns("sidecar"))
d["metadata"] = m.metadata("raw-client", "sidecar")
labels = {"app": "raw-client", m.OWNER: m.STATE["id"]}
d["spec"]["selector"] = {"matchLabels": labels}
d["spec"]["template"]["metadata"]["labels"] = labels
ann = d["spec"]["template"]["metadata"].setdefault("annotations", {})
ann.update(
    {
        "traffic.sidecar.istio.io/includeInboundPorts": "",
        "traffic.sidecar.istio.io/includeOutboundIPRanges": "",
        "proxy.istio.io/config": json.dumps(
            {"proxyMetadata": {"OUTPUT_CERTS": "/etc/istio-output-certs"}}
        ),
        "sidecar.istio.io/userVolumeMount": json.dumps(
            [{"name": "probe-certs", "mountPath": "/etc/istio-output-certs"}]
        ),
    }
)
spec = d["spec"]["template"]["spec"]
# The shared TLS/HBONE producer needs headroom for concurrent acceptance suites.
spec["containers"][0]["resources"]["requests"]["cpu"] = "250m"
spec["containers"][0]["resources"]["limits"]["cpu"] = "1"
spec["volumes"] = [
    {"name": "probe-certs", "emptyDir": {"medium": "Memory"}},
    {"name": "probe-tools", "configMap": {"name": "probe-tools"}},
]
spec["containers"][0]["volumeMounts"] = [
    {"name": "probe-certs", "mountPath": "/certs", "readOnly": True},
    {"name": "probe-tools", "mountPath": "/tools", "readOnly": True},
]
m.apply(d)
deadline = time.monotonic() + 180
while True:
    try:
        r = m.exec_python(
            "sidecar",
            "raw-client",
            "from pathlib import Path;import json;print(json.dumps({'ready':all((Path('/certs')/f).exists() and len((Path('/certs')/f).read_bytes())>0 for f in ['root-cert.pem','cert-chain.pem','key.pem'])}))",
        )
        if r["ready"]:
            break
    except (RuntimeError, StopIteration):
        pass
    assert time.monotonic() < deadline
    time.sleep(3)
print(
    "Isolated raw probe client ready; its own rotating credentials remain inside its memory volume.",
    flush=True,
)
