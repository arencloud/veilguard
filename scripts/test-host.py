#!/usr/bin/env python3
"""Isolated Docker/Envoy tests. All input is synthetic; host logs stay in tmp/.

No Kubernetes configuration is read. Use --image to test a particular host build.
The Rust application is independent of this standard-library Python test runner.
"""
import argparse
import copy
from datetime import datetime, timedelta, timezone
import http.client
import json
import os
import socket
import ssl
from pathlib import Path
import subprocess
import tempfile
import time
import traceback
import urllib.parse
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = b'{"fixture":"veilguard-phase1"}'


FIXTURE_IMAGE = "python:3.13-alpine@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e"


def config(direction="both", **overrides):
    result = dict(schema_version="phase1.v1alpha1", mode="synthetic_probe",
                  direction=direction, max_body_bytes=64, max_active_streams=8,
                  buffer_timeout_ms=500, require_peer_identity=False,
                  acknowledge_lab_only=True)
    result.update(overrides)
    return result


def envoy_config(policy, stop_iteration=True):
    return {
        "admin": {"address": {"socket_address": {"address": "0.0.0.0", "port_value": 9901}}},
        "static_resources": {
            "listeners": [{"name": "lab", "address": {"socket_address": {
                "address": "0.0.0.0", "port_value": 8080}}, "per_connection_buffer_limit_bytes": 8192,
                "filter_chains": [{"filters": [{"name": "envoy.filters.network.http_connection_manager",
                    "typed_config": {"@type": "type.googleapis.com/envoy.extensions.filters.network.http_connection_manager.v3.HttpConnectionManager",
                        "stat_prefix": "lab", "stream_idle_timeout": "5s",
                        "route_config": {"name": "lab", "virtual_hosts": [{"name": "lab", "domains": ["*"],
                            "routes": [{"match": {"prefix": "/"}, "route": {"cluster": "fixture", "timeout": "5s"}}]}]},
                        "http_filters": [
                            {"name": "envoy.filters.http.wasm", "typed_config": {
                                "@type": "type.googleapis.com/envoy.extensions.filters.http.wasm.v3.Wasm",
                                "config": {"name": "veilguard", "root_id": "veilguard", "fail_open": False,
                                    "allow_on_headers_stop_iteration": stop_iteration,
                                    "vm_config": {"vm_id": "veilguard", "runtime": "envoy.wasm.runtime.v8",
                                        "code": {"local": {"filename": "/lab/module.wasm"}}},
                                    "configuration": {"@type": "type.googleapis.com/google.protobuf.StringValue",
                                        "value": json.dumps(policy)}}}},
                            {"name": "envoy.filters.http.router", "typed_config": {
                                "@type": "type.googleapis.com/envoy.extensions.filters.http.router.v3.Router"}}]}}]}]}],
            "clusters": [{"name": "fixture", "connect_timeout": "1s", "type": "STRICT_DNS",
                "load_assignment": {"cluster_name": "fixture", "endpoints": [{"lb_endpoints": [{"endpoint": {
                    "address": {"socket_address": {"address": "fixture", "port_value": 8080}}}}]}]}}]}}


