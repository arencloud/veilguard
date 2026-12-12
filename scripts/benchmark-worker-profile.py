#!/usr/bin/env python3
"""Compare on-CPU worker samples and sampling-off windows on the local synthetic fixture."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
import hashlib
import importlib.util
import json
from pathlib import Path
import select
import subprocess
import sys
import time

spec = importlib.util.spec_from_file_location("windows", Path(__file__).with_name("benchmark-alternating-windows.py"))
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)
reuse = windows.reuse


def round_order(index):
    first_proxy, first_mode = windows.warmed_order(index, ("router", "retained"))
    modes = ("off", "on") if first_mode == "router" else ("on", "off")
    return (("router", "retained") if first_proxy == "router" else ("retained", "router"),
            (modes[0], modes[1], modes[1], modes[0]))


def reply(proc, timeout=30):
    if not select.select([proc.stdout], [], [], timeout)[0]:
        raise RuntimeError("CPU sampler timed out")
    line = proc.stdout.readline()
    if not line:
        raise RuntimeError("CPU sampler exited early")
    return line.strip()


def switch(proc, command):
    proc.stdin.write(command + "\n")
    proc.stdin.flush()
    if reply(proc) != "ack":
        raise RuntimeError("CPU sampler did not acknowledge the window")


@contextmanager
def sampler(lab, port, image, callers, guest_symbols=False):
    target = lab.proxy_names[port]
    name = target + "-profile"
    cmd = ["docker", "run", "--rm", "-i", "--name", name, "--pid", "container:" + target, "--network", "none",
           "--read-only", "--tmpfs", "/tmp:rw,nosuid,nodev,size=32m", "--env", "HOME=/tmp", "--cap-drop", "ALL",
           "--cap-add", "PERFMON", "--cap-add", "SYS_PTRACE", image]
    if guest_symbols:
        cmd.append("--guest-symbols")
    elif callers:
        cmd.append("--callers")
    with (lab.temp / "sampler.log").open("ab") as log:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True)
        try:
            if reply(proc) != "ready":
                raise RuntimeError("CPU sampler failed to initialize")
            yield proc
        finally:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                lab.docker("rm", "-f", name, check=False)
                proc.wait(timeout=10)
            proc.stdout.close()


def measure(lab, module, lane, modes, image, callers=False, guest_symbols=False, *, requests_per_client=64):
    plain = lane == "router"
    port = reuse.phase2.start_proxy(lab, module, "router" if plain else "phase2", 8192, reuse.phase2.removal_policy())
    if lab.docker("exec", lab.proxy_names[port], "cat", "/sys/fs/cgroup/cpu.max") != "100000 100000":
        raise RuntimeError("Unexpected CPU quota")
    bench = reuse.phase2.benchmark
    original, edited = reuse.phase2.benchmark_messages(8192)
    batch = partial(bench.request_batch, port, path="/bench-plain?8192" if plain else "/bench-edited?8192",
                    payload=original, expected=original if plain else edited, verify_handshake=True)
    clients = [windows.HandshakeClient(lab.tls_client("client"), "full") for _ in range(4)]
    results = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        bench.warm_clients(pool, clients, lambda c, n: batch(c, count=n))
        with sampler(lab, port, image, callers, guest_symbols) as proc:
            for mode in modes:
                before = reuse.worker.worker_clocks(lab, port)
                switch(proc, "enable" if mode == "on" else "disable")
                timed = bench.timed_window(pool, clients, lambda c, n: batch(c, count=n),
                                          requests_per_client=requests_per_client)
                switch(proc, "disable")
                after = reuse.worker.worker_clocks(lab, port)
                assert timed["successful_requests"] == len(clients) * requests_per_client
                results.append(dict(mode=mode, p95_ms=timed["latency_ms"]["p95"], exchanges=timed["successful_requests"],
                                    **reuse.worker.worker_deltas(before, after, scheduler_wait=False)))
            proc.stdin.write("finish\n")
            proc.stdin.flush()
            profile = json.loads(reply(proc, 90))
            if callers and "library_paths" not in profile:
                raise ValueError("Selected helper did not produce call-chain evidence")
            if proc.wait(timeout=10):
                raise RuntimeError("CPU sampler failed to finish")
    expected_per_client = 4 + len(modes) * requests_per_client
    exchanges = expected_per_client * len(clients)
    for client in clients:
        stats = client.context.session_stats()
        assert client.completed == stats["connect_good"] == expected_per_client and stats["hits"] == 0
    counters = windows.release.collect_events(lab, port, wire=windows.wire, exchanges=exchanges, filter_enabled=not plain)
    return dict(lane=lane, windows=results, profile=profile, full_handshakes=exchanges, counters=counters)


def run(module, image, callers=False):
    if not __debug__:
        raise ValueError("Run with enforcement checks enabled")
    root = reuse.host.ROOT
    (root / "tmp").mkdir(exist_ok=True)
    pin = json.loads((root / "tests/host/matched-window-scheduler.json").read_bytes())
    if hashlib.sha256(module.read_bytes()).hexdigest() != pin["wasm_sha256"]:
        raise ValueError("Unexpected retained Wasm")
    image_id = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", image], text=True).strip()
    if callers:
        subprocess.run(["docker", "run", "--rm", "--network", "none", "--entrypoint", "test", image_id,
                        "-s", "/symbols/usr/lib/aarch64-linux-gnu/libc.so.6"], check=True)
    rounds = []
    for index in range(-1, 8):
        if index >= 0:
            time.sleep(20)
        lab = reuse.host.Lab(pin["envoy_image"])
        try:
            lab.start(bench_handling=True)
            lab.certificates()
            if index < 0:
                reuse.verify(lab, module)
                reuse.verify_body_order(lab, module)
                windows.release.verify_decoder(lab, module, windows.wire)
                print("Enforcement and final-byte preflights passed.", file=sys.stderr, flush=True)
                continue
            lanes, modes = round_order(index)
            row = []
            for lane in lanes:
                print(f"Round {index+1}, {lane}, sampling {modes[0]} first", file=sys.stderr, flush=True)
                row.append(measure(lab, module, lane, modes, image_id, callers))
            rounds.append(row)
        finally:
            lab.close()
    schema = "worker-callers" if callers else "worker-profile"
    return dict(format=f"veilguard.phase2.{schema}/1", synthetic_only=True, wasm_sha256=pin["wasm_sha256"],
                profiler_image=image_id, frequency_hz=199, event="cpu-clock:u", rounds=rounds, **windows.window_settings(pin))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retained", type=Path, required=True)
    parser.add_argument("--profiler", help="override the local profiler image")
    parser.add_argument("--callers", action="store_true", help="collect library leaf and caller counts with the callers helper")
    args = parser.parse_args()
    tag = "callers" if args.callers else "matched"
    record = run(args.retained, args.profiler or f"veilguard-lab-cpu-profiler:{tag}", args.callers)
    windows.script("summarize-rate-sweep").summarize(record)
    print(json.dumps(record, indent=2))
