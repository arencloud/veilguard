"""Private helper for the local synthetic worker CPU benchmark."""
from collections import Counter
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


LIBRARIES = {"libc.so.6", "libm.so.6", "ld-linux-aarch64.so.1", "libpthread.so.0", "libdl.so.2", "librt.so.1"}


def library(dso):
    path = Path(dso)
    if path.parent in (Path("/usr/lib/aarch64-linux-gnu"), Path("/lib/aarch64-linux-gnu")) and path.name in LIBRARIES:
        return path.name
    if dso == "/lib/ld-linux-aarch64.so.1":
        return "ld-linux-aarch64.so.1"
    if re.fullmatch(r"/?tmp/perf-[0-9]+\.map", dso):
        return "perf_map"
    if dso.startswith(("/memfd:", "memfd:")):
        return "memfd"
    if dso in ("[vdso]", "linux-vdso.so.1"):
        return "vdso"
    if "anon" in dso.lower():
        return "anonymous_mapping"
    return "other_mapping"


def function(symbol, dso):
    # Only emit compact names from the matched public ELF files. Never emit addresses or paths.
    if dso != "/usr/local/bin/envoy" and library(dso) not in LIBRARIES:
        return "unresolved"
    name = symbol.split("(", 1)[0].split("@", 1)[0]
    if re.fullmatch(r"[a-zA-Z_~][a-zA-Z_0-9~]*(?:::[a-zA-Z_~][a-zA-Z_0-9~]*)*", name) and len(name) <= 180:
        return name
    return category(symbol, dso) if dso == "/usr/local/bin/envoy" else "unresolved"


def collect_chains(text, tids):
    bins, paths = Counter(), Counter()
    workers = dict.fromkeys(tids, 0)
    for block in re.split(r"\n\s*\n", text.strip()):
        header, *lines = block.splitlines()
        tid = header.strip()
        if tid not in workers or not lines:
            raise ValueError("Unexpected call-chain event or missing frames")
        frames = []
        for line in lines:
            match = re.fullmatch(r"\s*[0-9a-fA-F]+\s+(.+)\s+\(([^()]*)\)\s*", line)
            if not match:
                raise ValueError("Malformed call chain or lost-event record")
            frames.append(match.groups())
        leaf, dso = frames[0]
        key = category(leaf, dso)
        workers[tid] += 1
        bins[key] += 1
        if key == "shared_library":
            caller = function(*frames[1]) if len(frames) > 1 else "unavailable"
            nearest = next((function(sym, obj) for sym, obj in frames[1:] if obj == "/usr/local/bin/envoy"), "unavailable")
            paths[(library(dso), function(leaf, dso), caller, nearest)] += 1
    if not all(workers.values()) or not (bins["tls_or_crypto"] or bins["http_or_router"]):
        raise ValueError("Insufficient worker or symbol coverage")
    return {"by_component": bins, "worker_samples": sorted(workers.values()),
            "library_paths": [dict(library=lib, function=leaf, caller=caller, envoy_frame=envoy, samples=n)
                              for (lib, leaf, caller, envoy), n in sorted(paths.items())]}


GUEST_MAP = Path("/proc/1/root/tmp/perf-1.map")


def map_ranges(data):
    entries = []
    for line in data.splitlines():
        address, size, label = line.split(maxsplit=2)
        start = int(address, 16)
        match = re.fullmatch(rb"JS:wasm-function\[([0-9]+)\]-([0-9]+)-turbofan", label)
        idx = int(match[1]) if match and match[1] == match[2] else None
        entries.append((start, start + int(size, 16), idx))
    return entries


def join_guest_samples(output, tids, before, after):
    if not before or not before.endswith(b"\n") or not after.startswith(before) or not after.endswith(b"\n"):
        raise ValueError("Missing or replaced V8 JIT map")
    initial = map_ranges(before)
    additions = map_ranges(after[len(before):])
    workers = dict.fromkeys(tids, 0)
    indices, coverage = Counter(), Counter()
    for line in output.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"\s*(\d+)\s+([0-9a-fA-F]+)\s+\(([^()]*)\)\s*", line)
        if not match or match[1] not in workers:
            raise ValueError("Unexpected sample or lost-event record")
        workers[match[1]] += 1
        if library(match[3]) != "perf_map":
            coverage["outside_perf_map"] += 1
            continue
        pc = int(match[2], 16)
        hits = {idx for start, end, idx in initial if start <= pc < end}
        if any(start <= pc < end for start, end, _ in additions):
            key = "changed"
        elif not hits:
            key = "unmapped"
        elif len(hits) > 1:
            key = "ambiguous"
        elif hits == {None}:
            key = "other_v8_code"
        else:
            key = "resolved"
            indices[hits.pop()] += 1
        coverage[key] += 1
    if not all(workers.values()):
        raise ValueError("Missing worker evidence")
    return {"worker_samples": sorted(workers.values()), "coverage": coverage, "function_samples": indices}


def collect(tids, callers=False):
    output = subprocess.check_output(["perf", "script", "-i", "/tmp/worker.data", "--symfs", "/symbols",
                                      "--show-lost-events", "-F", "tid,ip,sym,dso"], text=True)
    if callers:
        return collect_chains(output, tids)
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
    callers = sys.argv[1:] == ["--callers"]
    guest_symbols = sys.argv[1:] == ["--guest-symbols"]
    before = GUEST_MAP.read_bytes() if guest_symbols else None
    if callers:
        cmd.extend(["--call-graph", "fp,32"])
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
        if guest_symbols:
            after = GUEST_MAP.read_bytes()
            output = subprocess.check_output(["perf", "script", "-i", "/tmp/worker.data", "--show-lost-events",
                                              "-F", "tid,ip,dso"], text=True)
            result = join_guest_samples(output, tids, before, after)
        else:
            result = collect(tids, callers)
        print(json.dumps(result), flush=True)
    finally:
        os.close(ctl_write)
        if proc.poll() is None:
            proc.kill()
            proc.wait()


if __name__ == "__main__":
    main()
