# When does CPU throttling return?

On the [200 requests/s workload](phase2-throttle-phases.md#did-the-fresh-connection-penalty-persist),
the two-worker Envoy recorded zero throttled periods. On the earlier
sustained workload, fresh VeilGuard connections completed a median
607 requests/s and exceeded the 2 ms added-p95 target in six of eight rounds.
This experiment tests three rates between those observations.

| Scheduled rate | Time between request slots | Time between slots for each client |
| ---: | ---: | ---: |
| 300 requests/s | 3.33 ms | 13.33 ms |
| 450 requests/s | 2.22 ms | 8.89 ms |
| 600 requests/s | 1.67 ms | 6.67 ms |

## How to read the comparison

Each round runs the plain router and the retained VeilGuard Wasm on fresh
and reused mTLS connections at each rate. Within a round, the same four
clients send 16 warmups and 256 timed requests to each new proxy. Every
response must match the expected bytes. The two workers share one CPU
with a 100 ms quota period. The rates rotate through all six possible
orders in the first six rounds. At each rate, every proxy and connection
combination occupies each position twice over eight rounds.

A run qualifies if both its actual start rate and completed throughput
are within 5% of the scheduled rate, and its p95 start delay is less
than one request slot. At 600 requests/s the slot is exactly 1/600 s.
The analysis uses the count of requests that missed a slot before any
rounding to milliseconds. The runner's p95 is the 243rd sorted value
out of 256, so up to 13 late starts satisfy the delay check.

Within each round and connection mode, subtract the router's p95 from
VeilGuard's p95. A **comparable pair** requires both of those runs to
qualify. Comparing fresh with reused connections at a common load
requires **all four runs** to qualify. The report retains every run and
gives each subset's sample size. CPU-period counts include warmup.
