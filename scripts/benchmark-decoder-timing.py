#!/usr/bin/env python3
"""Compare elapsed Wasm policy evaluation time on three synthetic 8 KiB bodies."""

import argparse
from functools import partial
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import time
import traceback


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sustained = load_script("benchmark-sustained-release")
wire = load_script("test-policy-host")
reuse = sustained.reuse
CASES = ("sustained", "escaped_value", "escaped_keys")
PINS = {
    "owned": "c1ae7bf635ecf2f7e8a4b787004f4b447aad8ff1a3a57c8dffe137e1adbbda91",
    "borrowed": "bff6aa56a7c55fccb8bc9255fec25057a4adc4d229734e19360b3a02c6acdc7a",
}


def round_order(index):
    for position in range(len(CASES)):
        case = CASES[(index + position) % len(CASES)]
        decoders = ("owned", "borrowed") if (index + position) % 2 == 0 else ("borrowed", "owned")
        for decoder in decoders:
            yield case, decoder


def run(modules):
    if not __debug__:
        raise ValueError("Enable assertions for timing and enforcement checks")
    digests = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in modules.items()}
    if digests != PINS:
        raise ValueError("Unexpected decoder timing module")
    previous = json.loads((reuse.host.ROOT / "tests/host/borrowed-strings.json").read_bytes())
    image = previous["envoy_image"]
    exchanges = reuse.profile.WARMUP + reuse.profile.COUNT
    collect = partial(sustained.collect_events, wire=wire, exchanges=exchanges, filter_enabled=True)
    (reuse.host.ROOT / "tmp").mkdir(exist_ok=True)
    rounds = []
    for index in range(-1, 6):
        lab = reuse.host.Lab(image)
        lab.timing_events = True
        try:
            lab.start()
            lab.certificates()
            if index < 0:
                for module in modules.values():
                    reuse.verify_body_order(lab, module)
                    sustained.verify_decoder(lab, module, wire)
                print("Both timing builds passed wire preflights.", file=sys.stderr, flush=True)
                continue
            time.sleep(20)
            runs = []
            for case, decoder in round_order(index):
                print(f"Round {index + 1}, {case}, {decoder}", file=sys.stderr, flush=True)
                stats = reuse.worker.measure(
                    lab, modules[decoder], "retained", True, collect=collect,
                    decoder_case=None if case == "sustained" else case,
                )
                assert all(stats[field] == exchanges for field in
                           ("upstream_connections", "upstream_requests", "downstream_connections", "downstream_requests"))
                runs.append(dict(fixture=case, decoder=decoder, evaluation_us=stats["evaluation_us"],
                                 success_events=stats["success_events"]))
            rounds.append(runs)
        except Exception:
            (lab.temp / "decoder-timing-failure.log").write_text(traceback.format_exc())
            raise SystemExit("Decoder timing failed. Diagnostics retained locally.") from None
        finally:
            lab.close()
    return {
        "format": "veilguard.phase2.decoder-timing/1", "synthetic_only": True, "envoy_image": image,
        "wasm_sha256": digests, "workers": 2, "clients": 4, "fresh_mtls": True,
        "protocol": "HTTP/1.1", "cpu_quota_us": 100000, "cpu_period_us": 100000,
        "memory_limit_mib": 128, "input_bytes": reuse.profile.SIZE, "round_idle_seconds": 20,
        "warmup_per_proxy": reuse.profile.WARMUP, "timed_per_proxy": reuse.profile.COUNT, "rounds": rounds,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owned", type=Path, required=True)
    parser.add_argument("--borrowed", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(vars(args)), indent=2))