class Lab:
    def __init__(self, image, *, bounded_proxy_log=False):
        self.image = image
        self.bounded_proxy_log = bounded_proxy_log
        self.name = "veilguard-host-" + uuid.uuid4().hex[:10]
        self.containers = []
        self.dynamic = {}
        self.admin_ports = {}
        self.proxy_names = {}
        self.temp = Path(tempfile.mkdtemp(prefix="host-", dir=ROOT / "tmp"))
        self.temp.chmod(0o700)
        self.log = self.temp / "docker.log"

    def docker(self, *args, check=True):
        result = subprocess.run(["docker", *map(str, args)], capture_output=True, timeout=120)
        with self.log.open("ab") as f:
            f.write(result.stdout + result.stderr)
        if check and result.returncode:
            raise RuntimeError("Docker operation failed; inspect the private local host-test log.")
        return result.stdout.decode().strip()

    def start(self, artifact=None, *, bench_handling=False, prestarted=False):
        self.docker("network", "create", self.name)
        self.start_fixture(artifact, bench_handling=bench_handling, prestarted=prestarted)

    def start_fixture(self, artifact=None, *, bench_handling=False, prestarted=False, field_value_bytes=None):
        name = self.name + "-fixture"
        if name in self.containers:
            self.docker("rm", "-f", name)
            self.containers.remove(name)
        self.containers.append(name)
        artifact_mount = (["-v", str(artifact.resolve()) + ":/module.wasm:ro"]
                          if artifact is not None else [])
        self.docker("run", "-d", "--name", name, "--network", self.name, "--network-alias", "fixture",
                    "-p", "127.0.0.1::8080", "-v", str(ROOT / "tests/host/fixture.py") + ":/fixture.py:ro",
                    *artifact_mount,
                    FIXTURE_IMAGE,
                    "python", "/fixture.py", *(["--bench-handling"] if bench_handling else []),
                    *(["--prestarted"] if prestarted else []),
                    *(["--field-value-bytes", str(field_value_bytes)] if field_value_bytes is not None else []))
        self.fixture_port = self.port(name, 8080)
        self.wait_ready(self.fixture_port, "/stats")

    def port(self, name, port):
        return int(self.docker("port", name, str(port)).rsplit(":", 1)[1])

    def wait_ready(self, port, path):
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=0.3) as response:
                    if response.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("Lab service did not become ready; private logs retained locally.")

    def certificates(self):
        """Short-lived synthetic PKI, used only on the private Docker lab network."""
        directory = self.temp / "tls"
        directory.mkdir(mode=0o700)

        def openssl(*args):
            result = subprocess.run(["openssl", *args], cwd=directory,
                                    capture_output=True, timeout=30)
            if result.returncode:
                raise RuntimeError("Synthetic certificate generation failed")

        # Explicit extensions also satisfy Python 3.13's strict X.509 verifier.
        # Do not disable certificate validation to accommodate a test fixture.
        # Certs are issued on the host and checked in both clock domains. Start
        # five minutes earlier to tolerate VM skew while keeping a 24-hour lifetime.
        start = datetime.now(timezone.utc) - timedelta(minutes=5)
        validity = ["-startdate", start.strftime("%Y%m%d%H%M%SZ"), "-enddate",
                    (start + timedelta(days=1)).strftime("%Y%m%d%H%M%SZ")]
        (directory / "index").touch()
        (directory / "serial").write_text(uuid.uuid4().hex + "\n")
        (directory / "ca.cnf").write_text(
            "[req]\ndistinguished_name=dn\n[dn]\nCN=synthetic\n"
            "[ca]\ndefault_ca=issuer\n[issuer]\ndatabase=index\nserial=serial\nnew_certs_dir=.\n"
            "certificate=ca.pem\nprivate_key=ca.key\ndefault_md=sha256\npolicy=names\nunique_subject=no\n"
            "[names]\ncommonName=supplied\n[v3]\nbasicConstraints=critical,CA:TRUE\n"
            "keyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n")
        openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-config", "ca.cnf",
                "-subj", "/CN=VeilGuard synthetic lab CA", "-keyout", "ca.key", "-out", "ca.csr")
        sign = ["ca", "-batch", "-notext", "-config", "ca.cnf", *validity]
        openssl(*sign, "-selfsign", "-extensions", "v3", "-in", "ca.csr", "-out", "ca.pem")
        for name, san, usage in [
            ("server", "IP:127.0.0.1", "serverAuth"),
            ("client", "URI:spiffe://example.invalid/ns/synthetic/sa/client", "clientAuth"),
            ("no-spiffe", "DNS:example.invalid", "clientAuth"),
        ]:
            (directory / (name + ".ext")).write_text(
                "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
                "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n"
                "subjectAltName=" + san + "\nextendedKeyUsage=" + usage + "\n")
            openssl("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=synthetic",
                    "-keyout", name + ".key", "-out", name + ".csr")
            openssl(*sign, "-in", name + ".csr", "-extfile", name + ".ext", "-out", name + ".pem")
        self.tls = directory

    def tls_client(self, name=None):
        context = ssl.create_default_context(cafile=self.tls / "ca.pem")
        context.keylog_filename = None
        if name:
            context.load_cert_chain(self.tls / (name + ".pem"), self.tls / (name + ".key"))
        return context

    def launch_proxy(self, name, options, args):
        self.docker("run", "-d", "--name", name, *options, "--entrypoint", "/usr/local/bin/envoy", self.image, *args)

    def proxy(self, policy, wasm, stop_iteration=True, tls=False, disable_resumption=False,
              dynamic=False, workers=1, code=None, initial_extension=True, fixed_ports=False,
              http_wasm=None, http_filters=None, dynamic_index=0,
              require_client_certificate=False, memory_limit=None, cpu_limit=None, wasm_info=False,
              listener_buffer_bytes=8192, cpu_period_us=None, cpuset=None, access_log=None):
        if workers not in (1, 2):
            raise ValueError("Lab worker count must be one or two")
        cpu_args = ["--cpus", str(cpu_limit)] if cpu_limit else []
        if cpu_period_us is not None:
            if not cpu_limit or cpu_period_us <= 0:
                raise ValueError("An explicit CPU period requires a positive CPU limit and period")
            cpu_args = ["--cpu-period", str(cpu_period_us),
                        "--cpu-quota", str(int(cpu_limit * cpu_period_us))]
        if cpuset is not None:
            cpu_args.extend(["--cpuset-cpus", cpuset])
        name = self.name + "-" + str(len(self.containers))
        self.containers.append(name)
        path = self.temp / (name + ".json")
        configuration = envoy_config(policy, stop_iteration)
        configuration["static_resources"]["listeners"][0]["per_connection_buffer_limit_bytes"] = listener_buffer_bytes
        hcm = configuration["static_resources"]["listeners"][0]["filter_chains"][0]["filters"][0]["typed_config"]
        if access_log is not None:
            hcm["access_log"] = [access_log]
        if http_filters is not None:
            if http_wasm is not None:
                raise ValueError("Select one host filter override")
            hcm["http_filters"] = copy.deepcopy(http_filters) + [hcm["http_filters"][-1]]
        if http_wasm is not None:
            # Used by the pinned Istio patch experiment: run the generated host
            # config verbatim instead of reconstructing the option in Python.
            hcm["http_filters"][0]["typed_config"] = copy.deepcopy(http_wasm)
        hcm["http2_protocol_options"] = {"max_concurrent_streams": 16}
        if code is not None:
            hcm["http_filters"][0]["typed_config"]["config"]["vm_config"]["code"] = code
            # Direct remote loading is a laboratory checksum probe only. NACK
            # on a cold cache; an async fetch must never activate a pending filter.
            if "remote" in code:
                hcm["http_filters"][0]["typed_config"]["config"]["vm_config"]["nack_on_code_cache_miss"] = True
        extra_mounts = []
        if dynamic:
            if not 0 <= dynamic_index < len(hcm["http_filters"]) - 1:
                raise ValueError("Invalid dynamic filter index")
            configuration["node"] = {"id": "synthetic-proxy", "cluster": "synthetic-lab"}
            directory = self.temp / (name + "-ecds")
            directory.mkdir(mode=0o755)
            extension = copy.deepcopy(hcm["http_filters"][dynamic_index]["typed_config"])
            self.write_extension(directory, extension if initial_extension else None, "1")
            hcm["http_filters"][dynamic_index] = {
                "name": "veilguard",
                "config_discovery": {
                    "config_source": {"resource_api_version": "V3", "path_config_source": {
                        # Polling also works across Docker Desktop bind mounts,
                        # which need not propagate Linux rename notifications.
                        "path": "/ecds/ecds.json", "poll_interval": "0.050s"}},
                    "type_urls": ["type.googleapis.com/envoy.extensions.filters.http.wasm.v3.Wasm"]}}
            extra_mounts.extend(["-v", str(directory) + ":/ecds:ro"])
        if tls:
            configuration["static_resources"]["listeners"][0]["filter_chains"][0]["transport_socket"] = {
                "name": "envoy.transport_sockets.tls",
                "typed_config": {
                    "@type": "type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.DownstreamTlsContext",
                    # Optional at TLS so missing certificates reach the Wasm deny guard.
                    "require_client_certificate": require_client_certificate,
                    "disable_stateless_session_resumption": disable_resumption,
                    "disable_stateful_session_resumption": disable_resumption,
                    "common_tls_context": {
                        "tls_certificates": [{"certificate_chain": {"filename": "/tls/server.pem"},
                                              "private_key": {"filename": "/tls/server.key"}}],
                        "validation_context": {"trusted_ca": {"filename": "/tls/ca.pem"}}}}}
            # Only the server key and public certificates enter the proxy container.
            for file in ("server.key", "server.pem", "ca.pem"):
                extra_mounts.extend(["-v", str(self.tls / file) + ":/tls/" + file + ":ro"])
        path.write_text(json.dumps(configuration))
        # Container runs as its default user and only receives these two lab files.
        path.chmod(0o644)
        bindings = ["127.0.0.1::8080", "127.0.0.1::9901"]
        if fixed_ports:
            # Docker may change automatically assigned host ports on restart.
            # Ask the OS for two free ports, then let Docker own those mappings.
            # A competing bind fails the Docker operation; no existing port is reused.
            with socket.socket() as http_slot, socket.socket() as admin_slot:
                http_slot.bind(("127.0.0.1", 0))
                admin_slot.bind(("127.0.0.1", 0))
                bindings = [f"127.0.0.1:{http_slot.getsockname()[1]}:8080",
                            f"127.0.0.1:{admin_slot.getsockname()[1]}:9901"]
        options = ["--network", self.name,
                   *(["--log-driver", "json-file", "--log-opt", "max-size=4m", "--log-opt", "max-file=1"]
                     if self.bounded_proxy_log else []),
                   *(["--memory", memory_limit, "--memory-swap", memory_limit] if memory_limit else []),
                   *cpu_args, "-p", bindings[0], "-p", bindings[1],
                   "-v", str(path) + ":/lab/envoy.json:ro",
                   "-v", str(wasm.resolve()) + ":/lab/module.wasm:ro", *extra_mounts]
        args = ["-c", "/lab/envoy.json", "--concurrency", str(workers), "--log-level", "critical",
                *(["--component-log-level", "wasm:info"] if wasm_info else [])]
        self.launch_proxy(name, options, args)
        port, admin = self.port(name, 8080), self.port(name, 9901)
        self.admin_ports[port] = admin
        self.proxy_names[port] = name
        if dynamic:
            self.dynamic[port] = {"directory": directory, "extension": extension, "admin": admin}
        try:
            self.wait_ready(admin, "/ready")
        except RuntimeError:
            self.docker("logs", name, check=False)
            raise
        return port

    @staticmethod
    def write_extension(directory, extension, version):
        resource = {"@type": "type.googleapis.com/envoy.config.core.v3.TypedExtensionConfig",
                    "name": "veilguard", "typed_config": extension}
        response = {"version_info": version, "resources": [resource] if extension is not None else [],
                    "type_url": "type.googleapis.com/envoy.config.core.v3.TypedExtensionConfig"}
        temporary = directory / "next.json"
        temporary.write_text(json.dumps(response))
        os.replace(temporary, directory / "ecds.json")

    def update_extension(self, port, policy, version, module_path=None, code=None):
        state = self.dynamic[port]
        state["reload_before"] = self.extension_stat(port, "config_reload")
        extension = copy.deepcopy(state["extension"])
        extension["config"]["configuration"]["value"] = json.dumps(policy)
        if code is not None:
            extension["config"]["vm_config"]["code"] = code
            if "remote" in code:
                extension["config"]["vm_config"]["nack_on_code_cache_miss"] = True
        elif module_path is not None:
            extension["config"]["vm_config"]["code"] = {"local": {"filename": module_path}}
        self.write_extension(state["directory"], extension, version)

    def extension_version(self, port):
        admin = self.dynamic[port]["admin"]
        with urllib.request.urlopen(f"http://127.0.0.1:{admin}/config_dump", timeout=1) as response:
            dump = json.load(response)
        for item in dump.get("configs", []):
            for entry in item.get("ecds_filters", []):
                if entry.get("ecds_filter", {}).get("name") == "veilguard":
                    return entry.get("version_info")
        return None

    def wait_extension_version(self, port, version):
        # Synchronize the harness with config handling, then verify on the wire.
        # Neither the dump nor config_reload alone proves worker activation:
        # both may advance even when filter creation rejects the update.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if (self.extension_version(port) == version
                    and self.extension_stat(port, "config_reload")
                    > self.dynamic[port].get("reload_before", 0)):
                return
            time.sleep(0.05)
        raise RuntimeError("Expected ECDS version was not observed")

    def worker_connections(self, port):
        """Read cumulative downstream accepts on the traffic listener, keyed by worker ordinal."""
        prefix = "listener.0.0.0.0_8080."
        suffix = ".downstream_cx_total"
        query = urllib.parse.urlencode({"format": "json", "filter": r"^listener\.0\.0\.0\.0_8080\.worker_[0-9]+\.downstream_cx_total$"})
        with urllib.request.urlopen(f"http://127.0.0.1:{self.admin_ports[port]}/stats?{query}", timeout=3) as response:
            stats = json.load(response)["stats"]
        return {s["name"].removeprefix(prefix).removesuffix(suffix): s["value"] for s in stats}

    def extension_stat(self, port, counter):
        admin = self.dynamic[port]["admin"]
        with urllib.request.urlopen(f"http://127.0.0.1:{admin}/stats?format=json", timeout=1) as response:
            stats = json.load(response)["stats"]
        name = "extension_config_discovery.http_filter.veilguard." + counter
        return next((s["value"] for s in stats if s.get("name") == name), 0)

    def received(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.fixture_port}/stats") as response:
            return json.load(response).get("received_headers", 0)

    def close(self):
        for name in reversed(self.containers):
            self.docker("logs", name, check=False)
            self.docker("rm", "-f", name, check=False)
        self.docker("network", "rm", self.name, check=False)


