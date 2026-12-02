"""Multiplexed HTTP/2 candidate traffic after the verified, isolated rollback."""

import json

import lab as m
from profiles import Profile, selected_profiles
from h2_auth import h2
from lifecycle_auth import close
from maintenance import network_barrier, wait_barrier
from phase2_auth import configuration, open_pair, PAYLOAD
from raw_probes import raw_probe
import time


def run(p):
    assert (m.PRIVATE / ("phase2-" + p.name + ".json")).is_file(), (
        "Run candidate and rollback first"
    )
    # The preceding stage leaves this proxy isolated. Verify the independent
    # barrier again before replacing its process or opening admission.
    wait_barrier(p)
    close(p)
    artifact = json.loads((m.ROOT / "tests/mesh/phase2-candidate.json").read_text())
    p.install(artifact=artifact, **configuration())
    open_pair(p)
    try:
        deadline = time.monotonic() + 60
        while not raw_probe(p, path="/replacement", body=PAYLOAD)[0].get("edited"):
            assert time.monotonic() < deadline
        before = m.stats(p.kind)
        protocol = p.h2_count()
        result = h2(p, "policy_removal")
        assert p.h2_count() > protocol, "Application HTTP/2 listener saw no traffic"
        assert m.stats(p.kind) - before == result["expected_recipient_headers"]
        assert all(result["checks"].values()), "HTTP/2 policy check failed"
    finally:
        p.guard(True)
        network_barrier(p, True)
        wait_barrier(p)
    (m.PRIVATE / ("phase2-h2-" + p.name + ".json")).write_text(
        json.dumps(result["checks"])
    )
    print(p.name + " HTTP/2 redaction, isolation and recovery verified", flush=True)


if __name__ == "__main__":
    for kind, gateway in selected_profiles():
        run(Profile(kind, gateway))
