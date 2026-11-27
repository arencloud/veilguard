#!/usr/bin/env python3
"""Synthetic mutual-TLS listener contract, including explicit session resumption.

No cluster or registry credentials are read. PKI and diagnostics remain private.
"""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import socket
import ssl
import subprocess
import traceback

spec = importlib.util.spec_from_file_location(
    "paired", Path(__file__).with_name("test-paired-host.py")
)
paired = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paired)
host = paired.host


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    lab = host.Lab(args.image)
    module_hash = hashlib.sha256(
        (host.ROOT / "dist/veilguard-paired.wasm").read_bytes()
    ).hexdigest()
    try:
        lab.start()
        lab.certificates()
        configs = [
            paired.policy(
                role,
                require_peer_identity=True,
                identity_source="validated_mtls_listener",
            )
            for role in ("front", "back")
        ]
        port = paired.proxy(
            lab,
            host.ROOT / "dist/veilguard-paired.wasm",
            *configs,
            tls=True,
            require_client_certificate=True,
        )
        config_file = lab.temp / (lab.proxy_names[port] + ".json")
        socket_config = json.loads(config_file.read_text())["static_resources"][
            "listeners"
        ][0]["filter_chains"][0]["transport_socket"]
        result = subprocess.run(
            [str(host.ROOT / "target/debug/veilguard"), "tls-check"],
            input=json.dumps({"transport_socket": socket_config}),
            text=True,
            capture_output=True,
            timeout=5,
        )
        assert result.returncode == 0, "Mandatory client-TLS preflight failed"
        assert (
            host.request(port, body=host.FIXTURE, tls_context=lab.tls_client("client"))[
                2
            ]
            == host.FIXTURE
        )
        for version in (ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3):
            context = lab.tls_client("client")
            context.minimum_version = version
            context.maximum_version = version
            session = None
            for index in range(4):
                # Obtain the session AFTER reading the response so TLS 1.3
                # NewSessionTicket messages have actually been processed.
                import http.client

                with socket.create_connection(("127.0.0.1", port), timeout=4) as raw:
                    with context.wrap_socket(
                        raw, server_hostname="127.0.0.1", session=session
                    ) as tls:
                        assert tls.session_reused == (index > 0), (
                            "Handshake did not follow the requested resumption path"
                        )
                        c = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
                        c.sock = tls
                        c.request(
                            "POST",
                            "/safe",
                            body=host.FIXTURE,
                            headers={"Content-Type": "application/json"},
                        )
                        response = c.getresponse()
                        assert (
                            response.status == 200 and response.read() == host.FIXTURE
                        )
                        session = tls.session
            print(
                "Verified mandatory client TLS: full and resumed " + version.name,
                flush=True,
            )
        before = lab.received()
        for client in (None, "no-spiffe"):
            try:
                result = host.request(
                    port,
                    body=host.FIXTURE,
                    tls_context=lab.tls_client(client),
                    headers={
                        "x-forwarded-client-cert": "spiffe://example.invalid/ns/synthetic/sa/client"
                    },
                )
            except (ssl.SSLError, ConnectionError):
                pass  # Certificate-required TLS can reject before HTTP exists.
            else:
                host.denied(result)
        # A client certificate from a different synthetic CA must fail at TLS.
        other = host.Lab(args.image)
        other.certificates()
        context = lab.tls_client()
        context.load_cert_chain(other.tls / "client.pem", other.tls / "client.key")
        try:
            result = host.request(port, body=host.FIXTURE, tls_context=context)
        except (ssl.SSLError, ConnectionError):
            pass
        else:
            host.denied(result)
        assert lab.received() == before, "Unauthenticated request reached recipient"
        assert (
            host.request(port, body=host.FIXTURE, tls_context=lab.tls_client("client"))[
                2
            ]
            == host.FIXTURE
        )
        print(
            "Verified missing certificate, non-SPIFFE certificate, foreign CA, forged header, and recovery",
            flush=True,
        )
        summary = {
            "wasm_sha256": module_hash,
            "tls12_full_and_three_resumed_sessions": True,
            "tls13_full_and_three_resumed_sessions": True,
            "missing_certificate_denied": True,
            "non_spiffe_certificate_denied": True,
            "foreign_ca_denied": True,
            "forged_identity_header_does_not_authenticate": True,
            "negative_recipient_headers": 0,
            "recovery_accepts": True,
        }
        (lab.temp / "listener-identity-summary.json").write_text(
            json.dumps(summary, indent=2)
        )
    except Exception:
        (lab.temp / "listener-identity-failure.log").write_text(traceback.format_exc())
        raise SystemExit(
            "Listener identity test failed; diagnostics retained privately"
        ) from None
    finally:
        lab.close()


if __name__ == "__main__":
    main()
