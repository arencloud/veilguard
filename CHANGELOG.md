# Changelog

Release history and development changes. Dates use ISO 8601.

## Unreleased · Phase 2

- Added `--upstream-connect` to measure when Envoy opens a fresh upstream
  connection relative to final request receipt and first forwarding. On
  the slowest exchanges, 75% of VeilGuard’s additional post-receipt time
  fell before TCP setup. The ordinary +2 ms release control passed 7/8 rounds.
  [Results, chart and reproduction](docs/src/phase2-linux-controls.md#how-much-of-the-post-receipt-wait-overlapped-tcp-setup)

- Added `--request-receipt` to measure the final downstream request byte
  relative to the first upstream write. All 2,048 instrumented filter
  exchanges began forwarding after receipt. The additional post-receipt
  time averaged 0.816 ms per tail exchange. Ordinary timing passed 7/8.
  [Results, chart and reproduction](docs/src/phase2-linux-controls.md#when-did-envoy-start-forwarding-the-request)

- Added `--header-spans` to match client header waits with Envoy forwarding
  and response timings. All 4,096 instrumented exchanges matched. Time
  before request forwarding increased by 1.068 ms per tail exchange on
  average. The ordinary release control met +2 ms in four of eight rounds.
  [Results, chart and reproduction](docs/src/phase2-linux-controls.md#where-did-envoy-spend-time-on-those-exchanges)

- Added `--http-tail-phases` to split post-handshake HTTP time into request
  write, wait for complete response headers, and body read and close. On
  the slowest exchanges, VeilGuard waited 1.692 ms longer for headers on
  average. The ordinary release control met +2 ms in seven of eight rounds.
  [Results, chart and reproduction](docs/src/phase2-linux-controls.md#which-part-of-http-took-longest)

- Added `--tail-phases` to compare TCP, TLS and HTTP time for the 13
  slowest scored exchanges on each instrumented proxy. HTTP and close
  accounted for 1.619 ms more per filter tail exchange than on the router.
  Ordinary and instrumented clients each met +2 ms in seven of eight rounds,
  with two verdict changes.
  [Results, chart and reproduction](docs/src/phase2-linux-controls.md#where-did-the-slowest-exchanges-spend-time)

- Added `--scored-workers` to measure worker CPU, runnable wait and
  accepted connections over the 256 exchanges used for client p95. All
  8,192 timed connections reconciled. Fourteen of 16 matched comparisons
  passed +2 ms. Both misses retained excess cost after excluding warmup.
  [Scored results and reproduction](docs/src/phase2-linux-controls.md#how-much-did-warmup-affect-the-worker-comparison)

- Added `--worker-connections` to measure Envoy worker CPU and runnable
  wait per accepted connection. All 8,704 connections reconciled across
  32 proxies. Eleven of 16 matched pairs passed the +2 ms target. Both
  workers retained excess cost per connection in all three misses against
  both routers.
  [Results, chart and reproduction](docs/src/phase2-linux-controls.md#what-did-each-connection-cost)

- Added `--per-worker` to retain individual CPU and runnable-wait deltas
  from the existing batch snapshots. Thirteen of 16 matched comparisons
  met +2 ms. Both workers contributed excess CPU and wait in the two
  misses that persisted against either router.
  [Worker results and reproduction](docs/src/phase2-linux-controls.md#did-one-worker-account-for-the-excess)

- Repeated the default-placement release benchmark with two matched pairs,
  bounded proxy logs and scored-window CPU sampling disabled. Ten of 16
  comparisons met +2 ms. Four of the six misses exceeded +2 ms against
  either same-round router.
  [Release confirmation and reproduction](docs/src/phase2-linux-controls.md#did-default-placement-repeat-with-two-release-controls)

- Compared matched filter/router pairs with default and pinned CPU placement
  under identical bounded logging. Default placement met +2 ms in all eight
  rounds, with a median added p95 of +0.10 ms. Pinning the client with the
  proxy met the target in six rounds.
  [Measurements and reproduction](docs/src/phase2-linux-controls.md#does-pinning-beat-default-placement)

- Added a matched filter/router comparison at both client CPU placements.
  The retained filter met +2 ms in 7/8 proxy-sharing rounds and 5/8
  fixture-sharing rounds. Each placement had lower added p95 in four rounds.
  [Measurements and reproduction](docs/src/phase2-linux-controls.md#how-much-p95-did-enforcement-add-at-each-placement)

- Compared two client CPU placements with duplicate plain routers over eight
  rounds. On the fixture’s vCPU the client measured a 3.38 ms lower paired
  median router p95 midpoint. Duplicate-router gaps reached 17.75 ms there.
  [Placement results and reproduction](docs/src/phase2-linux-controls.md#does-client-placement-change-router-repeatability)

- Added `--component-cpu` to measure the load generator and fixture over
  each scored Linux window. Eleven of 16 matched comparisons met +2 ms on
  the two-vCPU VMware guest. In the widest identical-filter gap, the client
  and fixture accounted for 64% of the extra CPU outside Envoy workers.
  [Measurements and reproduction](docs/src/phase2-linux-controls.md#where-did-the-client-and-fixture-spend-cpu)

- Measured CPU during eight rounds on the two-vCPU VMware guest. Twelve of
  16 matched filter/router comparisons met the +2 ms p95 target. The slower
  copy used more Envoy worker CPU in every identical router and filter pair.
  [Scored-window results and diagram](docs/src/phase2-linux-controls.md#how-did-cpu-vary-between-identical-proxies)

- Added optional guest and Envoy worker CPU accounting for the 256 timed
  exchanges in each Linux release-control window. The summary shows how
  CPU time outside the workers varies between identical proxies.
  [Measurement and reproduction](docs/src/phase2-linux-controls.md#which-cpu-time-belongs-to-the-scored-window)

- Repeated the release controls on a two-vCPU arm64 VMware guest. Identical
  filters differed by a median 10.14 ms at client p95. Nine of 16 matched
  filter/router comparisons met +2 ms.
  [VMware results and comparison](docs/src/phase2-linux-controls.md#what-happened-on-the-two-vcpu-vmware-guest)

- Repeated the release controls with the client and Docker Engine inside an
  arm64 Linux VM. Two identical retained filters differed by a median absolute
  18.61 ms at client p95. Nine of 16 matched filter/router pairs met +2 ms.
  [Results, control gaps and reproduction](docs/src/phase2-linux-controls.md)

- Extended guest profiling to six fresh proxies. `memcmp` led in four.
  Tested exact word-wise body readback against a router and two release
  controls. The trial met the +2 ms target in five of eight rounds. The
  retained filter remains the release reference.
  [Function counts, control spread and reproduction](docs/src/phase2-guest-symbols.md#do-the-same-functions-lead-in-longer-runs)

- Mapped sampled Envoy worker instructions to functions in the exact retained
  Wasm module. Two local sessions verified the effect of V8 inlining and
  resolved 61 of 68 retained-filter perf-map samples across 34 functions.
  [Calibration, results and reproduction](docs/src/phase2-guest-symbols.md)

- Separated libc calls from generated-code mappings in the worker CPU
  profile. Tested a 15.1% smaller Wasm filter against two release controls.
  Five of eight rounds met +2 ms. The retained build stays in place.
  [Call chains, compiler trial and reproduction](docs/src/phase2-worker-callers.md)

- Profiled the two Envoy workers during plain routing and enforcement.
  TLS led both profiles, and shared-library samples increased under
  enforcement in every round. Sampling raised VeilGuard p95 by a median
  1.79 ms. [CPU distribution and sampling-off controls](docs/src/phase2-worker-profile.md)

- Measured worker wait and CPU throttling at the boundaries of matched
  traffic windows. Worker CPU time agreed with client p95 in 38/48
  within-round comparisons, worker wait in 30/48 and throttled time in
  25/48. [Measurements and reproduction](docs/src/phase2-matched-window-scheduler.md)

- Compared VeilGuard and a plain-router control in the same eight rounds.
  VeilGuard added 8.44 ms at client p95. After matching traffic order and
  subtracting the control gap, the median was +8.70 ms. Six of 32 direct
  comparisons met +2 ms. [Results and reproduction](docs/src/phase2-switch-leader-matched.md)

- Repeated the end-to-end traffic-order comparison with two identical plain
  routers. Reversing the leader shifted their signed p95 gap by a median
  +3.67 ms, with a positive shift in all eight rounds.
  [Control measurements and reproduction](docs/src/phase2-switch-leader-routers.md)

- Measured end-to-end client p95 while switching traffic order between
  the retained filter and a plain router. VeilGuard added a median
  5.13 ms. Eight of 32 positions met the +2 ms target.
  [Order effects and reproduction](docs/src/phase2-switch-leader-client.md)

- Switched traffic order within each warmed proxy pair. The median gap
  between full evaluation and fixed lookup grew by 4.375 µs per request
  and 4.875 µs per response when fixed lookup led, across eight rounds.
  [Measurements and reproduction](docs/src/phase2-switch-leader-evaluation.md)

- Measured the same diagnostic Wasm on two warmed proxies. Full policy
  evaluation added a median 13.375 µs per request and 13.0 µs per response
  over fixed lookup. The gap varied with the first timed proxy.
  [Order effects, rejected attempt and reproduction](docs/src/phase2-warmed-evaluation.md)

- Timed full policy evaluation and precomputed fixture lookup inside
  the same diagnostic Wasm. Across eight rounds the median paired
  difference was +8 µs per request and +7 µs per response after
  clock correction. [Results by run order and reproduction](docs/src/phase2-fixed-evaluation.md)

- Compared full policy with a precomputed edit in the same Wasm artifact
  over eight alternating rounds. Full policy added a median 0.698 ms to
  client p95 and used more worker CPU in four rounds. Identical full-policy
  proxies differed by a median absolute 2.756 ms at p95.
  [Measurements and reproduction](docs/src/phase2-alternating-fixed-body.md)

- Measured two minimal Wasm filters against a plain router on alternating
  windows. They added a median 2.363 ms to client p95. Compared directly
  with the minimal pair, VeilGuard added 5.914 ms and used more worker
  CPU in all eight rounds. [Measurements and reproduction](docs/src/phase2-alternating-dispatch.md)

- Measured the alternating 256-exchange schedule with identical routers.
  Plain router B exceeded A by more than 2 ms in 5/32 paired windows.
  VeilGuard exceeded its matched router by that margin in 28/32.
  [Control measurements and reproduction](docs/src/phase2-alternating-router-control.md)

- Compared grouped and alternating 256-exchange windows on warmed router
  and VeilGuard proxies. Alternation reduced median midpoint separation
  from 4.150 s to 1.073 s and lowered added p95 in four of eight rounds.
  [Order effects, measurements and reproduction](docs/src/phase2-alternating-windows.md)

- Measured four consecutive 256-exchange windows per warmed proxy.
  Seven of 16 matched pairs met the +2 ms target in the release window,
  and one met it in window four. Adjacent windows differed by a median
  absolute 2.61 ms on routers and 2.19 ms on VeilGuard.
  [Measurements and reproduction](docs/src/phase2-release-windows.md)

- Repeated both plain-router and retained VeilGuard runs on the one-CPU
  release profile. Changing the router baseline flipped 4/16 filter
  verdicts. The matched pairs met the +2 ms target in 4/8 and 3/8 rounds.
  [Release scores and reproduction](docs/src/phase2-release-controls.md)

- Repeated the 128-byte header case twice per round with worker CPU and
  run-queue counters. Identical controls differed by a median absolute
  5.827 µs per map read. Both exceeded the 16- and 1,024-byte cases in
  one of eight rounds. [Measurements and reproduction](docs/src/phase2-request-value-controls.md)

- Measured SDK request-map reads with eight fixed fields and three value
  lengths. Moving from 16 to 1,024 bytes per value increased read time in
  four of six paired rounds, with a median increase of 2.65 µs.
  [Results and reproduction](docs/src/phase2-request-value-timing.md)

- Timed the SDK request-header map read alongside both admission scans in
  local Envoy. The read rose from 2.794 µs at 8–9 fields to 5.329 µs at
  40–41 fields and exceeded the combined scans in all 18 runs.
  [Results and reproduction](docs/src/phase2-request-map-timing.md)

- Measured the Rust request-header checks across three map widths in local
  Envoy. With 40–41 fields, two passes took 0.792 µs per snapshot and one
  pass took 0.799 µs after clock correction. Single pass stays experimental.
  [Measurements and reproduction](docs/src/phase2-header-timing.md)

- Added an opt-in single-pass request-header check. On local Envoy, overlapping
  failures preserved the scope, peer-policy and representation denial order.
  The trial saved 11.843 ms of worker CPU per batch against the paired control
  mean and met the +2 ms p95 target in one of eight rounds.
  [Results and reproduction](docs/src/phase2-single-pass.md)

- Added an opt-in trial that reads the request method and path from the
  existing header snapshot. Both builds passed all 21 route admission cases.
  Header and identity reads fell from 12 to 8 per protected exchange.
  The trial met the +2 ms p95 target in two of eight rounds.
  [Results and reproduction](docs/src/phase2-scope-snapshot.md)

- Compared thin and fat link-time optimization on the retained Rust/Wasm
  filter. Both builds passed the wire checks. Fat added 5.609 ms at p95 over
  the router and met the +2 ms target in one of eight rounds, as did each thin
  control. Thin LTO remains the release setting. [Results and reproduction](docs/src/phase2-lto.md)

- Measured the same retained Wasm binary twice per router on the one-CPU
  full-mTLS profile. Identical runs split the release verdict in 3 of 12
  rounds. The median absolute p95 difference was 2.282 ms.
  [Results and reproduction](docs/src/phase2-repeatability.md)

- Added an opt-in Rust trial that keeps each stream's selected rule and policy
  limits through a configuration reload. Native and Wasm parity checks passed.
  The trial added 4.61 ms at p95 over the router and met the +2 ms target in
  one of eight full-handshake rounds. [Results and reproduction](docs/src/phase2-rule-reuse.md)

- Compared full and resumed TLS 1.3 handshakes on fresh sockets at one
  CPU. All 8,192 intended timed resumptions were verified. The full
  release profile added +3.29 ms at client p95 and met the +2 ms target
  in three of eight rounds. Resumption scored +0.58 ms and met it in
  seven rounds. [Results and reproduction](docs/src/phase2-handshakes.md)

- Compared one and two CPUs of proxy quota at the 100 ms period. Median
  added client p95 fell from +7.55 ms to +0.75 ms. The one-CPU release
  setting missed the +2 ms target in all eight rounds. The two-CPU
  comparison met it in six. [Results and reproduction](docs/src/phase2-cpu-headroom.md)

- Compared one fixture thread per fresh upstream connection with four
  prestarted workers. The pool narrowed VeilGuard's slow-client post-send
  gap in three of eight rounds. Both modes met the +2 ms added-p95
  target twice. [Results and reproduction](docs/src/phase2-fixture-workers.md)

- Split upstream request transmission from the wait for the first
  response byte and matched both to the local fixture's handling time.
  At the 100 ms release setting, the median paired increase for slow
  clients was 1.41 ms after request transmission. The original client
  met the +2 ms added-p95 target in two of eight rounds.
  [Measurements and reproduction](docs/src/phase2-client-spans.md#what-happens-after-envoy-sends-the-request)

- Matched client header waits to Envoy forwarding times on 8,192
  synthetic exchanges. At the 100 ms release setting, the largest median
  increase for slow clients was +1.80 ms from upstream request start
  to first response byte. The ordinary client met the +2 ms added-p95
  target once in eight rounds. [Measurements and reproduction](docs/src/phase2-client-spans.md)

- Measured request write, header wait and body read with client clocks
  on the ordinary filter and router. At the 100 ms quota period, slow
  clients waited 11.825 ms on average for filter response headers and
  6.276 ms for router response headers. The original client met the
  2 ms added-p95 target in one of eight rounds. [Measurements and reproduction](docs/src/phase2-client-queue.md#where-does-client-time-go-after-tls)

- Paired client TLS and response queue timing on 4,096 local exchanges.
  At the 100 ms quota period, slow queue callbacks occurred in 5.7% of
  queue releases in both client groups. The uninstrumented filter met
  the 2 ms added-p95 target in one of eight rounds.
  [Same-exchange results and reproduction](docs/src/phase2-client-queue.md)

- Compared response queue delivery at two CPU quota periods under sustained
  local mTLS traffic. The 100 ms release profile added a median 5.321 ms at
  client p95 and met the 2 ms target in one of six rounds. At 10 ms, added
  p95 fell to 0.295 ms while mean queue delivery on slow responses rose from
  514.8 to 762.8 µs. [Results and reproduction](docs/src/phase2-sustained-release.md#does-a-shorter-cpu-quota-period-change-response-queue-delivery)

- Timed policy evaluation inside Wasm on three 8 KiB fixtures. Borrowing
  strings lowered the median paired evaluation p95 by 0.5 µs in each
  direction on the original body and by 1–2 µs on the escaped bodies.
  The ordinary decoder remains the default. [Paired timings and reproduction](docs/src/phase2-policy-allocations.md#how-long-does-evaluation-take-inside-wasm)

- Verified borrowed JSON decoding on local Envoy, including byte-exact
  escaped edits and rollback. The trial added a median 6.06 ms at p95
  over the router and was slower than ordinary decoding in seven of eight
  paired rounds. It remains opt-in. [Results and reproduction](docs/src/phase2-policy-allocations.md#does-borrowing-improve-proxy-latency)

- Added an opt-in policy decoder that borrows unescaped JSON strings.
  On the sustained 8 KiB fixture it reduced native allocation from 16,665
  to 8,488 bytes per body. An escape in the long value reduced the saving
  to 14 bytes. [Measurements and reproduction](docs/src/phase2-policy-allocations.md)

- Added an opt-in Wasm build that borrows the fixed success-event bytes.
  All 13,056 event records matched in the local sustained comparison.
  The trial met the 2 ms added-p95 target in three of eight rounds
  with a median of +5.02 ms. The retained build remains the release candidate.
  [Paired results and reproduction](docs/src/phase2-sustained-release.md#does-borrowing-the-success-event-improve-sustained-latency)

- Rechecked the sustained two-worker release profile. The retained build
  met the 2 ms added-p95 target in one of eight rounds, with a median of
  +5.49 ms. All 8,192 timed exchanges passed their byte checks.
  [Per-round scores and independent queue timings](docs/src/phase2-sustained-release.md)

- Measured queue delivery at 450 requests/s. Both worker counts sustained
  the schedule in six of eight diagnostic rounds. Mean delivery on slow
  queue-released responses was 495.7 µs with one worker and 338.7 µs with
  two. All 8,192 timed exchanges passed. The local TLS fixtures now tolerate
  five minutes of clock skew within their 24-hour validity window.
  [Matched worker comparison](docs/src/phase2-queue-workers.md#results-at-450-requestss)

- Compared queue delivery with one and two Envoy workers under the same
  one-CPU quota. Two workers had shorter mean delivery in the post-receipt
  tail in 15 of 16 rounds. No worker-count pair met the 550 requests/s
  schedule checks. All 16,384 timed exchanges passed.
  [Worker-count results and controls](docs/src/phase2-queue-workers.md)

- Split response approval wait at queue callback entry. The 112 queue
  releases in the post-receipt tail averaged 565.6 µs waiting for the
  callback and 6.2 µs inside it. All 8,192 timed exchanges passed.
  [Queue timing and controls](docs/src/phase2-response-release.md#where-does-the-queue-release-spend-its-time)

- Matched response policy and holder timings to Envoy's post-receipt wait
  on 2,176 synthetic streams at 550 requests/s. On the slowest 120,
  evaluation averaged 12.3 µs and approval wait averaged 594.3 µs.
  Both builds passed the held-final-byte check.
  [Response release study](docs/src/phase2-response-release.md)

- Verified the order of the last upstream and first downstream response
  bytes using a held-byte preflight and 4,352 observed streams. At 550
  requests/s, VeilGuard averaged 141.2 µs after upstream completion before
  sending downstream. All 8,192 timed exchanges passed.
  [Final-byte comparison](docs/src/phase2-upstream-timing.md#how-much-time-elapsed-after-the-last-upstream-byte)

- Measured the response path at stream completion with the ordinary HTTPS
  client. VeilGuard averaged 0.204 ms from the first upstream response byte
  to the first downstream byte, versus 0.014 ms on the router. All 8,192
  timed exchanges passed. [Completion measurements](docs/src/phase2-upstream-timing.md#what-did-envoy-measure-on-the-response-path)

- Measured Envoy forwarding and upstream response times at 550 requests/s.
  On the 114 VeilGuard exchanges whose header wait overlapped a late start,
  means were 0.700 ms before forwarding and 0.831 ms upstream. Only one
  observed pair met the load checks. All 8,192 timed exchanges passed.
  [Envoy measurements and controls](docs/src/phase2-upstream-timing.md)

- Measured the ordinary HTTPS path at 550 requests/s. Waiting for response
  headers accounted for 59.02% of VeilGuard's instrumented late-start
  overlap. All 8,192 timed exchanges passed. Six ordinary control pairs
  qualified, with median added p95 of −0.256 ms.
  [HTTPS timing and controls](docs/src/phase2-rate-sweep.md#what-happened-between-the-request-write-and-the-response-headers)

- Split late-start overlap at 550 requests/s into TCP setup, TLS handshake
  and HTTP. HTTP accounted for 91.18% of overlap on phase-timed VeilGuard
  runs. The ordinary client saw 254 late starts and the phase-timed client
  saw 47. All 8,192 timed exchanges passed.
  [Phase attribution and controls](docs/src/phase2-rate-sweep.md#where-did-the-late-start-overlap-fall)

- Measured start delay at 500 and 550 requests/s. All 16,384 timed
  exchanges passed. At 550, 87.88% of the total delay for fresh VeilGuard
  starts at least one slot late elapsed during the preceding exchange.
  The five qualifying fresh pairs added a median 0.901 ms at p95.
  [Start-delay results](docs/src/phase2-rate-sweep.md#what-held-up-the-fresh-clients)

- Tested scheduled loads of 300, 450 and 600 requests/s. All 24,576
  timed exchanges passed. Throttling first appeared at 600 requests/s,
  in all eight fresh VeilGuard runs. Each missed the start-delay check.
  Six reused pairs qualified at that rate and added a median 0.73 ms at
  p95. [Higher-rate study](docs/src/phase2-rate-sweep.md)

- Added a fixed-rate comparison with per-request scheduling-delay accounting.
  At 200 requests/s, all 8,192 timed exchanges passed. In the five rounds
  that met both scheduling checks across all four runs, median added p95
  was 0.61 ms fresh and 0.64 ms reused. The sustained release gate remains
  open. [Matched-rate results](docs/src/phase2-throttle-phases.md#did-the-fresh-connection-penalty-persist)

- Verified per-request redaction and blocking on an established mTLS socket.
  Across 8,192 timed exchanges, median added p95 was +8.27 ms on fresh
  connections and −0.33 ms on reused connections. Two of eight fresh rounds
  met the 2 ms release criterion.
  [Connection-reuse study](docs/src/phase2-throttle-phases.md#what-changed-when-clients-reused-their-sockets)

- Split throttle-counter overlap by TCP setup, TLS handshake and
  post-handshake HTTP. Among VeilGuard's 104 slowest sampled exchanges,
  41 overlapped during TLS, 48 after TLS and seven during both. All 8,192
  timed exchanges passed. Sampling-off median added p95 was 8.16 ms.
  [Phase timing results](docs/src/phase2-throttle-phases.md)

- Aligned proxy throttle-counter updates with synthetic client requests.
  Update windows overlapped 89.4% of VeilGuard's slowest sampled requests
  and 1.75% of the remainder. All 8,192 timed exchanges passed. With the
  observer off, the retained build met the 2 ms added-p95 target in two
  of eight rounds. [Throttle-window study](docs/src/phase2-worker-cpu.md#do-slow-requests-overlap-throttle-accounting-updates)

- Measured worker runnable wait, CPU and cgroup throttling across 16
  matched rounds. Extra throttling tracked added p95 more consistently
  than extra runnable wait. The retained build met the 2 ms target in
  four rounds and all 8,192 timed exchanges passed.
  [Scheduler-wait comparison](docs/src/phase2-worker-cpu.md#does-worker-runnable-wait-track-added-p95)

- Measured the original 8 KiB body read, edited write and verification
  read-back separately. The original read took the longest in both
  directions in all six rounds. The six calls together took a median
  9.41 µs per exchange across batch averages. All 4,608 timed exchanges
  passed. The ordinary build met the 2 ms added-p95 target in three of six
  rounds. [Body-buffer timings](docs/src/phase2-hostcalls.md#which-body-buffer-operation-takes-the-most-time)

- Verified when headers reach recipients on split HTTP/2 requests and
  responses. Across 16,384 timed exchanges, holding headers cost a median
  28 µs of worker CPU per exchange. The early-header control met the
  2 ms added-p95 target in two of 16 rounds and the retained build met it
  in three. The header hold stays in place.
  [Header-hold comparison](docs/src/phase2-dispatch.md#what-does-holding-headers-until-body-approval-cost)

- Added a local 8 KiB fixed-edit control to measure paired enforcement with
  the replacement prepared in advance. All 16,384 timed exchanges passed.
  The control met the 2 ms added-p95 target in five of 16 rounds and the
  retained build met it once. Both modes withheld the original body when a
  replacement write failed. [Fixed-body comparison](docs/src/phase2-dispatch.md#what-remains-when-the-edit-is-known-in-advance)

- Added request and response wire coverage for repeated validators, edited
  message framing and replacement of a public cache directive. A local
  selective-removal trial reduced header writes from 13 to 3 per exchange
  and missed the 2 ms target in all eight rounds. Kept the original removal
  path. [Header-write trial](docs/src/phase2-hostcalls.md#can-the-inspector-skip-writes-for-absent-headers)

- Compared two minimal Wasm filters and the enforcing pair against a plain
  router. The minimal pair added a median 1.11 ms at p95 and met the 2 ms
  target in six of six rounds. The enforcing pair added 8.84 ms and the
  release gate remains open. [Minimal-filter comparison](docs/src/phase2-dispatch.md)

- Measured two Envoy workers sharing one logical CPU under the original
  quota. Median added p95 fell from 5.52 ms to 1.30 ms, and VeilGuard
  throughput fell from 600 to 483 requests/s. All 8,192 timed exchanges
  passed. [CPU affinity results](docs/src/phase2-worker-cpu.md#can-two-workers-share-one-logical-cpu)

- Measured the retained Wasm with matched one-worker and two-worker routers
  under the same one-CPU quota. One worker met the 2 ms added-p95 target
  in eight of eight rounds. Two workers met it once. All 8,192 timed
  exchanges passed. [Worker-count comparison](docs/src/phase2-worker-cpu.md#does-one-worker-change-latency-under-the-same-cpu-quota)

- Added separate local measurements for approval reads, writes, abort checks,
  queue notifications and record preparation. Retained per-stream preparation
  after a configuration-time trial missed the 2 ms target in eight matched
  rounds. Added a mixed-binary rollback test for both filter roles.
  [Approval study](docs/src/phase2-approval.md)

- Validate JSON representation headers from one snapshot per filter and
  direction. Local header and identity reads fell from 24 to 12 per exchange.
  The ordinary build met the sustained 2 ms target in one of four rounds.
  [Hostcall measurements](docs/src/phase2-hostcalls.md)

- Skip email tokenization for decoded strings without an at sign. Median guest
  policy evaluation fell from 22–24 µs to 10–11 µs on the synthetic 8 KiB
  workload. End-to-end p95 still exceeded the 2 ms budget in all four trial
  rounds. [Worker CPU study](docs/src/phase2-worker-cpu.md)

- Measured the mesh-qualified queue build under two CPU quota periods with a
  fixed one-CPU allowance. Median added p95 under sustained traffic fell from
  8.34 ms at 100 ms to 1.59 ms at 10 ms. The original release gate is open.
  [Quota-period results](docs/src/phase2-latency.md#does-the-cpu-quota-period-affect-sustained-latency)

- Added a plain-router control for the 8 KiB latency benchmark. The queue
  build met the 2 ms budget in one of four sustained rounds and all four
  alternating rounds. A separate diagnostic run observed CPU throttling in
  every sustained queue round. [Results and reproduction](docs/src/phase2-latency.md#how-much-do-two-identical-routers-differ)

- Verified the queue build on inbound sidecar, ingress gateway, egress gateway
  hop and ambient waypoint. All 128 candidate exchanges returned the expected
  edits. All four attachments passed rollback to v0.1.0, request and response
  denial, and HTTP/2 recovery after cancellation.
  [Queue build mesh qualification](docs/src/phase2-latency.md#mesh-qualification-of-the-queue-build)

- Added same-request timing for fresh TLS, upstream responses, and both holder
  waits. All 12,288 timed exchanges passed. Selected the queue prototype for
  mesh qualification after alternating it with the router control.

- Measured the 8 KiB request and response paths separately. The holder's 10 ms
  timer dominated JSON evaluation. Local 1 ms timer and queue experiments each
  met the end-to-end target in two of four rounds. The queue recovered from
  premature and missing notifications in a synthetic wire test.
- The holder now checks each stream's deadline immediately before the release
  decision, including when several streams are pending in the same timer tick.

- Qualified the digest-pinned candidate on an inbound sidecar, ingress gateway,
  egress gateway hop and Service-targeted ambient waypoint. Each passed a guarded
  upgrade, request and response enforcement, and rollback to the v0.1.0 pair.
  HTTP/2 checks covered concurrent redaction, split detector input and recovery
  after stream cancellation on every attachment.
- Measured the candidate on 30 B, 8 KiB and 64 KiB JSON. All 1,792 timed
  requests succeeded. Added p95 latency at 8 KiB was 16.17 ms against the
  2 ms lab target. The book records peak memory and listener buffer settings.

- Added closed `v1alpha1` decision events to the paired JSON filters and `veilguard simulate --event`. The host reports redaction after successful resume. Denials report a fixed reason category.

- Added `v1alpha2` per-route block rules for PKCS #8 opening markers and a bounded ASCII email subset. A match in a field scheduled for removal now denies the entire message when its detector is enabled. Existing `v1alpha1` policies keep their removal behavior and pair fingerprints.

- Added offline compilation of bounded JSON removal policies with `veilguard policy-check`.
- Bound compiled policy contents to both Wasm filters. Authenticated stock Envoy checks cover matching policies, same-revision disagreements and invalid rules.
- Added policy-driven JSON field removal in both HTTP directions, with required selectors, original array indices, exact numeric spellings and bounded parsing.
- Added local decision-only simulation and authenticated stock Envoy tests for successful edits and recipient-visible denial.

## 0.1.0 — Phase 1 milestone (2026-11-27)

Experimental GitHub prerelease with verified Wasm downloads, a lab kit, offline
book, original cover, release manifest, and checksums. No signed or
production-supported release is promoted.

- Completed authenticated acceptance for sidecar, ingress, egress-hop, and ambient
  waypoint profiles with two standard WasmPlugins. No platform CRD or shared
  control-plane changes, proxy patches, or EnvoyFilter dependency.
- Added an explicit mandatory-listener identity contract that survives TLS
  resumption, bounded private `tls-check`, and full/resumed TLS regression tests.
- Added reproducible private mesh tests, stage receipts, at-most-once probe jobs,
  stable counters, native admission seals, verified network barriers, guarded
  filter-free startup, upgrade/rollback, OCI mismatch/recovery, and bypass checks.
- Verified actual capped local proxy OOM and recovery; published the measured
  baseline, exact normal/fault artifact pins, and sanitized final acceptance.
- Updated the book, deployment examples, roadmap, diagrams, CI, and repository
  privacy safeguards. Removed owned cluster test resources after verification.
- The adapter still accepts only one acknowledged synthetic fixture. Real JSON
  policy, detectors, redaction, and metadata-only decision events begin in Phase 2.
  The 10 ms holder polling cost is measured; no production latency claim is made.

## Historical development — 0.1.0-dev.0

The entries below preserve what was established at each earlier snapshot. Their
open gates and failures are historical; the final contract is in the Phase 1 book.

### Mesh fault attribution and HTTP/2

- Added fixed, feature-gated guest fault counters and before/after host-error
  attribution. All 16 request trap/allocation-failure cases passed on isolated
  sidecar, ingress, egress-hop, and waypoint profiles, with zero recipient headers
  and successful normal-module restoration.
- Reused bounded HTTP/2 observers in local CI and mesh tests. Passed concurrent
  streams, cancellation, capacity, trailers, response mismatch, and timeout checks
  at all four application listeners; verified protocol counters and recipient
  header deltas. Added a regression proving resets cannot erase leak evidence.
- Published new experimental artifact pins and a separate sanitized follow-up
  record. Earlier artifact measurements remain unchanged. Documented protocol
  translation and stock DestinationRule/statistics configuration for the lab.
- Marked the TLS-resumption EnvoyFilter as archived diagnostics, excluded from
  the delivery path. Phase 1 remains open; identity and lifecycle gates still apply.
- Observed mixed acceptance/denial immediately after a final barrier update,
  followed by converged denial. Kept the pair installed during verification and
  retained barrier activation and continuous rollout as explicit open gates.

### Paired mesh preflight and first acceptance matrix

- Added a bounded Rust `pair-check` and private admin-dump helper: active order,
  resolved resources, matching policies, fail-closed V8, and local-file loading.
  Reports never echo input and do not certify artifact, identity, or activation.
- Published the paired experimental artifact and passed a first body-protection
  matrix through sidecar, ingress, egress-hop, and Service-targeted waypoint
  attachments using existing APIs. Kept all cluster diagnostics private.
- Exercised independent authorization barriers, waypoint identity and a direct
  workload bypass denial. Repeated sidecar identity checks remain intermittent.
- Passed scoped waypoint revision-skew, upgrade, rollback, and guarded holder
  removal checks. Recorded 16 fault-configuration denial/recovery cases while
  keeping runtime-cause attribution open; verified restored module cache hashes.
- Preserved headers and partial bodies in the bounded synthetic response observer
  and repeated response negatives at all four attachments. Removed all temporary
  test namespaces after validation.
- Added dual-stack synthetic fixture support, security regression tests, an
  illustrated enrollment procedure, and a separate paired artifact pin.
- Phase 1 remains open; no CRD or shared control-plane changes were made.

### Paired-filter implementation

- Added a separate `paired-filter` Rust build and strict `phase1.v1alpha2` guest
  configuration for two standard WasmPlugin instances; no platform patches.
- Bound per-stream approvals to matching revisions, limits, direction, mode and
  identity settings. Added immutable snapshots, bounded polling, companion checks,
  duplicate-role detection and coordinated denial.
- Avoided VM-wide SDK panics by respecting response-header ownership and reading
  HTTP header values as bytes; added post-rejection availability checks.
- Added local body, mutual-TLS, HTTP/2, reload, missing-resource and two-role fault
  tests, CI coverage, a deny-only manifest and illustrated architecture chapter.
- Reproduced premature headers when the holder is absent from the listener.
  The subsequent mesh work above adds scoped deployment evidence; safe enrollment
  automation and full authenticated acceptance remain open.
- Made synthetic certificates compatible with strict X.509 verification without
  weakening client certificate checks.

### Stock-platform feasibility

- Made unmodified Istio / Service Mesh an explicit delivery constraint (ADR-010).
  Archived the custom Istio patch experiment; adoption is not a Phase 1 gate.
- Added an independent Rust callback probe, 16 HTTP/1 fixed/chunked host cases,
  and four normal-adapter denial cases with CI coverage and an illustrated chapter.
  Default header pause suppresses body callbacks on the pinned host; early
  continuation exposes headers. The existing protection gate remains unresolved.
- Kept application code, policy schema, version, and published OCI reference
  unchanged. No cluster changes or artifact publication were performed.

### Added

- Rust 1.100.0 / edition 2024 workspace with a payload-free decision contract and
  a development CLI; incomplete enforcement evaluates to block.
- Istio `extensions.istio.io/v1alpha1` / `WasmPlugin` architecture and design template.
- The VeilGuard Book: scope, threat model, runtime design, policy proposal,
  compatibility gates, operations, release strategy, and phased delivery.
- Original cover illustration, local SVG diagrams, and a custom mdBook theme.
- Apache-2.0 license, contribution guidance, and private reporting guidance.
- Git ignore rules, checksum-pinned Gitleaks, local commit hook, and GitHub CI.

- Experimental Proxy-Wasm adapter with strict Phase 1 configuration, immutable
  stream snapshots, bounded buffering, timeout/capacity denial, and silent panic handling.
- Single-layer OCI packaging for the public Quay repository, ABI/memory inspection,
  synthetic Envoy host tests, fault injection, and a pinned host CI job.
- Four scoped WasmPlugin attachment experiments and a documented buffering
  compatibility blocker; deny-only templates and a host evidence chapter.

- Rust `host-check` CLI with bounded private input and fixed capability reports.
- Explicit waypoint identity source, bounded SPIFFE syntax validation, local mutual-TLS
  tests, resumption reproduction/mitigation tests, and follow-up identity evidence.
- HTTP/2 stream isolation/cancellation/capacity tests, live ECDS reload and rollback
  tests, and lab-only guest memory exhaustion injection with CI coverage.
- Lifecycle evidence chapter and policy reload diagram, including the distinction
  between invalid guest policy denial and host-rejected updates retaining prior policy.

### Limitations

- No DLP detector, redactor, or general DLP policy loader is implemented.
- Experimental images exist, but the Phase 1 exit gate remains open: the tested
  single-filter integration cannot enable its header/body buffering option.
  Pairing advances body protection, but TLS resumption needs a stable host profile. Positive identity checks
  passed under documented lab conditions. No production compatibility is claimed.
- Local ECDS admin metadata can show a rejected update while workers still apply
  the previous policy; metadata alone does not certify rollout enforcement.

### Host activation follow-up

- Added checksum mismatch, remote cache recovery, missing-artifact and sampled
  two-worker update/restart tests with a separate recipient probe counter.
- Tightened the development `host-check` contract: added
  `local_file_code_configured`; only an unambiguous absolute local file path can
  pass. Paths and remote URLs are never echoed, and files are not opened.
- Excluded direct asynchronous remote ECDS loading after a local synthetic
  negative request bypassed the unloaded module. This is separate from Istio's
  agent-managed OCI path, which still needs checksum-mismatch validation.

### Istio buffering integration proposal

- Added pinned API/control-plane patches for an optional HTTP-only host buffering
  setting on WasmPlugin and its shared WasmConfig representation.
- Added generated schemas, presence round-trip tests, translation/builder/agent
  tests, and generated-configuration wire checks against real Envoy.
- Added fresh-checkout reproduction tooling, a manual verification workflow, and
  a book chapter/diagram. No upstream submission, release, or cluster deployment
  occurred; the normal Rust module and development version remain unchanged.
