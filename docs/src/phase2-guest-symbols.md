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

## Do the same functions lead in longer runs?

The follow-up used six fresh proxies with the same retained guest, Envoy build,
profiler image, default V8 inlining, four clients, one-CPU quota and synthetic
8 KiB messages. Each window grew from 256 to 2,048 exchanges. Every run had
two sampled windows and two sampling-off windows. The order reversed at each
new proxy. The profiler combined the two sampled windows within each run.

Before collecting the counts, the study set a rule for choosing a Rust change.
A compiled function had to lead outright in at least four of six runs. A tie
gave neither function a win. The rule tests repeatability across fresh proxies.
The counts describe on-CPU work, so even a repeatable leader would still need
an uninstrumented comparison against the retained filter and a plain router.

| Compiled guest function | Run 1 | Run 2 | Run 3 | Run 4 | Run 5 | Run 6 | Outright leads |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `memcmp` | **19** | 9 | **19** | 13 | **17** | **12** | 4 |
| `Parser::checked_string` | 9 | **17** | 11 | **16** | 7 | 7 | 2 |
| All resolved guest samples | 137 | 133 | 130 | 171 | 173 | 158 | |

![Guest sample counts by function and run. The two leaders were memcmp in four runs and the JSON parser’s checked_string in two.](assets/extended-guest-profile.svg)

Of 21,136 worker samples, 1,017 landed in V8’s map and 902 resolved across
80 guest functions. The remaining map samples comprised 75 in other V8 code
and 40 with no matching range. The profiler assigned 89 resolved samples to
`memcmp` (9.9%). The runner verified 49,152 timed exchanges, 49,248 full
handshakes including warmups, and 98,496 expected redaction events. An earlier
session ended during its second proxy on a TLS EOF. The complete six-run
session had zero interrupted attempts.

`memcmp` is shared by several comparisons. One concrete use is checking the
body read back from Envoy against the intended replacement. The 8 KiB fixture
preserves the large padding field, so this check compares almost the entire
body in both directions. The function samples identify a place to try a change.
Attribution to this particular caller is a hypothesis.

### Can a word-wise readback comparison meet the latency gate?

The isolated Rust candidate compares lengths, loads corresponding eight-byte
words, accumulates every differing bit, and compares the remaining zero to
seven bytes. Missing readbacks, length mismatches and byte mismatches still
deny release. Comparing Wasm disassemblies confirmed the body callback’s
direct `memcmp` call was replaced by a call to a function containing 64-bit
loads, XORs and ORs.

Two builds from fresh copies of the retained source produced identical
candidate bytes. Native tests covered every single-byte mismatch for lengths
up to 65, unaligned subslices, unequal lengths, and differences at selected
positions in an 8,193-byte buffer. The candidate and its fault-injection
companion also passed the real Envoy checks for withheld writes, expired
deadlines, request and response blocking, HTTP/2 recovery, and binary rollback.

**Keep the retained filter.** With profiling disabled, the word-wise
candidate met the +2 ms added p95 target in five of eight first windows.
The two byte-identical release controls met it in six and five.

| Uninstrumented filter | Median added p95 over same-round router | Rounds at or below +2 ms |
| --- | ---: | ---: |
| Retained release A | −5.37 ms | 6 / 8 |
| Retained release B | −0.05 ms | 5 / 8 |
| Word-wise readback | +0.25 ms | 5 / 8 |

The candidate’s median paired p95 difference from the mean of the two release
controls was **+0.23 ms**. The identical controls differed by a median absolute
**13.91 ms**. The candidate fell below both controls twice, between them four
times, and above both twice. Worker CPU time per 256-exchange batch had a median
paired difference of +163.99 ms and a median absolute control gap of 588.80 ms.

All eight rounds checked the response and upstream request bytes. They verified
8,192 timed exchanges, 8,704 full handshakes including warmups, and 13,056
expected redaction events. The changes stay in the trial fixture. The large
control gap makes another small Rust change difficult to evaluate with this
setup. The follow-up moved the client and the proxy into an arm64 Linux VM and
repeated both release controls under the same one-CPU quota.
[Release controls on arm64 Linux](phase2-linux-controls.md)

## What counts as evidence in the calibration sessions?

Each calibration-session proxy serves 16 warmups followed by four 256-exchange windows. Two windows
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
python3 scripts/summarize-rate-sweep.py tests/host/extended-guest-profile.json
python3 scripts/summarize-rate-sweep.py tests/host/readback-words.json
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

To repeat the longer measurement, use runner commit `5c58dc1` or later and
the same retained fixture and helper image. The runner lets the lab settle for
20 seconds between proxies. A TLS EOF discards the entire affected run. A
single retry starts a fresh proxy and records the interruption count. A second
EOF or a failed integrity check stops the study.

```sh
.tools/host-tests/bin/python scripts/pilot-guest-symbols.py --extended \
  --builds "$study/fixtures" > "$study/extended.json"
python3 scripts/summarize-rate-sweep.py "$study/extended.json"
```

To test the readback candidate, use the trial runner from `28886fb` with the
same baseline. The build script copies the pinned source into a new directory,
applies the isolated change, and builds the ordinary and fault-injection
modules. On the local Docker fixture run

```sh
bash tests/host/readback-trial/build.sh "$study/trial"
retained="$study/fixtures/retained/dist/veilguard-wakeup.wasm"
candidate="$study/trial/dist/veilguard-wakeup.wasm"
image=$(python3 -c 'import json; print(json.load(open("tests/host/worker-profile.json"))["envoy_image"])')
.tools/host-tests/bin/python "$study/trial/scripts/test-policy-host.py" \
  --variant wakeup --image "$image" --rollback-module "$retained"
.tools/host-tests/bin/python scripts/benchmark-sustained-release.py \
  --retained "$retained" --readback-words "$candidate" > "$study/readback.json"
python3 scripts/summarize-rate-sweep.py "$study/readback.json"
```
