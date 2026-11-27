#!/usr/bin/env python3
"""Wire-test synthetic host configurations emitted by the patched Istio sources."""
import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import traceback

spec = importlib.util.spec_from_file_location("host", Path(__file__).with_name("test-host.py"))
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


def verify(lab, directory, wasm):
    for name in ("unset", "false", "true"):
        data = (directory / (name + ".json")).read_bytes()
        assert len(data) <= 65536, "Unexpected exported configuration size"
        config = json.loads(data)
        option = config["config"].get("allow_on_headers_stop_iteration")
        assert option is {"unset": None, "false": False, "true": True}[name]
        assert config["config"]["vm_config"]["code"] == {"local": {"filename": "/lab/module.wasm"}}
        # The application JSON must not become a second transport for the flag.
        policy = json.loads(config["config"]["configuration"]["value"])
        assert "allow_on_headers_stop_iteration" not in policy
        result = subprocess.run(["cargo", "run", "--quiet", "--locked", "-p", "veilguard-cli", "--", "host-check"],
                                input=data, capture_output=True, cwd=host.ROOT, timeout=120)
        assert result.returncode == (0 if name == "true" else 3), "Rust host-check disagrees with the exported option"
        report = json.loads(result.stdout)
        assert report["buffering_option_enabled"] is (name == "true")
        assert report["local_file_code_configured"] is True
        assert report["deployment_certified"] is False
        port = lab.proxy(policy, wasm, http_wasm=config)
        before = lab.received()
        result = host.request(port, body=host.FIXTURE, chunked=True)
        if name != "true":
            host.denied(result)
            assert lab.received() == before, "Disabled option forwarded request headers"
            print(f"Istio-generated option {name}: fixture denied before recipient headers", flush=True)
            continue
        assert result[0] == 200 and result[2] == host.FIXTURE
        before = lab.received()
        host.denied(host.request(port, body=host.FIXTURE[:-1] + b"!", chunked=True))
        assert lab.received() == before, "Late mismatch forwarded request headers"
        host.denied(host.request(port, path="/chunked-blocked", body=host.FIXTURE))
        host.denied(host.request(port, path="/slow", body=host.FIXTURE))
        print("Istio-generated option true: fixture accepted; request/response mismatch and response timeout denied", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configs", type=Path, required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--wasm", type=Path, default=host.ROOT / "dist/veilguard.wasm")
    args = parser.parse_args()
    (host.ROOT / "tmp").mkdir(exist_ok=True)
    lab = host.Lab(args.image)
    try:
        lab.start()
        verify(lab, args.configs, args.wasm)
    except Exception:
        (lab.temp / "failure.log").write_text(traceback.format_exc())
        raise
    finally:
        lab.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("Istio host-option tests failed:", type(error).__name__, "(inspect local tmp/ logs)")
        raise SystemExit(1) from None
