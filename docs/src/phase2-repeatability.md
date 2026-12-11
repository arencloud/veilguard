# How repeatable is the one-CPU release score?

**Identical VeilGuard runs landed on opposite sides of the +2 ms added-p95
target in three of twelve rounds.** In nine rounds both runs missed, and in
zero rounds both passed. The Phase 2 latency gate remains open.

| Difference between the two runs in the same round | Median absolute difference | Largest absolute difference | Median signed difference (B minus A) |
| --- | ---: | ---: | ---: |
| Client p95 | 2.282 ms | 7.457 ms | +1.319 ms |
| Combined worker CPU per batch | 7.464 ms | 40.389 ms | +2.921 ms |

Across twelve rounds, A added a median 3.965 ms over its router and passed
twice. B added a median 6.558 ms and passed once. In round six, A added
0.016 ms and B added 7.473 ms against the same router. Their worker CPU
totals that round were less than 1 ms apart. A similar amount of worker CPU
can accompany quite different client tail latencies.

![Client p95 and worker CPU for each pair of retained runs. Rounds 2, 6 and 9 crossed the dashed +2 ms threshold, with round 7 narrowly above it for both runs.](assets/repeatability.svg)

## What does this tell us about rule reuse?

The previous Rust trial differed from its same-source control by a median
**+0.505 ms at p95** and **−0.210 ms of worker CPU per batch**. With identical bytes, the
median signed differences were +1.319 ms and +2.921 ms respectively. The
direction and size of the rule-reuse effect remain uncertain on this fixture.
Rule reuse stays experimental. [Rule-reuse trial](phase2-rule-reuse.md)

The follow-up compared thin and fat link-time optimization with two runs
of the retained thin build and one shared router in each round.
[Thin and fat Rust link-time optimization](phase2-lto.md)

## How the control works

A and B use the same digest-pinned Wasm file, policy, fixture and Envoy image.
Each run starts a fresh proxy and fixture. Three runs form one round. The plain
router supplies the baseline for both retained runs. We used twelve rounds so
each of the six possible orders occurred twice. Each configuration occupied
each position four times, and A preceded B in six rounds.

The proxy ran two workers sharing one CPU with a 100 ms quota period and a
128 MiB memory limit. Four clients sent 8 KiB synthetic JSON over fresh HTTP/1.1
connections. Each proxy saw 16 warmups followed by 256 timed exchanges. Client
p95 covers the timed exchanges. CPU sums scheduler runtime on both workers
over all 272 exchanges.

For each retained run, subtract its own round's router p95. A result at or
below +2 ms passes. For repeatability, subtract A from B within each round.
The router cancels in that difference. Taking the absolute value before the
median measures typical separation even when A and B exchange places. Round
counts describe this local sample. A shared router can move both scores
together, so the split count captures only part of the variability in
independently repeated release tests. The follow-up repeated both the router
and VeilGuard in every round. [Duplicate baseline measurements](phase2-release-controls.md)

Before scoring, the retained build passed synthetic redaction, denial and
final-byte hold checks. The upstream fixture checked the expected request
bytes, and the client checked the response bytes and full TLS 1.3 handshake.
The runner also checked fresh upstream and downstream connections and the
exact counts of sanitized decision events in both directions.

All **9,216 timed exchanges** passed the byte and full-handshake checks.
Including warmups, each retained label emitted 3,264 success events per direction.

## Reproduce locally

To inspect the stored aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/repeatability.json
```

For a fresh run, start Docker and use the repository's [host-test Python environment](phase1.md#reproduce-locally).
From the repository root, run

```sh
set -e
study="$PWD/tmp/repeatability-replay"
mkdir -p "$study/retained" "$study/runner"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 7e9166f | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-sustained-release.py" \
  --repeat-retained --retained "$study/retained/dist/veilguard-wakeup.wasm" \
  >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
