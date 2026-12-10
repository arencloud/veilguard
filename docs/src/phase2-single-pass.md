# Does one pass over request headers save worker CPU?

The single-pass build used less worker CPU than both two-pass controls in
**five of eight rounds**. Relative to the two controls' mean within each
round, its median saving was **11.843 ms per batch**. Two runs of the
identical control differed by a median absolute **17.216 ms**. The CPU
saving warrants a closer look at the header checks themselves.

**Keep single-pass admission experimental.** It added a median **5.951 ms**
over the router at client p95, meeting the +2 ms target in **one of eight
rounds**. The Phase 2 latency gate remains open.

| Build | Median added p95 over router | Rounds at or below +2 ms | Median combined worker CPU per batch |
| --- | ---: | ---: | ---: |
| Plain router | Baseline | — | 389.041 ms |
| Two-pass control A | +2.181 ms | 4/8 | 460.298 ms |
| Two-pass control B | +3.911 ms | 1/8 | 467.446 ms |
| Single-pass trial | +5.951 ms | 1/8 | 454.771 ms |

The median **within-round** p95 difference between single pass and the
mean of its controls was **+0.051 ms**. The corresponding median absolute
gap between controls was 2.288 ms. The table takes each build's median
independently, which explains why subtracting the table entries gives a
different result.

![Single-pass CPU fell below both controls in five rounds. Client p95 met the dashed +2 ms target only in round six.](assets/single-pass.svg)

All **8,192 timed exchanges** completed with the expected request and
response bytes and a full mTLS handshake. Each enforcing profile emitted
exactly 2,176 success events per direction including warmups.

The worker totals include TLS, Envoy and all other filter work. The next
measurement will time the Rust header checks inside Wasm for small and
larger synthetic header maps, with the body and policy held constant. That
will show whether the cost of the second pass grows with the field count.

## How can one pass preserve denial order?

Both builds read one request-header map per filter role when a JSON policy
protects requests. The two-pass build checks the method and path, verifies
scope and peer policy, then scans the map for representation fields. The
single-pass trial uses the same Rust field checks. It computes the method,
path and representation verdict together, then consumes those results at
the original decision points.

An invalid content type or conflicting length stops further representation
work. The loop continues checking scope fields, including any later
duplicate method or path. Only an admitted route with a matching peer can
act on a successful representation result. Response-only policies still use
the individual method and path reads at request admission.

| Conditions on the same request | First observed denial |
| --- | --- |
| Unsupported method and an unsupported content type | `scope` |
| Unmatched path and an unsupported content type | `scope` |
| Matched route, mismatched filter roles' policies, unsupported content type at the back filter | `pair-mismatch` |
| Matched route, matching pair, unsupported content type on a protected request | `headers` |

## What did we verify?

In the native comparison, 12 synthetic fields were paired in every ordered
combination and rotated through four positions alongside the method and path.
All 576 checks agreed on scope and, for admitted scopes, representation.
The cases included repeated pseudo-headers, mixed-case names, malformed or
over-limit lengths and a query containing a non-UTF-8 byte.

On local Envoy, the prior two-pass artifact, the same-source two-pass build
and the single-pass build each passed 27 route and media checks across all
three protection directions, plus the mismatched-pair case. Every denied
request left the recipient's header count unchanged. Both scored builds
also agreed with the native CLI on 16 detector cases and passed exact-edit,
HTTP/2 concurrency, timeout, failure-injection, in-flight policy reload and
binary rollback checks.

## How to read the measurements

Each of eight rounds ran a plain router, the same two-pass artifact twice,
and one single-pass build. Each occupied each position twice. We used two
workers sharing one CPU with a 100 ms quota period, four clients, a 128 MiB
proxy memory limit, and 8 KiB synthetic JSON. Every exchange used fresh
connections and a verified full TLS 1.3 handshake with mutual authentication
on the downstream connection.

The release score subtracts each round's router p95. The paired build
comparison subtracts the mean of that round's two controls from the trial
before taking the median across rounds. Client p95 uses 256 timed exchanges
per proxy. Combined worker CPU includes the 16 warmups and the timed
exchanges. Both controls and the trial were uninstrumented.

## Reproduce locally

To inspect the stored measurements, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/single-pass.json
```

For a fresh run, start Docker and use the repository's [host-test Python environment](phase1.md#reproduce-locally).
From the repository root, run

```sh
set -e
study="$PWD/tmp/single-pass-replay"
mkdir -p "$study/current" "$study/previous" "$study/retained"
git archive 2904bd6 | tar -x -C "$study/current"
git archive d4b2c62 | tar -x -C "$study/previous"
git archive 557ae48 | tar -x -C "$study/retained"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/previous" && bash scripts/build-wasm.sh --scope-snapshot && bash scripts/build-wasm.sh --scope-snapshot-faults)
(cd "$study/current" && cargo test --workspace --locked --all-features &&
  cargo build --locked -p veilguard-cli &&
  for variant in --scope-snapshot --scope-snapshot-faults --single-pass --single-pass-faults; do
    bash scripts/build-wasm.sh "$variant" || exit 1
  done)
runner="$study/current/scripts"
dist="$study/current/dist"
rollback="$study/retained/dist/veilguard-wakeup.wasm"
image=$(python3 -c 'import json; print(json.load(open("tests/host/scope-snapshot.json"))["envoy_image"])')
.tools/host-tests/bin/python "$runner/test-policy-host.py" --image "$image" --variant scope-snapshot \
  --module-dir "$study/previous/dist" --rollback-module "$rollback"
for variant in scope-snapshot single-pass; do
  .tools/host-tests/bin/python "$runner/test-policy-host.py" --image "$image" --variant "$variant" \
    --rollback-module "$rollback"
done
.tools/host-tests/bin/python "$runner/benchmark-sustained-release.py" \
  --retained "$dist/veilguard-scope-snapshot.wasm" --single-pass "$dist/veilguard-single-pass.wasm" \
  >"$study/results.json"
python3 "$runner/summarize-rate-sweep.py" "$study/results.json"
```
