# Which functions accounted for the apparent increase in shared-library CPU?

**Most of the increase landed in a perf map with a Wasm-entry frame.**
In the new eight-round session, the profiler assigned 197 VeilGuard
samples and 58 plain-router samples to its original shared-library
bucket. Inspecting the mappings accounted for all 139 extra samples.

| Mapping of the sampled instruction | Plain router | VeilGuard | Median extra samples per round | Rounds higher under enforcement |
| --- | ---: | ---: | ---: | ---: |
| Verified libc image | 58 | 88 | +4 | 5/8 |
| Perf map with a Wasm-entry ancestor | 0 | 109 | +15.5 | 8/8 |

Of the 109 perf-map samples, **102** had
`v8::internal::Execution::CallWasm` as the nearest frame from the
Envoy executable, and **7** had `wasm::Func::call`. The specific
guest function remained unresolved. Across all components, the run
collected 1,889 router samples and 2,475 VeilGuard samples.

## Which libc calls could be identified?

All 146 libc leaf samples resolved to named functions. Memory operations
were common on both proxies. The table shows selected paths to distinguish
filter work from operations also observed during plain routing.

| Sampled libc instruction | First recorded caller | Plain router | VeilGuard |
| --- | --- | ---: | ---: |
| `__memcpy_generic` | `v8::internal::wasm::memory_copy_wrapper` | 0 | 4 |
| `__memcpy_generic` | `Envoy::Extensions::Common::Wasm::Buffer::copyTo` | 0 | 3 |
| `__GI___memset_generic` | `OPENSSL_free` | 3 | 3 |
| `epoll_pwait` | `epoll_dispatch` | 4 | 7 |

Seven copy samples identify two Wasm-related copy paths. Their counts
are too small to estimate how much client latency either path added.
The 109 perf-map samples give a broader reason to test guest-code
generation while preserving the enforcement and byte-verification logic.

Enabling stack sampling changed median client p95 by **+1.11 ms** on
VeilGuard and **−0.18 ms** on the router. VeilGuard’s median added p95
over the router was **+14.23 ms** in on windows and **+19.31 ms** in off
windows. Each mode met +2 ms in 6 of 16 comparisons. The build trial
below used fresh proxies with the profiler absent.

## Did a smaller Rust guest meet the latency target?

**Keep the retained release build.** Switching the same Rust source from
release optimization level `3` to `s` reduced the Wasm file from
384,792 to 326,822 bytes (**15.1%**). It met the +2 ms target in **5 of
8** first-window comparisons and missed in three. A clean rebuild
produced a byte-identical candidate.

| Uninstrumented build | Median added p95 over its round’s plain router | Rounds at or below +2 ms |
| --- | ---: | ---: |
| Retained release, control A | +2.45 ms | 4/8 |
| Retained release, control B | +1.90 ms | 4/8 |
| Size-optimized candidate | −2.28 ms | 5/8 |

The negative candidate median describes its comparison with the
router. To compare the builds directly, subtract the mean p95 of the
two release controls from the candidate in each round. The median of
those paired differences was **+1.39 ms**. The identical controls
themselves differed by a median absolute **4.90 ms**. The candidate
finished below both controls twice, between them four times and above
both twice. Its median paired worker CPU difference was **+15.86 ms
per batch**, with a **130.09 ms** median absolute gap between controls.

![The mapping chart separates 109 perf-map samples from the 88 verified libc samples under enforcement. The eight-round compiler trial shows three candidate points above the +2 ms line.](assets/worker-callers.svg)

The trial verified all 8,192 timed exchanges, 8,704 full handshakes
including warmups and 13,056 expected redaction events. The Phase 2
latency gate remains open. The follow-up pilot enabled V8 code maps in fresh proxies and tested
function-level attribution with a known hot loop.
[Mapping worker samples to Wasm functions](phase2-guest-symbols.md)
[Release reference](phase2-release-windows.md)

## How were the callers identified?

The call-chain study repeated the eight-round worker benchmark. Each
configuration served 4,096 sampled exchanges across rounds and the same number
with sampling disabled. Workers handled the same synthetic 8 KiB JSON,
four clients and full mutual TLS handshakes under a one-CPU quota.
Both ends checked the bytes. The runner verified all 16,640
full handshakes including warmups, and all 16,640 expected redaction
events. [Sampling windows and traffic order](phase2-worker-profile.md#how-did-the-onoff-comparison-work)

The helper sampled only the two workers’ user-space instructions at a
target of 199 Hz. Linux perf collected up to 32 frame-pointer entries.
The immediate caller is the first frame above the leaf in the recorded
chain. The nearest Envoy frame is the first ancestor mapped to the
pinned Envoy executable, which includes V8. Inlining, tail calls and
omitted frame pointers can hide intermediate functions. A Wasm entry
frame identifies a call path but cannot name the executing guest
function. [Linux perf call-graph modes](https://man7.org/linux/man-pages/man1/perf-record.1.html)

The helper matched the pinned release libraries to Ubuntu debug symbols
by ELF build ID. It kept the original cross-study bucket so every sample
could be accounted for, then split it by mapping, leaf function, caller
and nearest Envoy frame. Raw addresses and call chains stayed inside
the disposable helper. Only counts with bounded labels from the public
binaries entered the measurement record. The two profiling sessions had
different sample totals, so this study measures how the bucket divides
in the new session.

## How was the compiler trial scored?

Each of eight fresh rounds ran a plain router, the candidate, and two
instances of the same retained module. Their order was balanced by
position and predecessor. After 16 warmups each instance served its
first 256-exchange window with sampling disabled and the profiler
absent. The fixture and client verified the expected bytes. Enforcement,
denial, and final-byte hold checks ran before scoring. The threshold
applies to the direct candidate-minus-router p95 in each round.

Both binaries used thin LTO, the pinned Rust toolchain, the same source
and the same guest memory limit. The only build setting varied was
Cargo’s release optimization level. The serialized module size measures
artifact size. Resident machine-code size and instruction-cache behavior
were outside this experiment. [Cargo optimization levels](https://doc.rust-lang.org/cargo/reference/profiles.html#opt-level)

## Reproduce locally

Read the two checked-in records with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/worker-callers.json
python3 scripts/summarize-rate-sweep.py tests/host/opt-size.json
```

For a fresh run, use the [local arm64 Docker profiler setup](phase2-worker-profile.md#reproduce-locally).
From the repository root, build both filters and the isolated helper.

```sh
set -e
study="$PWD/tmp/worker-callers-replay"
mkdir -p "$study/baseline" "$study/candidate" "$study/runner"
git archive 557ae48 | tar -x -C "$study/baseline"
git archive 557ae48 | tar -x -C "$study/candidate"
git archive 7ec0a57 | tar -x -C "$study/runner"
(cd "$study/baseline" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/candidate" && CARGO_PROFILE_RELEASE_OPT_LEVEL=s bash scripts/build-wasm.sh --wakeup)
docker build --platform linux/arm64 --target callers -t veilguard-lab-cpu-profiler:callers \
  "$study/runner/tests/host/cpu-profile"
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-worker-profile.py" \
  --callers --retained "$study/baseline/dist/veilguard-wakeup.wasm" >"$study/callers.json"
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-sustained-release.py" \
  --retained "$study/baseline/dist/veilguard-wakeup.wasm" \
  --opt-size "$study/candidate/dist/veilguard-wakeup.wasm" >"$study/size.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/callers.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/size.json"
```
