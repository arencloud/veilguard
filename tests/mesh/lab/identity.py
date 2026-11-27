"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import json
import subprocess


def tls_preflight(p):
    dump = json.loads(p.agent("GET", "config_dump"))
    (m.PRIVATE / (p.name + "-identity-dump.json")).write_text(json.dumps(dump))
    secrets = next(
        (x for x in dump["configs"] if x["@type"].endswith("SecretsConfigDump")), {}
    )
    active = [
        x["secret"] for x in secrets.get("dynamic_active_secrets", []) if "secret" in x
    ]
    ls = next(x for x in dump["configs"] if x["@type"].endswith("ListenersConfigDump"))
    results = []

    def walk(x):
        if isinstance(x, dict):
            socket = x.get("transport_socket", {})
            cfg = socket.get("typed_config", {})
            if cfg.get("@type", "").endswith("DownstreamTlsContext"):
                common = cfg["common_tls_context"]
                sds = common.get("validation_context_sds_secret_config") or common.get(
                    "combined_validation_context", {}
                ).get("validation_context_sds_secret_config")
                envelope = {"transport_socket": socket}
                if sds:
                    envelope["validation_secret"] = next(
                        (s for s in active if s.get("name") == sds["name"]), None
                    )
                r = subprocess.run(
                    ["target/debug/veilguard", "tls-check"],
                    input=json.dumps(envelope),
                    text=True,
                    capture_output=True,
                )
                results.append(r.returncode == 0)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    for entry in ls.get("dynamic_listeners", []):
        walk(entry.get("active_state", {}))
    assert results and all(results), "Required TLS preflight failed"
    return len(results)
