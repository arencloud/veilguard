"""At-most-once synthetic pod jobs across interrupted Kubernetes exec streams.

Only the transport wrapper is retried. A claimed job never executes again.
Results and diagnostics stay in the owned pod until namespace cleanup.
"""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

WORKER = r"""
import contextlib, io, json, os, traceback
from pathlib import Path

class BoundedOutput(io.StringIO):
    def write(self, value):
        if self.tell() + len(value) > 65536:
            raise ValueError("Synthetic job output exceeds bound")
        return super().write(value)

def execute(script, directory):
    directory = Path(directory)
    output, errors = BoundedOutput(), BoundedOutput()
    status = 0
    try:
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            exec(compile(script, "<synthetic-probe>", "exec"), {"__name__": "__main__"})
    except BaseException:
        status = 1
        (directory / "diagnostic").write_text(traceback.format_exc())
    result = {"complete": True, "exit_code": status}
    if status == 0:
        result["output"] = output.getvalue()
    (directory / "stderr").write_text(errors.getvalue())
    (directory / "result.partial").write_text(json.dumps(result))
    os.replace(directory / "result.partial", directory / "result.json")
"""


def instance(root="/tmp/veilguard-jobs"):
    """A private per-container token; bootstrap has no traffic side effects."""
    os.umask(0o077)
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = root / "instance"
    try:
        with marker.open("x") as output:
            output.write(uuid.uuid4().hex)
    except FileExistsError:
        pass
    return marker.read_text()


def launch(script, nonce, root="/tmp/veilguard-jobs", expected_instance=None):
    if (
        len(script.encode()) > 65536
        or len(nonce) != 32
        or any(c not in "0123456789abcdef" for c in nonce)
    ):
        raise ValueError("Invalid bounded synthetic job")
    os.umask(0o077)
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if expected_instance is None:
        expected_instance = instance(root)
    marker = root / "instance"
    if not marker.exists() or marker.read_text() != expected_instance:
        print(json.dumps({"complete": True, "exit_code": 1}))
        return
    directory = root / nonce
    fingerprint = hashlib.sha256(script.encode()).hexdigest()
    deadline = time.monotonic() + 90
    try:
        directory.mkdir(mode=0o700)
        claimed = True
    except FileExistsError:
        claimed = False
    if claimed:
        (directory / "input.sha256").write_text(fingerprint)
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                WORKER + "\nexecute(" + repr(script) + "," + repr(str(directory)) + ")",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            process.wait(timeout=90)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        if not (directory / "result.json").exists():
            print(json.dumps({"complete": True, "exit_code": 1}))
            return
    else:
        # A lost response can be recovered, but a different job cannot reuse
        # the claim. A creator crash before launch fails without replaying it.
        while not (directory / "input.sha256").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        if (
            not (directory / "input.sha256").exists()
            or (directory / "input.sha256").read_text() != fingerprint
        ):
            print(json.dumps({"complete": True, "exit_code": 1}))
            return
        while not (directory / "result.json").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
    result = directory / "result.json"
    print(result.read_text() if result.exists() else json.dumps({"complete": False}))