def exchange(connection, path, body, headers=None, chunked=False, *, http_marks=None, preserve_headers=False):
    """Send and read one complete exchange on the supplied HTTP connection."""
    values = {"Content-Type": "application/json", **(headers or {})}
    payload = [body[:1], body[1:]] if chunked and body else body
    connection.request("POST" if body is not None else "GET", path,
                       body=payload, headers=values, encode_chunked=chunked)
    if http_marks is not None:
        http_marks.append(time.perf_counter_ns())
    response = connection.getresponse()
    if http_marks is not None:
        http_marks.append(time.perf_counter_ns())
    headers = response.headers if preserve_headers else dict(response.getheaders())
    return response.status, headers, response.read()


def request(port, path="/safe", body=None, headers=None, chunked=False, tls_context=None, *, http_marks=None, preserve_headers=False, after_response=None):
    connection = (http.client.HTTPSConnection("127.0.0.1", port, timeout=4, context=tls_context)
                  if tls_context else http.client.HTTPConnection("127.0.0.1", port, timeout=4))
    try:
        result = exchange(connection, path, body, headers, chunked, http_marks=http_marks, preserve_headers=preserve_headers)
        if after_response is not None:
            after_response()
        return result
    except (http.client.HTTPException, ConnectionError):
        return 0, {}, b""
    finally:
        connection.close()


