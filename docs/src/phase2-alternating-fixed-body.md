# Does precomputing the edit reduce latency or worker CPU?

Full policy evaluation added a median **0.698 ms** to client p95 over a
precomputed edit on the 8 KiB fixture. It was over 2 ms slower in ten of
32 matched windows and over 2 ms faster in ten. Full policy used more
worker CPU in **four of eight rounds**. These measurements give us no
repeatable CPU saving to attribute to precomputing the edit.

| Direct comparison | Median p95 difference | Median absolute p95 difference | Windows above +2 ms / below −2 ms | Median worker CPU difference per exchange | Rounds with higher CPU |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full policy minus fixed edit | +0.698 ms | 3.249 ms | 10 / 10 | −29.6 µs | 4/8 |
| Full-policy copy B minus identical copy A | +0.033 ms | 2.756 ms | 9 / 12 | −40.4 µs | 3/8 |

![Eight paired rounds. Full policy minus fixed edit changed sign across rounds for both client p95 and worker CPU. The two identical full-policy proxies also showed differences in both directions.](assets/alternating-fixed-body.svg)

Across 1,040 exchanges per proxy, the signed median CPU difference
between full policy and the fixed edit was −30.83 ms. The two identical
full-policy proxies differed by a median **absolute** 261.33 ms per
batch. In just three rounds, the CPU increase for full evaluation
exceeded the absolute difference between the two identical proxies in
that round. A negative signed median here cannot establish that parsing
JSON saves CPU.

The earlier, shorter batches showed full evaluation using more CPU in
11 of 16 rounds. The workloads and timing schedules differ. For the
release gate, the reference remains **7 of 16** VeilGuard–router pairs
within +2 ms. Both comparisons here use enforcing proxies. **The gate
remains open.** [Earlier fixed-body measurement](phase2-dispatch.md#did-precomputing-the-edit-meet-the-latency-target) ·
[Release reference](phase2-release-windows.md)

The next measurement will time the full evaluator and fixed-fixture
lookup directly inside one diagnostic Wasm build, by request and
response direction. Measuring the clock-read overhead alongside those
intervals will show which differences the diagnostic can resolve.
[Prior in-guest evaluation timings](phase2-policy-allocations.md#how-long-does-evaluation-take-inside-wasm)

## What changed between the two modes?

All 32 scored proxies loaded the same Rust Wasm artifact. In full-policy
mode, the filter evaluated each arriving JSON body. In fixed mode, it
evaluated the policy on the synthetic fixture at configuration load. It
then required a byte-for-byte match on the benchmark route before using
the prepared replacement. The decision to compare two identical
full-policy proxies in every round gave us a same-session reference for
variation. [Fixed-body design](phase2-dispatch.md#what-remains-when-the-edit-is-known-in-advance)

Both modes held the recipient's headers, verified the replacement by
reading it back, and emitted the same decision events. Before timing,
an HTTP/2 test left one request incomplete while a second request
completed. Only the complete request reached the upstream. Completing
the first request delivered the edited bytes. The full evaluator also
accepted an alternate synthetic value with the same redacted output.
The fixed mode denied that variation in each direction.

A separate fault build withheld the replacement write in each direction.
Both modes denied release. Mixing full and fixed roles denied the request
before upstream headers, and the retained release-reference artifact
rejected the experimental schema.

## How to read the measurements

Each of eight rounds ran two fresh proxy pairs. One pair compared full
policy with the fixed edit. The other compared two copies of full
policy, labeled A and B. Each pair shared a fixture that checked the
forwarded bytes. Each client checked the returned bytes. Comparison
order, the proxy warmed first and the proxy timed first were balanced
across the eight rounds.

Each proxy ran two Envoy workers with a one-CPU quota, a 100 ms quota
period and a 128 MiB memory limit. Four clients used fresh HTTP/1.1
connections with full downstream TLS 1.3 mutual authentication.
After 16 warmups per proxy, its four 256-exchange windows alternated
with its partner's. All 32 proxies handled 1,040 fresh upstream and
downstream connections apiece, giving **33,280 full handshakes**. We
verified **66,560 success events**, one per direction per exchange.

The client p95 difference compares the same window positions on the
two proxies. The table takes the median of those 32 signed differences.
The chart takes the median of the four differences in each round.
These windows share processes. Worker CPU sums the scheduler runtime
of both workers across warmup, timed windows and intervals when their
partner served traffic. Each CPU difference is a paired batch total
divided by 1,040 exchanges.

## Reproduce locally

Read the stored measurements with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/alternating-fixed-body.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). From the
repository root, rebuild the pinned artifacts and run the benchmark.

```sh
set -e
study="$PWD/tmp/alternating-fixed-body-replay"
mkdir -p "$study/baseline" "$study/probe" "$study/runner"
git archive 8ba0af4 | tar -x -C "$study/baseline"
git archive bb54709 | tar -x -C "$study/probe"
git archive d877cd4 | tar -x -C "$study/runner"
(cd "$study/baseline" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/probe" && bash scripts/build-wasm.sh --fixed-body && bash scripts/build-wasm.sh --fixed-body-faults)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-alternating-fixed-body.py" \
  --retained "$study/baseline/dist/veilguard-wakeup.wasm" \
  --control "$study/probe/dist/veilguard-fixed-body.wasm" \
  --fault "$study/probe/dist/veilguard-fixed-body-fault.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
