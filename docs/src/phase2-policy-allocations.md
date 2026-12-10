# What does decoding a JSON string cost?

On the sustained 8 KiB fixture, borrowing unescaped JSON strings reduced
native policy evaluation from **six allocations to three** and saved
**8,177 bytes per body**. One escape in the long padding value cut that
saving to 14 bytes. The trial merits a local Envoy comparison on the
[sustained latency profile](phase2-sustained-release.md). Its effect on
the 2 ms added-p95 target is still unmeasured.

## What did the allocator count?

Each cell reports one evaluation. Requests and responses produced the same
counts. The number in parentheses is the count of reallocations, recorded
separately from allocations.

| 8,192-byte input | Ordinary allocations (reallocations) | Trial allocations (reallocations) | Ordinary bytes | Trial bytes | Bytes saved |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original sustained fixture | 6 (0) | 3 (0) | 16,665 | 8,488 | 8,177 |
| One escape in the padding value | 7 (1) | 5 (1) | 24,818 | 24,804 | 14 |
| One escape in each member name | 8 (0) | 7 (0) | 16,671 | 8,518 | 8,153 |

The evaluator checks two member names and one string value in this fixture.
The ordinary decoder creates an owned string for each. With
`lab-borrowed-strings` enabled, Serde can lend the evaluator a slice of the
input for an unescaped string. For an escaped string, it still supplies
decoded text. Both builds run detectors on decoded text, compare decoded
keys for duplicates and selectors, and copy the original spelling of
retained tokens into the output buffer.

Escaping only the seven-byte names leaves the large value available to
borrow. Escaping the value leaves only the two names available to borrow.
The 8,192-byte output reservation is present in every successful evaluation.

## How to reproduce it

From the repository root, use the [host-test Python environment](phase1.md#reproduce-locally)
and the pinned Rust toolchain.

```sh
.tools/host-tests/bin/python scripts/benchmark-policy-allocations.py
```

The runner reuses the proxy study's input, expected bytes and two-direction
policy. It shortens the synthetic padding in the escaped controls to keep
wire length fixed. A single-threaded release binary compiles the policy
before taking allocator snapshots immediately before and after each
`Policy::evaluate` call. Allocated bytes include requested allocation
sizes and increases in size from reallocation. Peak memory, allocator
overhead, logging and proxy time are outside the measurement.

Each build checked all 256 outputs per direction and fixture against the
expected bytes and required identical allocation counts on every iteration.
Two complete runs on native arm64 macOS with Rust 1.100.0 produced identical
aggregates. The stored report is `tests/host/policy-allocations.json`.

The benchmark uses the MIT-licensed `stats_alloc` 0.1.10 as a native-only
development dependency. The pinned release has no dependencies. Its stable
implementation forwards to the system allocator and counts operations with
atomics. Its release changelog dates to 2022, so the exact version and
counter semantics should be reviewed when updating it. Cargo excludes it
from the Wasm runtime dependency tree.

The same native tests passed with both decoders, including escaped detector
matches in removed fields, duplicate keys in both insertion orders and
byte-exact retained Unicode. Next, run the trial through the Envoy wire and
rollback suites, then compare it against a same-source build with ordinary
string decoding. Keep success-event logging identical in that comparison.
