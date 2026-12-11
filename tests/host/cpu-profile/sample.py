"""Private helper for the local synthetic worker CPU benchmark."""
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys


def category(symbol, dso):
    if dso != "/usr/local/bin/envoy":
        if dso.startswith(("[", "//")):
            return "unresolved_mapping"
        return "shared_library"
    if symbol.startswith("0x") or symbol == "[unknown]":
        return "unresolved_envoy"
    if ("proxy_wasm::" in symbol or "Extensions::Common::Wasm::" in symbol or
            "Extensions::HttpFilters::Wasm::" in symbol or "v8::" in symbol):
        return "wasm_runtime_or_host"
    if ("bssl::" in symbol or "Ssl::" in symbol or "TransportSockets::Tls::" in symbol or
            re.match(r"^(SSL_|TLS_|CRYPTO_|OPENSSL_|EVP_|ECDSA_|RSA_|BN_|EC_|AES_|SHA|aes_|sha|ecp_|bn_|p256)", symbol)):
        return "tls_or_crypto"
    if "tcmalloc" in symbol or symbol.startswith(("operator new", "operator delete", "TCMalloc", "MallocExtension")):
        return "allocator"
    if "Envoy::Http::" in symbol or "Envoy::Router::" in symbol:
        return "http_or_router"
    if any(ns in symbol for ns in ("Envoy::Network::", "Envoy::Buffer::", "Envoy::Event::")):
        return "network_buffer_or_event"
    if "spdlog::" in symbol or "Envoy::Logger::" in symbol:
        return "logging"
    return "other_envoy"


def control(fd, reply, command):
    os.write(fd, command.encode() + b"\n")
    if not select.select([reply], [], [], 15)[0] or reply.readline().strip(b"\x00\r\n") != b"ack":
        raise RuntimeError("Sampler did not acknowledge control message")


def collect(tids):
    output = subprocess.check_output(["perf", "script", "-i", "/tmp/worker.data", "--symfs", "/symbols",
                                      "--show-lost-events", "-F", "tid,ip,sym,dso"], text=True)
    by_worker = {tid: 0 for tid in tids}
    bins = {}
    for line in output.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"\s*(\d+)\s+[0-9a-fA-F]+\s+(.+)\s+\(([^()]*)\)\s*", line)
        if not match or match[1] not in by_worker:
            raise ValueError("Unexpected sample, worker or lost-event record")
        by_worker[match[1]] += 1
        key = category(match[2], match[3])
        bins[key] = bins.get(key, 0) + 1
    if not all(by_worker.values()) or not any(k in bins for k in ("http_or_router", "tls_or_crypto")):
        raise ValueError("Insufficient worker or symbol coverage")
    return {"by_component": bins, "worker_samples": sorted(by_worker.values())}


def main():
    tids = [p.name for p in Path("/proc/1/task").iterdir()
            if (p / "comm").read_text().strip() in {"wrk:worker_0", "wrk:worker_1"}]
    if len(tids) != 2 or os.readlink("/proc/1/exe") != "/usr/local/bin/envoy":
        raise RuntimeError("Expected the two workers of a local Envoy proxy")
    ctl_read, ctl_write = os.pipe()
    ack_read, ack_write = os.pipe()
    cmd = ["perf", "record", "-q", "--no-buildid-cache", "-e", "cpu-clock:u", "-F", "199", "-t", ",".join(tids),
           "-D", "-1", "--control", f"fd:{ctl_read},{ack_write}", "-o", "/tmp/worker.data"]
    proc = subprocess.Popen(cmd, pass_fds=(ctl_read, ack_write))
    os.close(ctl_read)
    os.close(ack_write)
    try:
        with os.fdopen(ack_read, "rb", buffering=0) as reply:
            control(ctl_write, reply, "ping")
            print("ready", flush=True)
            for line in sys.stdin:
                command = line.strip()
                if command == "finish":
                    break
                if command not in ("enable", "disable"):
                    raise ValueError("Unknown sampling command")
                control(ctl_write, reply, command)
                print("ack", flush=True)
            else:
                raise RuntimeError("Interrupted sampling session")
        proc.send_signal(signal.SIGINT)
        if proc.wait(timeout=20) not in (0, 130, -signal.SIGINT):
            raise RuntimeError("Recording failed")
        print(json.dumps(collect(tids)), flush=True)
    finally:
        os.close(ctl_write)
        if proc.poll() is None:
            proc.kill()
            proc.wait()


if __name__ == "__main__":
    main()
