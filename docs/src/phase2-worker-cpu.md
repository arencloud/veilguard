# Where do the proxy workers spend the extra CPU?

On the sustained 8 KiB benchmark, the two Envoy workers together used a median
**80.7 ms more CPU per batch** with the mesh-qualified queue build than with
the plain router. Skipping email tokenization for decoded strings without an
`@` roughly halved the time spent evaluating the fixture's policy. The local
trial still exceeded the 2 ms added-p95 target in all four scored rounds.

## Measuring the workers

The pinned Envoy image returned HTTP 500 when asked to start its CPU profiler.
The local Docker runtime also denied a per-thread Linux performance event.
We read the scheduler runtime of each Envoy worker from its `schedstat`
before and after each batch, verifying both thread identities and positive CPU
deltas. These observations measure worker CPU directly. They give no function
stacks or separate TLS cost.

A batch included 16 warmups followed by 256 timed exchanges. The proxy had two
workers, one CPU with the original 100 ms quota period, and 128 MiB of memory.
Four clients established fresh mutual TLS for every exchange. The upstream
verified the request bytes and the client verified the response bytes. Each
round used fresh proxies and rotated run order. CPU totals include warmup.
End-to-end p95 excludes warmup.

| Change from the pinned queue build | Median worker CPU saved per batch | Range across four rounds |
| --- | ---: | ---: |
| Plain router | 80.7 ms | 71.4 to 88.1 ms |
| Omit the email detector from the synthetic policy | 6.7 ms | −3.2 to 16.7 ms |
| Suppress the host's Wasm info-level log output | 11.9 ms | −60.7 to 17.7 ms |

Each diagnostic changed one setting. The marker-only policy still removed the
field in both directions. The quiet host still executed the guest's event
formatting and logging call. Its wide range makes the cost of writing logs
uncertain. The table cannot assign the remaining worker CPU to individual
functions.

## A faster check for strings without an at sign

An ASCII mailbox requires an `@`. The detector now checks for that character
after JSON decoding, before splitting a string into candidate tokens. A string
containing an at sign goes through the full mailbox check. This also covers
an at sign encoded as `\u0040` deep inside a field selected for removal.

The timing builds measured elapsed policy evaluation inside the guest. The
large synthetic padding string contains no at sign. The table gives the range
of per-round medians over four runs with both detectors and logging enabled.

| Direction | Previous evaluation | Optimized evaluation |
| --- | ---: | ---: |
| Request | 23–24 µs | 10–11 µs |
| Response | 22–23 µs | 10 µs |

The ordinary binaries ran separately under the original sustained profile.
Each value below is the build's p95 minus its reference router's p95, in ms.

| Build | Round 1 | Round 2 | Round 3 | Round 4 |
| --- | ---: | ---: | ---: | ---: |
| Mesh-qualified queue | 7.508 | 8.338 | 5.096 | 4.906 |
| Local optimized queue | 9.140 | 2.379 | 10.858 | 2.136 |
| Second plain router | 1.678 | 0.826 | 2.746 | −0.650 |

The trial used less worker CPU than the pinned build in two rounds and more
in two. The isolated evaluation improvement was repeatable. A whole-proxy
CPU or latency improvement remains unproven. The four-attachment mesh record
still applies to the earlier module digest.

On local authenticated Envoy, the trial passed request and response redaction.
Native and Wasm decisions agreed on all 16 detector cases. Denials held across
split input and failed edits. The HTTP/2 tests passed concurrent editing,
cancellation and recovery.

The [hostcall study](phase2-hostcalls.md) follows this result through header
validation, body copies, and the approval protocol.

## Reproduce locally

Use the [local Docker benchmark setup](phase2-latency.md#reproduce-the-router-control).
The following commands build the baseline from the measured revision in an
ignored directory. The runner checks both baseline hashes against the existing
records. It writes only aggregate measurements to standard output.

```sh
set -e
mkdir -p tmp/worker-cpu/baseline tmp/worker-cpu/email-trial
git archive da87273 | tar -x -C tmp/worker-cpu/baseline
git archive 28287ca | tar -x -C tmp/worker-cpu/email-trial
for variant in wakeup wakeup-timing; do
  (cd tmp/worker-cpu/baseline && bash scripts/build-wasm.sh "--$variant")
  (cd tmp/worker-cpu/email-trial && bash scripts/build-wasm.sh "--$variant")
done
runner=scripts/benchmark-worker-cpu.py
old=tmp/worker-cpu/baseline/dist
trial=tmp/worker-cpu/email-trial/dist
.tools/host-tests/bin/python "$runner" --queue-module "$old/veilguard-wakeup.wasm"
.tools/host-tests/bin/python "$runner" --queue-module "$old/veilguard-wakeup.wasm" \
  --trial-module "$trial/veilguard-wakeup.wasm"
.tools/host-tests/bin/python "$runner" --guest-timing \
  --queue-module "$old/veilguard-wakeup-timing.wasm" \
  --trial-module "$trial/veilguard-wakeup-timing.wasm"
```

All 10,240 timed exchanges passed across the three studies. The digests and
per-round measurements are in `tests/host/worker-cpu.json`,
`tests/host/worker-cpu-trial.json`, and `tests/host/worker-cpu-evaluation.json`.
