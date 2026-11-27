"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import json
import time
from profiles import Profile, selected_profiles
from raw_probes import raw_probe
from identity import tls_preflight


def denied(r):
    return (
        r["status"] != 200
        and not r["fixture"]
        and not r["protected_header"]
        and r["body_is_sanitized"]
    )


def run(p):
    p.install()
    tls_preflight(p)
    p.guard(False)
    deadline = time.monotonic() + 60
    while not raw_probe(p)[0]["fixture"]:
        assert time.monotonic() < deadline
        time.sleep(2)
    report = {}
    before = m.stats(p.kind)
    for name, body, chunked in [
        ("late_byte", b'{"fixture":"veilguard-phase1"!', False),
        ("empty", b"", False),
        ("oversized", b"x" * 65, False),
        ("chunked_late_byte", b'{"fixture":"veilguard-phase1"!', True),
    ]:
        report[name] = all(denied(x) for x in raw_probe(p, body=body, chunked=chunked))
    report["negative_requests_zero_recipient_headers"] = m.stats(p.kind) == before
    report["valid_chunked_request"] = raw_probe(p, chunked=True)[0]["fixture"]
    for path in ("/blocked", "/chunked-blocked", "/oversized", "/empty", "/slow"):
        report["response_" + path[1:].replace("-", "_")] = all(
            denied(x) for x in raw_probe(p, path=path)
        )
    report["valid_chunked_response"] = raw_probe(p, path="/chunked-safe")[0]["fixture"]
    before = m.stats(p.kind)
    negative = raw_probe(p, count=2, client_certificate=False)
    report["missing_client_certificate_denied"] = all(denied(x) for x in negative)
    report["unauthenticated_zero_recipient_headers"] = m.stats(p.kind) == before
    report["restoration_positive"] = all(
        x["fixture"] for x in raw_probe(p, count=4, parallel=4)
    )
    (m.PRIVATE / ("body-auth-" + p.name + ".json")).write_text(
        json.dumps(report, indent=2)
    )
    print(p.name + " authenticated body matrix", json.dumps(report), flush=True)
    assert all(report.values()), "Authenticated body matrix failed"
    p.guard(True)


if __name__ == "__main__":
    profiles = selected_profiles()
    for kind, gateway in profiles:
        run(Profile(kind, gateway))
