# How much does a full mTLS handshake contribute to quota pressure?

With fresh sockets and one CPU, VeilGuard's median cumulative throttled
time fell from **99.03 ms per batch** with full TLS 1.3 handshakes to
**0.28 ms** with resumed sessions. Its ordinary client p95 fell in every
paired round, even as the clients completed more requests per second.

**The full-handshake release gate remains open.** VeilGuard added a
median **3.29 ms** over the router at p95 and met the +2 ms target in
three of eight rounds. Resumed sessions added **0.58 ms** and met the
target in seven rounds.

| VeilGuard minus router | Full, median | Resumed, median | Median paired change from resuming | Rounds narrowed |
| --- | ---: | ---: | ---: | ---: |
| Ordinary client added p95 | +3.29 ms | +0.58 ms | −3.09 ms | 5/8 |
| Slow clients' mean handshake duration | +2.40 ms | −1.74 ms | −2.15 ms | 8/8 |
| Cumulative throttled time per ordinary batch | +65.10 ms | +0.28 ms | −64.83 ms | 8/8 |

![Eight paired rounds on full and resumed sessions. The handshake-duration and throttling differences narrowed in every round. The added client p95 narrowed in five rounds.](assets/handshakes.svg)

Each table entry in the paired-change column compares both modes in the
same round with each mode's own router control. The slow-client groups
are selected by the duration of the entire exchange. The negative
handshake difference in the resumed group describes those selected
exchanges and does not establish a TLS speedup caused by the filter.

## What changed on the proxy?

| Ordinary runs, median per batch unless indicated | Router, full | VeilGuard, full | Router, resumed | VeilGuard, resumed |
| --- | ---: | ---: | ---: | ---: |
| Batches with throttling | 8/8 | 8/8 | 0/8 | 5/8 |
| Cumulative throttled time | 32.79 ms | 99.03 ms | 0 ms | 0.28 ms |
| Combined Envoy worker CPU time | 389.00 ms | 451.77 ms | 204.67 ms | 270.06 ms |
| Completed requests per second | 685 | 613 | 1,123 | 1,009 |

The median paired excess worker CPU for VeilGuard over the router was
**66.29 ms** per batch with full handshakes and **66.38 ms** with
resumption. Resumption reduced total CPU demand on both proxies. The
additional worker cost of enforcing the policy persisted in both modes.
These are whole-worker counters and cannot attribute that cost to a
particular Rust function.

The next trial will reuse the policy rule selected at request admission
during body inspection. Verify identical decisions and edited bytes
before measuring worker CPU and p95 on the full-handshake reference.

All **16,384 timed exchanges** passed byte checks at both ends. The
runner verified **8,192 full and 8,192 resumed timed handshakes**. The
first preflight attempt stopped before timing when HTTP closed an
identity-denied connection before the test client collected its ticket.
The corrected negative probe kept the TLS object live through ticket
collection. The full and resumed identity checks then passed.

## How the handshakes were counted

Both clients pin TLS 1.3, verify the server against the synthetic CA and
open a new TCP socket for every HTTP request. The proxy uses its mandatory
client-certificate listener and the retained VeilGuard module. Both clients
inspect the negotiated version and resumption flag, then obtain the session
ticket after reading the response body. The full-handshake client discards
the ticket. The resumed client keeps it in memory for its next connection
to the same proxy. A silent fallback to a full handshake fails the run.

| Per proxy batch | Full warmups | Resumed warmups | Full timed | Resumed timed |
| --- | ---: | ---: | ---: | ---: |
| Full-handshake mode | 16 | 0 | 256 | 0 |
| Resumption mode | 4 | 12 | 0 | 256 |

Each of the four clients seeds its own session on its first warmup.
The runner checks each SSL context's successful connection and session-hit
counters against the mode, and checks that Envoy counted 272 connections
and requests on each side. The report stores counts and aggregate
durations. Ticket values, credentials and identities stay out of it.

Each of eight rounds crosses handshake mode, proxy profile and client
observation mode. The run order balances positions and immediate
predecessors. Each condition starts a fresh proxy and a fresh upstream
fixture that starts one thread per connection. Two Envoy workers share
one CPU on a 100 ms quota period. The clients send 8 KiB JSON, checking
the bytes at both ends.

The ordinary client measures end-to-end p95. The phase-timed client
measures TCP, the TLS wrap, request write, wait for headers, and body read
and close. Its slow group contains the longest 13 whole exchanges per
proxy batch. This gives 104 exchanges per mode and profile across eight
rounds. Cumulative throttled time covers both warmups and timed requests.
The clients issue their next request on completion, so a change in
handshake cost can also change the request rate.

## Identity and enforcement on the wire

The Rust CLI checked the generated listener's mandatory mTLS configuration.
On both full and resumed sessions, an authenticated client received the
edited response, a prohibited request was blocked before reaching the
fixture, and an approved request succeeded afterward. VeilGuard held
response headers while the fixture withheld its last body byte.

A client with a trusted certificate lacking a SPIFFE identity was denied
on full and resumed connections even when it supplied a forged identity
header. Clients presenting no certificate or a certificate from a separate
synthetic CA failed before reaching the recipient. The preflight used the
same retained module as the timing run.

## Reproduce locally

To inspect the stored aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/handshakes.json
```

For a fresh run, use Docker and the [host-test Python environment](phase1.md#reproduce-locally).
From the repository root, run

```sh
set -e
study="$PWD/tmp/handshakes-replay"
mkdir -p "$study/retained/tmp" "$study/runner/tmp"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 93cb48b | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/runner" && cargo build --locked -p veilguard-cli)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-handshakes.py" \
  --cli "$study/runner/target/debug/veilguard" \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
