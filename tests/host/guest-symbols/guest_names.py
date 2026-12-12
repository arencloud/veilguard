"""Resolve Wasm indices against the exact release linker's private map."""
from pathlib import Path
import re
import runpy

Reader = runpy.run_path(str(Path(__file__).resolve().parents[3] / "scripts/inspect-wasm.py"))["Reader"]


def function_names(binary, link_map):
    reader = Reader(binary)
    if reader.take(8) != b"\0asm\1\0\0\0":
        raise ValueError("Invalid Wasm header")
    imports = 0
    bodies = {}
    exports = {}
    while reader.pos < len(binary):
        start = reader.pos
        tag = reader.take(1)[0]
        part = Reader(reader.take(reader.integer()))
        if tag == 2:
            for _ in range(part.integer()):
                part.name()
                part.name()
                if part.take(1) != b"\0":
                    raise ValueError("Expected only function imports")
                part.integer()
                imports += 1
        elif tag == 7:
            for _ in range(part.integer()):
                name, kind, index = part.name(), part.take(1), part.integer()
                if kind == b"\0":
                    exports[index] = name
        elif tag == 10:
            for i in range(part.integer()):
                off = part.pos
                part.take(part.integer())
                # LLD's map offsets include the section start and body size prefix.
                bodies[start + off] = (imports + i, part.pos - off)
    names = {}
    in_code = False
    for line in link_map.splitlines():
        if re.fullmatch(r"\s*-\s+[a-f\d]+\s+[a-f\d]+ [A-Z_]+", line):
            in_code = line.endswith(" CODE")
        elif in_code:
            symbol = re.fullmatch(r"\s*-\s+([a-f\d]+)\s+([a-f\d]+) {17}(\S.*)", line)
            if symbol:
                offset, size = (int(v, 16) for v in symbol.groups()[:2])
                if offset not in bodies or bodies[offset][1] != size:
                    raise ValueError("Symbol disagrees with a Wasm function boundary")
                idx = bodies[offset][0]
                names.setdefault(idx, symbol[3])
    if not bodies or len(names) != len(bodies):
        raise ValueError("Incomplete Wasm function map")
    for idx, name in exports.items():
        if idx in names and names[idx] != name:
            raise ValueError("Linker name disagrees with a known exported function")
    return names
