"""Authenticated candidate upgrade, JSON enforcement and pinned v0.1.0 rollback."""

import json
import time

import lab as m
from profiles import Profile, selected_profiles
from lifecycle_auth import close, sealed
from maintenance import health, network_barrier, wait_barrier
from identity import tls_preflight
from worker_identity import workers
from raw_probes import raw_probe

PAYLOAD = b'{"customer":{"name":"Example","email":true},"count":2}'


def open_pair(p):
    tls_preflight(p)
    sealed(p)
    network_barrier(p, False)
    deadline = time.monotonic() + 60
    while not health(p)["ready"]:
        assert time.monotonic() < deadline
    p.guard(False)


def exercise_workers(p, candidate):
    options = dict(path="/replacement", body=PAYLOAD) if candidate else {}
    field = "edited" if candidate else "fixture"
    # Allow auth-policy removal to converge before starting the measured batch.
    deadline = time.monotonic() + 60
    while not raw_probe(p, **options)[0].get(field):
        assert time.monotonic() < deadline, "Expected representation did not converge"
    before = workers(p)
    batch = raw_probe(
        p, count=32, parallel=4, resume=True, version="TLSv1_3", **options
    )
    after = workers(p)
    assert all(
        r["status"] == 200 and r.get(field) and not r["transport_error"] for r in batch
    )
    assert sum(r["session_reused"] for r in batch) == 31
    assert all(after[k] - before[k] >= 2 for k in before)


def configuration():
    doc = json.loads((m.ROOT / "examples/phase2/block-policy.json").read_text())
    base = doc["routes"].pop()
    for path in ("/replacement", "/chunked-replacement", "/replacement-invalid"):
        for direction in ("request", "response"):
            detectors = (
                base["block_on"]
                if direction == "request" or path == "/chunked-replacement"
                else ["private_key_marker"]
            )
            doc["routes"].append(
                dict(
                    base,
                    path=path,
                    id=path[1:] + "-" + direction,
                    direction=direction,
                    block_on=detectors,
                )
            )
    return dict(
        schema_version="phase2.removal-alpha1",
        mode="json_removal",
        max_body_bytes=4096,
        direction="both",
        policy=doc,
    )


def run(p):
    baseline = json.loads((m.PRIVATE / "artifact.json").read_text())
    candidate = json.loads((m.ROOT / "tests/mesh/phase2-candidate.json").read_text())
    assert health(p)["ready"], (
        "Establish a positive health baseline before closing the independent barrier"
    )
    close(p)
    p.install(artifact=baseline)
    open_pair(p)
    exercise_workers(p, False)
    close(p)
    p.install(artifact=candidate, **configuration())
    open_pair(p)
    exercise_workers(p, True)
    before = m.stats(p.kind)
    for payload in (
        PAYLOAD.replace(b"true", b'"sample@example.invalid"'),
        PAYLOAD.replace(b"true", b'0,"email":1'),
    ):
        record = raw_probe(p, path="/replacement", body=payload, chunked=True)[0]
        assert (
            record["status"] == 403
            and record["body_is_sanitized"]
            and not record["protected_header"]
        )
    assert m.stats(p.kind) == before
    for path in ("/chunked-replacement", "/replacement-invalid"):
        record = raw_probe(p, path=path, body=PAYLOAD)[0]
        assert (
            "error_type" not in record
            and record["status"] != 200
            and not record["protected_header"]
        )
        assert record["body_is_sanitized"] and not record.get("edited")
    assert m.stats(p.kind) == before + 2
    close(p)
    p.install(artifact=baseline)
    open_pair(p)
    exercise_workers(p, False)
    # Isolate a finished gateway before changing namespace-scoped admission for its sibling.
    p.guard(True)
    network_barrier(p, True)
    wait_barrier(p)
    (m.PRIVATE / ("phase2-" + p.name + ".json")).write_text(
        json.dumps(
            {
                "candidate_positive": 32,
                "candidate_resumed": 31,
                "two_workers": True,
                "requests_denied_before_recipient": 2,
                "responses_withheld": 2,
                "baseline_positive": 32,
                "rollback_positive": 32,
            }
        )
    )
    print(p.name + " candidate and rollback verified", flush=True)


if __name__ == "__main__":
    for kind, gateway in selected_profiles():
        run(Profile(kind, gateway))
