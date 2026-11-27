"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import json
import time
from profiles import Profile, selected_profiles
from raw_probes import raw_probe


def h2(p, scenario):
    pod = p.pod()
    dest = p.destination()
    target = None
    port = 8080
    if p.kind == "ambient":
        target = dest
        dest = m.get(
            "services",
            "-n",
            m.ns(p.kind),
            "-l",
            "gateway.networking.k8s.io/gateway-name=waypoint",
        )["items"][0]["spec"]["clusterIP"]
        port = 15008
    args = {
        "destination": dest,
        "port": port,
        "expected_namespace": m.ns(p.kind),
        "expected_service_account": pod["spec"]["serviceAccountName"],
        "target": target,
    }
    script = "import sys,types,json\nsys.path.insert(0,'/tools/h2.zip')\n"
    for name, file in [
        ("probe", "tests/host/h2_probe.py"),
        ("transport", "tests/mesh/transport.py"),
    ]:
        script += (
            name
            + "=types.ModuleType("
            + repr(name)
            + ");exec("
            + repr((m.ROOT / file).read_text())
            + ","
            + name
            + ".__dict__)\n"
        )
    script += (
        "args="
        + repr(args)
        + "\nctx=transport.context(protocol='h2')\ndef connector(_destination,_port):\n return transport.connection(ctx,**args)[1]\nprint(json.dumps(probe."
        + scenario
        + "("
        + repr(target or dest)
        + ",connector=connector)))"
    )
    return m.exec_python("sidecar", "raw-client", script)


if __name__ == "__main__":
    profiles = selected_profiles()
    for kind, gateway in profiles:
        p = Profile(kind, gateway)
        results = {}
        try:
            for scenario, timeout in [("requests", 3000), ("responses", 500)]:
                p.guard(True)
                p.install(max_active_streams=3, buffer_timeout_ms=timeout)
                p.guard(False)
                deadline = time.monotonic() + 60
                while not raw_probe(p)[0]["fixture"]:
                    assert time.monotonic() < deadline
                    time.sleep(3)
                before = m.stats(kind)
                protocol = p.h2_count()
                report = h2(p, scenario)
                after = m.stats(kind)
                report["checks"]["recipient_header_delta_matches"] = (
                    after - before == report["expected_recipient_headers"]
                )
                report["checks"]["http2_observed_at_filter_listener"] = (
                    p.h2_count() > protocol
                )
                results[scenario] = report["checks"]
                (m.PRIVATE / ("h2-auth-" + p.name + ".json")).write_text(
                    json.dumps(results, indent=2)
                )
                print(p.name + "-" + scenario, json.dumps(report["checks"]), flush=True)
                assert all(report["checks"].values()), (
                    "Authenticated H2 acceptance failed"
                )
        finally:
            p.guard(True)
            p.install()
