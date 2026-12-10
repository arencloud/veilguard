# Does reusing the selected rule reduce latency?

On the one-CPU release profile, reusing the rule selected at request admission
added **4.61 ms** at client p95 over the plain router. It met the +2 ms target
in **one of eight rounds**. The ordinary filter built from the same source
added **3.63 ms** and met the target in **three rounds**. Rule reuse stays
behind the experimental Cargo feature. The Phase 2 latency gate remains open.

| Build | Median added p95 over the router | Rounds at or below +2 ms | Median worker CPU per batch |
| --- | ---: | ---: | ---: |
| Plain router | Baseline | — | 392.75 ms |
| Retained Phase 2 filter | +5.50 ms | 1/8 | 462.26 ms |
| Same source, ordinary lookup | +3.63 ms | 3/8 | 462.24 ms |
| Same source, rule reuse | +4.61 ms | 1/8 | 464.45 ms |

![Eight paired rounds show added client p95 and worker CPU for each build. Rule reuse cleared the dashed latency target in one round.](assets/rule-reuse.svg)

Comparing the trial directly with its ordinary build *within each round*
gave a median change of **+0.505 ms in client p95** and **−0.21 ms of worker
CPU per batch**. Each metric improved in four rounds and worsened in four.
CPU includes warmup. Client p95 uses the 256 timed exchanges per proxy.
The table reports each build's median independently, so subtracting its
columns gives a different result from pairing first.

All **8,192 timed exchanges** completed with the expected request and
response bytes and a verified full TLS 1.3 handshake. Including warmup,
each enforcing build emitted exactly 2,176 success events per direction.

The fixture uses two rules, one per direction. The result applies to that
policy and workload. The retained build itself scored +5.50 ms here and
+3.29 ms in the [previous full-handshake study](phase2-handshakes.md).
The next measurement should run the identical retained binary twice in each
round against a matched router to quantify the variation in p95 and worker
CPU before judging another small optimization.

## What does a stream keep?

On request headers the ordinary Wasm filter checks the path and each protected
direction against its compiled policy. It keeps a copy of the path. On the final
body callback it uses that path and direction to find the rule again.

With `lab-rule-reuse`, each protected direction gets a handle containing the
rule's index and a Rust `Rc<Policy>` that owns the immutable rules and limits.
The index stays private. The body callback can supply only the complete body
to the handle. Request and response rules occupy separate slots. Releasing
the stream drops its handles. A configuration update can therefore admit new
streams while an earlier stream finishes against its original policy.

Both paths call the same evaluator. It checks bounds, detects prohibited
values, rejects malformed or ambiguous JSON, removes the selected fields and
validates the resulting JSON. The host still holds headers until it verifies
the edited bytes and receives approval from its peer filter.

## What passed before scoring?

- The native suite compared admitted and freshly looked-up rules across the
  16-case detector corpus. A same-path reload also changed the selected field,
  detector list and body-size limit. Each generation produced the expected
  bytes and block reasons even after the caller dropped both policy references.
- Stock Envoy ran the same corpus against the native CLI. Authenticated HTTP/2
  streams exercised split-body detection, cancellation and recovery. Write
  verification failures and timeouts produced a single closed decision.
- For each filter role, a client sent one byte, the host activated a new
  extension configuration, and a fresh request was denied for policy mismatch
  before reaching the fixture. The rest of the held request completed under
  its original policy with the expected edit. Both roles also passed binary
  rollback to the retained build.

## How to reproduce it

The four configurations rotate through all four positions twice over eight
rounds. Each uses a fresh proxy, two Envoy workers sharing a one-CPU quota
with a 100 ms period, four clients, and 8 KiB synthetic JSON. Each batch
has 16 warmups and 256 timed exchanges. Each exchange uses fresh downstream
and upstream connections. The client verifies a full TLS 1.3 handshake with
mutual authentication for each downstream request. The fixture checks the
request bytes and the client checks the response bytes. The harness counts
the exact request and response decision events after taking its timing and
CPU samples.

To summarize the stored measurements, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/rule-reuse.json
```

For a fresh run, use Docker and the [host-test Python environment](phase1.md#reproduce-locally).
From the repository root, run

```sh
set -e
study="$PWD/tmp/rule-reuse-replay"
mkdir -p "$study/retained" "$study/current/tmp"
git archive 557ae48 | tar -x -C "$study/retained"
git archive c3a6ba0 | tar -x -C "$study/current"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/current" && cargo test --workspace --locked --all-features &&
  cargo build --locked -p veilguard-cli &&
  bash scripts/build-wasm.sh --wakeup && bash scripts/build-wasm.sh --rule-reuse &&
  bash scripts/build-wasm.sh --rule-reuse-faults)
runner="$study/current/scripts"
retained="$study/retained/dist/veilguard-wakeup.wasm"
image=$(python3 -c 'import json; print(json.load(open("tests/host/handshakes.json"))["envoy_image"])')
.tools/host-tests/bin/python "$runner/test-policy-host.py" --image "$image" \
  --variant rule-reuse --rollback-module "$retained"
.tools/host-tests/bin/python "$runner/benchmark-sustained-release.py" \
  --retained "$retained" --source-control "$study/current/dist/veilguard-wakeup.wasm" \
  --rule-trial "$study/current/dist/veilguard-rule-reuse.wasm" >"$study/results.json"
python3 "$runner/summarize-rate-sweep.py" "$study/results.json"
```
