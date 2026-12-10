# Does one request-header snapshot reduce latency?

Reusing the request-header map for route admission cut measured header and
identity reads from **12 to 8 per exchange** with both directions protected.
The trial added a median **3.741 ms at client p95** over the router and met
the +2 ms target in **two of eight rounds**. Keep the feature experimental.
The Phase 2 latency gate remains open.

| Build | Median added p95 over router | Rounds at or below +2 ms | Median combined worker CPU per batch |
| --- | ---: | ---: | ---: |
| Plain router | Baseline | — | 388.571 ms |
| Ordinary build, control A | +5.970 ms | 0/8 | 454.723 ms |
| Ordinary build, control B | +5.615 ms | 1/8 | 463.872 ms |
| Snapshot trial | +3.741 ms | 2/8 | 470.829 ms |

Relative to the mean of the two ordinary controls **within each round**,
the trial lowered client p95 by a median **2.916 ms** and increased worker
CPU by **6.346 ms per batch**. It had lower p95 than both controls in five
rounds and higher worker CPU than both in five. The two identical controls
had a median absolute gap of 2.144 ms at p95 and 4.173 ms of worker CPU.

![Eight matched rounds of snapshot admission and ordinary controls. The snapshot build cleared the +2 ms target in rounds two and three.](assets/scope-snapshot.svg)

The diagnostic control recorded **3,264 reads over 272 exchanges**, and the
trial recorded **2,176 over 272**. Each filter role saved the separate
lookups of the request method and path. In the ordinary timing runs, all
**8,192 timed exchanges** completed with the expected request and response
bytes and full mutual-TLS handshakes. Each enforcing profile emitted 2,176
success events per direction including warmups.

The trial visits the captured fields once for scope and again for
representation checks. A follow-up can combine those two passes, preserve
the existing denial order, and measure worker CPU and p95 against this
two-pass implementation. The whole-worker timings here cannot assign the
extra CPU to a particular loop.

## Which requests use the snapshot?

| Policy direction | Request admission in the trial | Representation checks |
| --- | --- | --- |
| Request only | Read the request map once. Borrow the method and path from it. | Validate that same map before inspecting the request body. |
| Both | Use the same request path as request-only protection. | Validate the captured request map and read the response map when the response arrives. |
| Response only | Read the method and path individually to establish route scope. | Validate the response map when it arrives. |

Each filter checks peer identity first. For a protected JSON request it looks
for exactly one `:method` and one `:path` in the captured map. It admits GET
and POST for an exact configured path, ignoring the query during matching.
The filter still checks peer policy agreement, repeated fields, encoding,
signatures and body bounds. The snapshot lives only inside the request-header
callback. Each filter role reads its own map.

## How we checked enforcement

The ordinary and trial binaries each passed 21 HTTP/1.1 admission checks.
For every direction we exercised GET and POST with a query, an unsupported
method, a case-changed path, a child path, an unrelated path carrying the
configured path in its query, and a request with a text/plain body. A
response-only policy admitted the last request and edited its response.
Every denial returned the expected category and left the recipient's
request-header count unchanged.

Native tests covered duplicate or absent pseudo-headers and a non-UTF-8
byte in a query. Both Wasm builds agreed with the native CLI on 16 detector
cases. The Envoy suite verified exact edits, final-byte holds, concurrent
HTTP/2 streams, fault handling, an in-flight policy update and rollback to
the previously qualified module on either filter role.

## How to read the measurements

For the host-call count, each instrumented build ran 272 complete exchanges
with both directions protected. The runner waited for the diagnostic counters
to flush and checked all success events and body calls. The read counter
includes header and peer identity operations. Each ordinary timing run used
a build with instrumentation disabled.

Eight rounds rotated the router, two byte-identical same-source controls and
the trial. Each occupied each position twice. Each fresh proxy had two
workers, one CPU with a 100 ms quota period, and a 128 MiB memory limit.
Four clients sent 8 KiB synthetic JSON over fresh HTTP/1.1 connections using
full TLS 1.3 handshakes with mutual authentication. The fixture verified the
request bytes and the client verified the response bytes.

The release score subtracts the same round's router p95. To estimate the
build difference, subtract the mean of the two ordinary readings in each
round from the trial and then take the median. Client p95 covers the 256
timed exchanges per proxy. Combined worker CPU also includes the 16 warmups.

## Reproduce locally

To inspect the stored measurements, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/scope-snapshot.json
```

For a fresh run, start Docker and use the repository's [host-test Python environment](phase1.md#reproduce-locally).
From the repository root, run

```sh
set -e
study="$PWD/tmp/scope-snapshot-replay"
mkdir -p "$study/current" "$study/retained"
git archive d4b2c62 | tar -x -C "$study/current"
git archive 557ae48 | tar -x -C "$study/retained"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/current" &&
  cargo build --locked -p veilguard-cli &&
  for variant in --wakeup --wakeup-faults --scope-snapshot --scope-snapshot-faults \
    --hostcalls --scope-snapshot-hostcalls; do bash scripts/build-wasm.sh "$variant" || exit 1; done)
runner="$study/current/scripts"
dist="$study/current/dist"
image=$(python3 -c 'import json; print(json.load(open("tests/host/lto.json"))["envoy_image"])')
for variant in wakeup scope-snapshot; do
  .tools/host-tests/bin/python "$runner/test-policy-host.py" --image "$image" --variant "$variant" \
    --rollback-module "$study/retained/dist/veilguard-wakeup.wasm"
done
.tools/host-tests/bin/python "$runner/benchmark-sustained-release.py" \
  --retained "$dist/veilguard-wakeup.wasm" --scope-trial "$dist/veilguard-scope-snapshot.wasm" \
  >"$study/results.json"
python3 "$runner/summarize-rate-sweep.py" "$study/results.json"
```
