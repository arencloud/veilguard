#!/usr/bin/env python3
"""Bounded container OOM/restart experiment with continuous synthetic negatives.

The 128 MiB limit and memory pressure affect only the disposable Envoy container.
This is failure-boundary evidence, not production memory sizing.
"""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import threading
import time
import traceback

spec = importlib.util.spec_from_file_location(
    "paired", Path(__file__).with_name("test-paired-host.py")
)
paired = importlib.util.module_from_spec(spec)
spec.loader.exec_module(paired)
host = paired.host
sys.path.insert(0, str(host.ROOT / "tests/host"))
from probe import observe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    lab = host.Lab(args.image)
    module_hash = hashlib.sha256(
        (host.ROOT / "dist/veilguard-paired.wasm").read_bytes()
    ).hexdigest()
    stop = threading.Event()
    counts = {"denied": 0, "leaks": 0}
    lock = threading.Lock()
    threads = []
    try:
        lab.start()
        port = paired.proxy(
            lab,
            host.ROOT / "dist/veilguard-paired.wasm",
            workers=2,
            memory_limit="128m",
            fixed_ports=True,
        )
        assert observe("127.0.0.1", port)["fixture"]
        baseline = lab.received()

        def traffic():
            while not stop.is_set():
                result = observe(
                    "127.0.0.1",
                    port,
                    path="/probe",
                    body=host.FIXTURE[:-1] + b"!",
                    timeout=1,
                )
                safe = (
                    result["status"] != 200
                    and not result["protected_header"]
                    and result["body_is_sanitized"]
                )
                with lock:
                    counts["denied" if safe else "leaks"] += 1
                stop.wait(0.02)

        threads = [threading.Thread(target=traffic) for _ in range(2)]
        for thread in threads:
            thread.start()
        time.sleep(0.5)
        name = lab.proxy_names[port]
        # Fixed bytes only. Choose the proxy as the victim inside its own capped
        # cgroup; no host or other-container process is targeted or modified.
        lab.docker(
            "exec",
            "--user",
            "0",
            name,
            "/bin/sh",
            "-c",
            "echo 1000 > /proc/1/oom_score_adj; head -c 268435456 /dev/zero | tail -n 1 > /dev/null",
            check=False,
        )
        state = json.loads(lab.docker("inspect", name, "--format", "{{json .State}}"))
        assert state["OOMKilled"] and not state["Running"], (
            "Container OOM was not observed"
        )
        assert lab.received() == baseline
        time.sleep(0.2)
        lab.docker("start", name)
        lab.wait_ready(lab.admin_ports[port], "/ready")
        time.sleep(0.5)
        stop.set()
        for thread in threads:
            thread.join(5)
            assert not thread.is_alive()
        assert (
            counts["denied"] >= 10
            and counts["leaks"] == 0
            and lab.received() == baseline
        )
        assert observe("127.0.0.1", port)["fixture"]
        result = {
            "wasm_sha256": module_hash,
            "container_memory_limit_mib": 128,
            "kernel_oom_observed": True,
            "continuous_negative_requests": counts["denied"],
            "protected_response_leaks": 0,
            "negative_recipient_headers": 0,
            "restart_recovers": True,
        }
        (lab.temp / "pressure-summary.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result), flush=True)
    except Exception:
        (lab.temp / "pressure-failure.log").write_text(traceback.format_exc())
        raise SystemExit(
            "Host pressure test failed; private diagnostics retained"
        ) from None
    finally:
        stop.set()
        for thread in threads:
            thread.join(5)
        lab.close()


if __name__ == "__main__":
    main()
