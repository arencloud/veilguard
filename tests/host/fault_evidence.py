"""Fixed classifications of private host evidence; never return input values.

Use before/after samples from one isolated proxy process with one fault armed.
Host logs are private. This establishes an observed request-callback failure,
not coverage of all workers, response callbacks, or host-process memory pressure.
"""
import re

MAX_LOG_BYTES = 4 * 1024 * 1024
RUNTIME_FAILURE = re.compile(r"Function: proxy_on_request_headers failed:.*(?:RuntimeError|unreachable)")


def snapshot(stats, logs, role, fault):
    if role not in ("front", "back", "single") or fault not in ("trap_on_request", "exhaust_memory_on_request"):
        raise ValueError("Unsupported fixed fault profile")
    if not isinstance(logs, str) or len(logs.encode()) > MAX_LOG_BYTES:
        raise ValueError("Private host log exceeds evidence bound")
    suffix = "memory_attempts" if fault == "exhaust_memory_on_request" else "trap_attempts"
    name = f"wasmcustom.veilguard.lab.{role}.{suffix}"
    values = [entry["value"] for entry in stats["stats"] if entry.get("name") == name]
    if len(values) > 1 or any(type(value) is not int or value < 0 for value in values):
        raise ValueError("Ambiguous fixed fault counter")
    return {"attempts": values[0] if values else 0,
            "request_runtime_errors": sum(bool(RUNTIME_FAILURE.search(line)) for line in logs.splitlines())}


def compare(before, after):
    monotonic = all(after[key] >= before[key] for key in ("attempts", "request_runtime_errors"))
    reached = monotonic and after["attempts"] > before["attempts"]
    failed = monotonic and after["request_runtime_errors"] > before["request_runtime_errors"]
    return {"fault_branch_reached": reached, "request_runtime_failure_observed": failed,
            "runtime_cause_verified": reached and failed}