def denied(result):
    status, headers, body = result
    assert status != 200, "Expected denial"
    assert FIXTURE not in body and b"synthetic-header-sentinel" not in body, "Protected body escaped"
    assert not any(k.lower() == "x-lab-protected" for k in headers), "Protected header escaped"
    assert body in (b"", b"veilguard: blocked\n", b"wasm fail closed"), "Unexpected denial body or leaked prefix"


def request_with_session(port, context, session=None):
    """Force TLS 1.2 resumption explicitly; no session material leaves memory."""
    raw = socket.create_connection(("127.0.0.1", port), timeout=4)
    try:
        tls = context.wrap_socket(raw, server_hostname="127.0.0.1", session=session)
    except Exception:
        raw.close()
        raise
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    connection.sock = tls
    try:
        reused, next_session = tls.session_reused, tls.session
        connection.request("POST", "/safe", body=FIXTURE, headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        return (response.status, dict(response.getheaders()), response.read()), next_session, reused
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, help="Exact proxy host image or digest to evaluate")
    parser.add_argument("--wasm", type=Path, default=ROOT / "dist/veilguard.wasm")
    parser.add_argument("--fault-wasm", type=Path)
    args = parser.parse_args()
    (ROOT / "tmp").mkdir(exist_ok=True)
    lab = Lab(args.image)
    passed = []
    try:
        lab.start()
        port = lab.proxy(config(), args.wasm)
        assert request(port, body=FIXTURE)[0] == 200
        assert request(port, body=FIXTURE, chunked=True)[2] == FIXTURE
        passed.append("request/response fixture and chunked buffering")
        count = lab.received()
        for body in (FIXTURE[:-1] + b"!", b"Z" * 100, b""):
            denied(request(port, body=body))
        denied(request(port, body=FIXTURE, headers={"Content-Type": "text/plain"}))
        denied(request(port, body=FIXTURE, headers={"Content-Type": "application/json\xff"}))
        assert lab.received() == count, "Blocked request reached upstream"
        assert request(port, body=FIXTURE)[2] == FIXTURE, "Malformed header poisoned the VM"
        passed.append("request denial before upstream receives headers or body")
        port = lab.proxy(config("request", max_active_streams=2, buffer_timeout_ms=2000), args.wasm)
        held = []
        before = lab.received()
        try:
            for _ in range(2):
                connection = socket.create_connection(("127.0.0.1", port), timeout=4)
                held.append(connection)
                connection.sendall(b"POST /safe HTTP/1.1\r\nHost: lab\r\nContent-Type: application/json\r\nContent-Length: 30\r\n\r\n{")
            time.sleep(0.15)
            denied(request(port, body=FIXTURE))
            assert lab.received() == before, "Pending request headers escaped"
        finally:
            for connection in held:
                connection.close()
        time.sleep(0.2)
        assert request(port, body=FIXTURE)[2] == FIXTURE, "Cancelled streams did not release capacity"
        passed.append("active-stream cap denies overload; cancellation releases capacity")
        port = lab.proxy(config("response"), args.wasm)
        assert request(port)[2] == FIXTURE
        assert request(port, "/chunked-safe")[2] == FIXTURE
        for path in ("/blocked", "/chunked-blocked", "/oversized", "/empty", "/slow"):
            denied(request(port, path))
        passed.append("response denial preserves neither original body nor headers; timeout closes")
        port = lab.proxy(config(mode="deny"), args.wasm)
        denied(request(port, body=FIXTURE))
        port = lab.proxy(config(require_peer_identity=True), args.wasm)
        denied(request(port, body=FIXTURE, headers={"x-tenant-id": "synthetic", "x-forwarded-client-cert": "synthetic"}))
        passed.append("default deny and spoofed headers cannot establish peer identity")
        lab.certificates()
        port = lab.proxy(config(require_peer_identity=True), args.wasm, tls=True)
        assert request(port, body=FIXTURE, tls_context=lab.tls_client("client"))[2] == FIXTURE
        before = lab.received()
        for client in (None, "no-spiffe"):
            result = request(port, body=FIXTURE, tls_context=lab.tls_client(client),
                             headers={"x-forwarded-client-cert": "synthetic"})
            denied(result)
            assert result[1].get("x-veilguard-reason") == "request-rejected"
        assert lab.received() == before
        passed.append("validated SPIFFE peer accepted; missing certificate and non-SPIFFE peer denied")
        context = lab.tls_client("client")
        context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_2
        result, session, reused = request_with_session(port, context)
        assert result[2] == FIXTURE and not reused
        result, _, reused = request_with_session(port, context, session)
        assert reused, "Resumption experiment did not actually resume a TLS session"
        # Pinned Envoy loses the certificate-valid property on resumed sessions.
        # Preserve fail-closed behavior rather than dropping the validation check.
        denied(result)
        assert result[1].get("x-veilguard-reason") == "request-rejected"
        port = lab.proxy(config(require_peer_identity=True), args.wasm, tls=True, disable_resumption=True)
        result, session, reused = request_with_session(port, context)
        assert result[2] == FIXTURE and not reused
        result, _, reused = request_with_session(port, context, session)
        assert result[2] == FIXTURE and not reused
        passed.append("resumed TLS fails closed on pinned host; disabling resumption restores validated handshakes")
        port = lab.proxy(config(require_peer_identity=True, identity_source="istio_peer_principal"), args.wasm)
        result = request(port, body=FIXTURE, headers={
            "io.istio.peer_principal": "spiffe://example.invalid/ns/forged/sa/forged",
            "x-forwarded-client-cert": "spiffe://example.invalid/ns/forged/sa/forged"})
        denied(result)
        assert result[1].get("x-veilguard-reason") == "request-rejected"
        passed.append("waypoint identity source cannot be forged through HTTP headers")
        port = lab.proxy(config(), args.wasm, stop_iteration=False)
        before = lab.received()
        result = request(port, body=FIXTURE)
        denied(result)
        assert result[1].get("x-veilguard-reason") == "timeout"
        assert lab.received() == before
        passed.append("missing host pause option times out closed without forwarding")
        # Install a deny guard rather than NACKing back to a filter-free listener.
        port = lab.proxy(config(unrecognized=True), args.wasm)
        result = request(port, body=FIXTURE)
        denied(result)
        assert result[1].get("x-veilguard-reason") == "request-rejected"
        passed.append("invalid configuration installs a deny guard")
        if args.fault_wasm:
            port = lab.proxy(config(lab_fault="trap_on_request"), args.fault_wasm)
            denied(request(port, body=FIXTURE))
            denied(request(port, body=FIXTURE))
            passed.append("VM trap and subsequent request fail closed")
        print("Host checks passed:")
        for result in passed:
            print("- " + result)
        (lab.temp / "summary.json").write_text(json.dumps({"passed": passed}, indent=2))
    except Exception:
        # Keep diagnostics useful locally without exposing host details in CI.
        (lab.temp / "failure.log").write_text(traceback.format_exc())
        raise
    finally:
        lab.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Never print subprocess outputs or potentially private image names.
        print("Host tests failed:", type(error).__name__, "(inspect local tmp/ host logs)")
        raise SystemExit(1) from None
