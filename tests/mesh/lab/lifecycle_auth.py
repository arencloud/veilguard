"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import json
import time
from profiles import Profile, selected_profiles
from raw_probes import raw_probe
from identity import tls_preflight
from verify import verify
from maintenance import health, network_barrier, wait_barrier, restart
import traffic
from worker_identity import workers


def phase(p, value):
    m.apply(
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": m.metadata("veilguard-maintenance", p.kind),
            "data": {"phase": value},
        }
    )


def sealed(p):
    phase(p, "sealed")
    deadline = time.monotonic() + 30
    doc = p.plugin("back")
    name = doc["metadata"]["name"]
    while True:
        r = m.kube(
            "delete",
            "wasmplugin",
            name,
            "-n",
            m.ns(p.kind),
            "--dry-run=server",
            check=False,
        )
        if r.returncode and "VeilGuard pair is sealed" in r.stderr:
            break
        assert time.monotonic() < deadline, "Admission seal did not converge"
        time.sleep(1)
    update = m.get("wasmplugin", name, "-n", m.ns(p.kind))
    update["metadata"].setdefault("annotations", {})["veilguard.dev/probe"] = (
        "synthetic"
    )
    r = m.kube("replace", "--dry-run=server", "-f", "-", doc=update, check=False)
    assert r.returncode and "VeilGuard pair is sealed" in r.stderr
    doc["metadata"]["name"] = "synthetic-seal-probe"
    r = m.kube("create", "--dry-run=server", "-f", "-", doc=doc, check=False)
    assert r.returncode and "VeilGuard pair is sealed" in r.stderr
    print(
        p.name + " native admission rejects plugin create/update/delete while sealed",
        flush=True,
    )


def positive(p):
    deadline = time.monotonic() + 60
    while True:
        if all(x["fixture"] for x in raw_probe(p, count=8, parallel=4, resume=True)):
            return
        assert time.monotonic() < deadline, (
            "Restored identity/body positive did not converge"
        )
        time.sleep(2)


def close(p):
    p.guard(True)
    network_barrier(p, True)
    wait_barrier(p)
    restart(p)
    wait_barrier(p)
    phase(p, "maintenance")


def reopen(p, accept=True):
    verify(p.kind, p.gateway)
    tls_preflight(p)
    sealed(p)
    network_barrier(p, False)
    deadline = time.monotonic() + 45
    while not health(p)["ready"]:
        assert time.monotonic() < deadline
        time.sleep(1)
    p.guard(False)
    if accept:
        positive(p)
    else:
        deadline = time.monotonic() + 60
        while True:
            before = workers(p)
            samples = raw_probe(p, count=32, parallel=4)
            after = workers(p)
            if all(
                x.get("guest_deny_mode")
                and not x["protected_header"]
                and x["body_is_sanitized"]
                for x in samples
            ) and all(after[k] - before[k] >= 2 for k in before):
                break
            assert time.monotonic() < deadline, (
                "Desired deny policy did not reach both workers"
            )
            time.sleep(2)


def active_chains(dump):
    chains = {}

    def walk(value):
        if isinstance(value, dict):
            if "http_filters" in value and "stat_prefix" in value:
                chains[value["stat_prefix"]] = {
                    f["name"] for f in value["http_filters"]
                }
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    listeners = next(
        x for x in dump["configs"] if x["@type"].endswith("ListenersConfigDump")
    )
    for entry in listeners.get("dynamic_listeners", []):
        walk(entry.get("active_state", {}))
    return chains


def selected_chains(p):
    dump = json.loads(p.agent("GET", "config_dump"))
    extensions = next(
        x for x in dump["configs"] if x["@type"].endswith("EcdsConfigDump")
    )
    names = {x["ecds_filter"]["name"] for x in extensions.get("ecds_filters", [])}
    assert len(names) == 2
    prefixes = {
        prefix for prefix, filters in active_chains(dump).items() if names <= filters
    }
    assert prefixes
    return names, prefixes


def filter_free(p, names, prefixes):
    deadline = time.monotonic() + 60
    while True:
        chains = active_chains(json.loads(p.agent("GET", "config_dump")))
        if prefixes <= chains.keys() and all(
            not names.intersection(chains[prefix]) for prefix in prefixes
        ):
            return
        assert time.monotonic() < deadline, (
            "Filter-free active application chain was not observed"
        )
        time.sleep(1)


def run(p):
    phase(p, "maintenance")
    p.install()
    tls_preflight(p)
    p.guard(False)
    positive(p)
    assert health(p)["ready"]
    names, prefixes = selected_chains(p)
    before = traffic.start(p)
    sealed(p)
    for revision in ("lab-upgrade", "lab-1"):
        close(p)
        name = p.plugin("back")["metadata"]["name"]
        m.kube("delete", "wasmplugin", name, "-n", m.ns(p.kind))
        if revision == "lab-upgrade":
            m.kube(
                "delete",
                "wasmplugin",
                p.plugin("front")["metadata"]["name"],
                "-n",
                m.ns(p.kind),
            )
            restart(p)
            wait_barrier(p)
            filter_free(p, names, prefixes)
        assert all(
            not x["fixture"] and not x["protected_header"] and x["body_is_sanitized"]
            for x in raw_probe(p, count=4, parallel=4)
        )
        for role in ("back", "front"):
            doc = p.plugin(role)
            doc["spec"]["pluginConfig"]["pair"]["revision"] = revision
            doc["spec"]["pluginConfig"]["mode"] = (
                "deny" if revision == "lab-upgrade" else "synthetic_probe"
            )
            m.apply(doc)
        time.sleep(2)
        reopen(p, accept=revision == "lab-1")
        print(
            p.name
            + " "
            + ("upgrade" if revision == "lab-upgrade" else "rollback")
            + " verified desired authenticated policy",
            flush=True,
        )
    result = traffic.stop(p, before)
    result.update(
        {
            "sealed_mutations_rejected": True,
            "barrier_independently_verified": True,
            "old_connections_terminated": True,
            "missing_holder_contained": True,
            "filter_free_startup_contained": True,
            "upgrade_deny_on_both_workers": True,
            "rollback_accepts": True,
            "two_workers_configured": True,
        }
    )
    (m.PRIVATE / ("lifecycle-auth-" + p.name + ".json")).write_text(
        json.dumps(result, indent=2)
    )
    print(p.name + " continuous lifecycle", json.dumps(result), flush=True)
    p.guard(True)


if __name__ == "__main__":
    profiles = selected_profiles()
    for kind, gateway in profiles:
        run(Profile(kind, gateway))
