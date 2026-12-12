# Which Wasm function was running on the Envoy worker?

A sampled instruction can be traced to a compiled function in the exact VeilGuard
release module. V8 can inline several Rust routines into that function. A control
with a known hot loop shows how much that distinction matters.

## Follow one sample

1. **Find the generated code.** At startup in a disposable local proxy, enable
   V8’s basic perf map. Each entry describes an address range. Eligible Wasm
   entries also carry a module function index. The startup debugger detaches
   before traffic begins. [V8’s Linux perf integration](https://v8.dev/docs/linux-perf)
2. **Sample the workers.** Collect user-space instructions at a target of
   199 Hz on the two Envoy worker threads. For instructions in the perf map,
   accept an index only when all entries covering the address agree and its
   mapping is stable across the recording. Keep conflicting ranges, additions,
   other V8 code and unmatched addresses in separate counts.
3. **Look up the name.** Build the pinned Rust guest with the release linker’s
   out-of-band map. Verify the module digest, account for imported functions,
   match every body boundary and length, and cross-check exported names.
   The retained module has 728 definitions. The control has 729 and uses its
   own map. An unstripped rebuild changed the function, element and code
   sections, which would make index transfer unreliable.
4. **Read the result.** The name identifies the function containing the sampled
   machine instruction. Inlined routines can appear under their caller. Multiple
   names at the same linked function boundary share one index.

## Test the mapping with a known loop

In an archived copy of the Rust policy, a loop runs 400,000 iterations each
time `Policy::evaluate` processes a body. The control keeps the loop’s result
observable and preserves the expected response bytes. Function 364 is the loop.
Function 363 is its caller. The only run with V8 Wasm inlining disabled is the
first calibration in each session.

| Control setting | Session A | Independent repeat B |
| --- | ---: | ---: |
| Inlining disabled · samples assigned to loop / resolved | 135 / 138 | 397 / 414 |
| Default inlining · samples assigned to caller / resolved | 324 / 338 | 410 / 431 |

With default inlining the loop received zero samples by its own name in both
sessions. The calibration explains how a caller can dominate a profile even
when a callee contains the expensive work.

## What did the retained filter show?

| Session and run | All worker samples | Samples in V8 map | Resolved to a guest function |
| --- | ---: | ---: | ---: |
| A · first | 393 | 14 | 12 |
| A · second | 405 | 20 | 19 |
| B · first | 433 | 14 | 13 |
| B · second | 434 | 20 | 17 |
| **Total** | **1,665** | **68** | **61** |

![Two control sessions attribute at least 95 percent of resolved samples to the loop or its caller depending on inlining. The four retained runs resolve 12 of 14, 19 of 20, 13 of 14 and 17 of 20 perf-map samples.](assets/guest-symbols.svg)

The maps resolved 90% of instructions sampled inside them. Six of the
remaining seven landed in other V8 code and one had no matching range.
The 61 resolved samples spanned 34 compiled functions. The adapter’s `Http::headers`, guest allocator
`Dlmalloc::free`, and `memcmp` tied for first with five samples each. The two sessions ranked them differently.

The next measurement should extend the sampled windows with the retained
module and default inlining. Compare the leading functions across independent
runs before selecting an optimization. A function ranking based on five
samples is too sensitive to a single observation to justify a code change.

## What counts as evidence?

Each proxy serves 16 warmups followed by four 256-exchange windows. Two windows
enable sampling and two disable it. The order reverses at the next proxy.
Four clients send the same synthetic 8 KiB JSON over fresh mutual TLS
connections. The test verifies both request and response bytes, full handshakes
and redaction counters. Only summary counts, timings, artifact identifiers and
bounded symbol names from the public build enter the repository. Across the two
sessions the fixture verified 8,192 timed exchanges, 8,320 full handshakes
including warmups, and 16,640 expected redaction events.

This is an attribution experiment. Timing a proxy that emits code maps, without
a paired plain router, cannot score the +2 ms gate. The release reference still
records seven passes in 16 first-window pairs. [Release reference](phase2-release-windows.md)

## Reproduce locally

Read a saved session from the repository root with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/guest-symbols.json
python3 scripts/summarize-rate-sweep.py tests/host/guest-symbols-repeat.json
```

For a fresh run, use the [local arm64 Docker profiler setup](phase2-worker-profile.md#reproduce-locally),
the repository’s pinned Rust toolchain, and `c++filt` on the host. The helper
image verifies the public Envoy release against matching symbol data. Its
startup debugger shares the disposable proxy’s PID namespace and uses
`SYS_PTRACE` with networking disabled. The recording helper also needs
`PERFMON`. All traffic and profiling take place in the local fixture.

From a checkout containing runner commit `a39e1a5` and guest source commit
`557ae48`, use a fresh directory for each build.

```sh
set -e
mkdir -p tmp
study=$(mktemp -d "$PWD/tmp/guest-profile.XXXXXX")
bash tests/host/guest-symbols/build.sh "$study/fixtures"
docker build --platform linux/arm64 --target guest-symbols \
  -t veilguard-lab-cpu-profiler:guest-symbols tests/host/cpu-profile
.tools/host-tests/bin/python scripts/pilot-guest-symbols.py \
  --builds "$study/fixtures" > "$study/results.json"
python3 scripts/summarize-rate-sweep.py "$study/results.json"
```
