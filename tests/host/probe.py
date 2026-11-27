"""Bounded synthetic HTTP observer; preserve evidence even when a stream resets.

Only fixed classifications and counters are returned. Never return headers,
addresses, response text, exception messages, or caller identities.
"""
import http.client

FIXTURE = b'{"fixture":"veilguard-phase1"}'
LIMIT = 8192


def observe(destination, port=8080, path="/safe", body=FIXTURE, timeout=4, chunked=False):
    connection = http.client.HTTPConnection(destination, port, timeout=timeout)
    status, protected, failed = 0, False, False
    received = bytearray()
    try:
        connection.request("POST", path, body=[body[:1], body[1:]] if chunked else body,
                           headers={"Content-Type": "application/json"}, encode_chunked=chunked)
        response = connection.getresponse()
        # Record headers BEFORE reading a body that may time out or reset.
        status = response.status
        protected = response.getheader("x-lab-protected") is not None
        while len(received) <= LIMIT:
            part = response.read1(LIMIT + 1 - len(received))
            if not part:
                failed = response.length not in (None, 0)
                break
            received.extend(part)
        if len(received) > LIMIT:
            failed = True
    except http.client.IncompleteRead as error:
        received.extend(error.partial[:LIMIT + 1 - len(received)])
        failed = True
    except (OSError, http.client.HTTPException):
        failed = True
    finally:
        connection.close()
    data = bytes(received)
    sanitized = data in (b"", b"veilguard: blocked\n", b"RBAC: access denied") or (
        data.startswith(b"upstream connect error or disconnect/reset before headers.")
        and b'{"fixture"' not in data
    )
    return {"status": status, "fixture": data == FIXTURE, "protected_header": protected,
            "body_is_sanitized": sanitized, "observed_body_bytes": len(data),
            "transport_error": failed}
