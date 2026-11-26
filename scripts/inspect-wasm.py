#!/usr/bin/env python3
"""Inspect the release ABI and memory contract (execution validation is separate)."""
import hashlib
from pathlib import Path
import sys


class Reader:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def take(self, count):
        if count < 0 or self.pos + count > len(self.data):
            raise ValueError("truncated module")
        result = self.data[self.pos:self.pos + count]
        self.pos += count
        return result

    def integer(self):
        result = 0
        for shift in range(0, 35, 7):
            byte = self.take(1)[0]
            result |= (byte & 127) << shift
            if byte < 128:
                return result
        raise ValueError("invalid integer")

    def name(self):
        return self.take(self.integer()).decode("utf-8")


def inspect(path):
    data = Path(path).read_bytes()
    reader = Reader(data)
    if reader.take(8) != b"\x00asm\x01\x00\x00\x00":
        raise ValueError("not a core Wasm module")
    exports, imports, memories = set(), set(), []
    while reader.pos < len(data):
        section = reader.take(1)[0]
        part = Reader(reader.take(reader.integer()))
        if section == 2:
            for _ in range(part.integer()):
                module, name, kind = part.name(), part.name(), part.take(1)[0]
                if module != "env" or kind != 0:
                    raise ValueError("unexpected import module or kind")
                part.integer()
                imports.add(name)
        elif section == 5:
            for _ in range(part.integer()):
                flags = part.integer()
                if flags != 1:
                    raise ValueError("memory must have an explicit wasm32 maximum")
                memories.append((part.integer(), part.integer()))
        elif section == 7:
            for _ in range(part.integer()):
                name, kind = part.name(), part.take(1)[0]
                part.integer()
                if kind == 0:
                    exports.add(name)
    required = {"_initialize", "proxy_abi_version_0_2_1", "proxy_on_configure",
                "proxy_on_request_headers", "proxy_on_request_body",
                "proxy_on_response_headers", "proxy_on_response_body", "proxy_on_tick"}
    if not required <= exports or len(memories) != 1 or memories[0][1] != 256:
        raise ValueError("ABI exports or 16 MiB memory contract missing")
    if any(not name.startswith("proxy_") for name in imports):
        raise ValueError("unexpected non-Proxy-Wasm host import")
    # The SDK's internal NoopRoot vtable retains outbound-call imports even when
    # application contexts override them. Import presence is not a data-flow proof.
    print("Wasm inspection passed: Proxy-Wasm 0.2.1 exports, Proxy-Wasm-only env imports, 16 MiB guest limit.")
    print("Module SHA-256:", hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    try:
        inspect(sys.argv[1] if len(sys.argv) > 1 else "dist/veilguard.wasm")
    except (ValueError, OSError, UnicodeError):
        print("Wasm inspection failed; no module content was printed.")
        raise SystemExit(1) from None
