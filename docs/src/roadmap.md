# 8. Development phases

## Ship evidence with every capability

Phases 0 and 1 are complete; subsequent versions are milestone targets, not
release dates. The latest release is experimental **0.1.0**. Each phase includes
code, synthetic tests, documentation, and an explicit exit gate. A failed security gate delays the
release; the version number does not relax the requirement.

![Roadmap: foundation, host proof, bounded JSON DLP, AI egress, tenant-aware MCP, hardening, and production release.](assets/roadmap.svg)

## Phase 0 — Foundation · implemented

**Deliver:** product boundaries, book, decision contracts, Rust pins, license,
repository checks, architecture decisions, and the WasmPlugin design template.

**Evidence:** native checks and docs build pass; secrets workflow is ready;
documentation distinguishes proposals from implementation. Configure repository
administration controls before accepting external contributions.

**Current implementation:** decision core, help/version/demo CLI, docs, scripts,
and CI definitions. The following phase adds the experimental host adapter.

## Phase 1 — Prove the host · complete · 0.1.0

**Delivered:** paired Rust Proxy-Wasm adapter, strict configuration, bounded
stream lifecycle, native preflight tools, immutable OCI artifacts, and a
reproducible private compatibility lab. Two standard WasmPlugins provide body
inspection before request or response headers leave the protected boundary.
No Istio or Service Mesh CRD, shared control-plane, or proxy changes are required.

**Exit evidence:** all seven authenticated stages passed at sidecar, ingress,
egress-hop, and ambient waypoint attachments: identity/worker coverage, bodies,
HTTP/2, attributed guest faults, guarded lifecycle, artifact failures, and bounded
recipient bypass controls. Local tests add full/resumed TLS 1.2/1.3, actual capped
proxy OOM and recovery, and a published performance baseline. Owned lab resources
were removed; recorded platform specifications were unchanged.

The [Phase 1 ledger](phase1.md) defines the exact experimental contract and
limitations. A complete pair, mandatory listener authentication or trusted HBONE,
and verified maintenance controls are required. An absent holder is still unsafe;
installation protection lives outside the guest. The original single-filter
limitation and patch experiment remain archived evidence.

**Boundary:** this milestone recognizes one exact synthetic body. It is not a
DLP service or production release. The egress proof covers the inspected hop;
mandatory external routing and real provider integration remain Phase 3.

## Phase 2 — Bounded JSON vertical slice · in progress · 0.2.0

Stock Envoy has passed body replacement, policy agreement, JSON removal and
block-before-removal tests with synthetic private-key markers and ASCII email
addresses. Versioned decision events passed local native/Wasm parity checks.
The original polling build and the queue build each passed request and response
enforcement and rollback to v0.1.0 on all four mesh attachments. The polling
build added 16.17 ms at p95 on the local 8 KiB benchmark. Under sustained
traffic the queue build met the 2 ms target in one of eight rounds at the
original 100 ms CPU quota period. At a 10 ms period with the same one-CPU
allowance it met the target in six of eight rounds. The fresh-connection
performance gate remains open. A local email-detector optimization roughly
halved policy evaluation time on the synthetic fixture. The trial missed
the end-to-end target in four sustained rounds. [Worker CPU study](phase2-worker-cpu.md)
[CPU quota experiment](phase2-latency.md#does-the-cpu-quota-period-affect-sustained-latency)

A subsequent local build halved header and identity reads from 24 to 12
per exchange. It met the sustained p95 gate in one of four rounds. Approval
state and queues accounted for the largest remaining group of timed SDK calls.
[Hostcall measurements](phase2-hostcalls.md)

Preparing expected approval records once per configuration saved about 6 µs
of measured guest work per exchange. The trial missed the 2 ms target in
all eight matched rounds and used more worker CPU in six. Phase 2 keeps
the current per-stream approval path. [Approval study](phase2-approval.md)

Under the original one-CPU quota the retained build met the 2 ms target in
eight of eight rounds with one worker and one of eight with two. Median
added p95 was 0.83 ms and 6.78 ms respectively. The two-worker release gate
remains open.
[Worker-count comparison](phase2-worker-cpu.md#does-one-worker-change-latency-under-the-same-cpu-quota)

With two workers sharing one logical CPU, the retained build met the target
in seven of eight rounds and served a median 483 requests/s. With default
placement it met the target in zero rounds and served 600 requests/s.
[CPU affinity results](phase2-worker-cpu.md#can-two-workers-share-one-logical-cpu)

On the original two-worker profile, two minimal Wasm filters added a median
10.3 ms of worker CPU per batch over the plain router. The enforcing pair
added 71.2 ms and missed the 2 ms latency target in all six rounds.
[Minimal-filter comparison](phase2-dispatch.md)

Skipping removal calls for absent length and validator fields reduced header
writes from 13 to 3 per exchange. The trial missed the latency target in all
eight rounds and used more worker CPU in six. Phase 2 keeps the original
removal path and the new wire checks for repeated fields.
[Header-write trial](phase2-hostcalls.md#can-the-inspector-skip-writes-for-absent-headers)

Precomputing the 8 KiB edit while preserving header holds, verified writes
and release met the 2 ms target in five of 16 rounds. The retained build
met it once. All 16,384 timed exchanges passed.
[Fixed-body comparison](phase2-dispatch.md#what-remains-when-the-edit-is-known-in-advance)

With identical verified edits, holding headers cost a median 7.60 ms of
worker CPU per 272 exchanges. Forwarding headers early still missed the
2 ms latency target in 14 of 16 rounds. The retained build met it in
three. Phase 2 keeps the header hold.
[Header-hold comparison](phase2-dispatch.md#what-does-holding-headers-until-body-approval-cost)

On the 8 KiB fixture the original body read was the most expensive buffer
call in both directions in all six rounds. Across batches, the median
time for the six calls together was 9.41 µs per exchange. The retained build
met the 2 ms added-p95 target in three of six rounds. Phase 2 keeps the
verified write.
[Body-buffer timings](phase2-hostcalls.md#which-body-buffer-operation-takes-the-most-time)

Under the original two-worker quota, VeilGuard accumulated more worker
runnable wait and more throttled time than the router in all 16 matched
rounds. Added p95 had a stronger rank correlation with extra throttling
(0.568) than with extra worker wait (0.247). Four rounds met the 2 ms
target.
[Scheduler-wait comparison](phase2-worker-cpu.md#does-worker-runnable-wait-track-added-p95)

Throttle-accounting updates overlapped 93 of the 104 slowest sampled
VeilGuard requests and 34 of the other 1,944. A duration-matched timing
reference predicted 20.8% overlap for the slow group. With sampling off,
the retained build met the 2 ms target in two of eight rounds.
[Individual request timing](phase2-worker-cpu.md#do-slow-requests-overlap-throttle-accounting-updates)

In the phase comparison, 41 of the 104 slowest VeilGuard exchanges
overlapped an update during TLS and 48 after TLS. Seven touched both.
The sampling-off gate passed in two of eight rounds.
[TCP, TLS and HTTP results](phase2-throttle-phases.md)

With fresh authenticated connections, the median added p95 was 8.27 ms
and two of eight rounds met the release criterion. On established sockets,
all eight diagnostic rounds were below 2 ms, with a median of −0.33 ms.
[Connection-reuse results](phase2-throttle-phases.md#what-changed-when-clients-reused-their-sockets)

At a scheduled 200 requests/s, median added p95 was 0.61 ms fresh and
0.64 ms reused across the five rounds that met all scheduling checks.
The proxy recorded zero throttled periods across all eight rounds.
The sustained release gate remains open.
[Matched-rate results](phase2-throttle-phases.md#did-the-fresh-connection-penalty-persist)

At 300 and 450 requests/s, the proxy recorded zero throttled periods.
At 600 requests/s, all eight fresh VeilGuard runs were throttled and
missed the start-delay check. Six reused pairs qualified, with median
added p95 of 0.73 ms.
[Higher-rate results](phase2-rate-sweep.md#what-changed-as-the-rate-rose)

At 500 and 550 requests/s, five fresh pairs qualified at each rate.
Median added p95 was 0.525 ms and 0.901 ms respectively. At 550, all
183 fresh VeilGuard starts at least one slot late overlapped the previous
exchange during their delay, accounting for 87.88% of their total delay.
[Start-delay results](phase2-rate-sweep.md#what-held-up-the-fresh-clients)

At 550 requests/s, post-handshake HTTP accounted for 91.18% of VeilGuard's
measured late-start overlap. The phase-timed client had 47 late starts
and zero throttled VeilGuard runs, versus 254 and three with the ordinary
client.
[Phase attribution and control results](phase2-rate-sweep.md#where-did-the-late-start-overlap-fall)

On the ordinary HTTPS path with two internal timestamps, 59.02% of
VeilGuard's late-start overlap fell between the request write and response
headers. Reading the body and closing accounted for 1.41%. The instrumented
client saw 156 late starts versus 77 on the control.
[Ordinary HTTPS measurements](phase2-rate-sweep.md#what-happened-between-the-request-write-and-the-response-headers)

At 550 requests/s, Envoy averaged 0.700 ms before forwarding and 0.831 ms
from forwarding to the first upstream response byte on 114 selected
VeilGuard exchanges. The ordering reversed in the only qualifying observed
pair.
[Envoy timing and controls](phase2-upstream-timing.md#which-interval-was-longer)

At 550 requests/s, the first upstream to first downstream response byte
averaged 0.204 ms with VeilGuard and 0.014 ms on the router. VeilGuard's
paired p95 excess for this interval was 0.377 ms in the three qualifying
observed pairs. The sustained gate remains open.
[Stream-completion results](phase2-upstream-timing.md#what-did-envoy-measure-on-the-response-path)

At 550 requests/s, all 2,176 observed VeilGuard streams started downstream
after upstream reception finished. The mean wait after receipt was 141.2 µs,
or 67.06% of the forwarding interval. The router started downstream before
receipt finished on every stream.
[Final-byte measurements](phase2-upstream-timing.md#how-much-time-elapsed-after-the-last-upstream-byte)

On the 120 diagnostic streams at or above each round's post-receipt p95,
policy evaluation averaged 12.3 µs, approval wait 594.3 µs and Envoy's
post-receipt wait 664.0 µs. The queue released 119 of these responses.
[Response release measurements](phase2-response-release.md)

On the 112 queue releases in the post-receipt tail of the callback study,
the mean wait from enqueue to callback entry was 565.6 µs. The holder
took 6.2 µs from entry to its pre-resume timestamp.
[Queue callback study](phase2-response-release.md#where-does-the-queue-release-spend-its-time)

At 550 scheduled requests/s, mean queue delivery in the post-receipt tail
was shorter with two workers in 15 of 16 rounds. No round had both worker
counts on schedule. In the repeat, the tail averaged 814.1 µs with one
worker and 527.4 µs with two.
[Worker-count measurements](phase2-queue-workers.md)

At 450 scheduled requests/s, six of eight diagnostic worker-count pairs
qualified. On slow queue-released responses in those pairs, mean delivery
was 495.7 µs with one worker and 338.7 µs with two.
[Matched 450 requests/s results](phase2-queue-workers.md#results-at-450-requestss)

On the sustained two-worker profile, the retained build met the 2 ms
target in one of eight rounds. Median added client p95 was +5.49 ms.
The separate diagnostic measured 644.6 µs of queue delivery on 114
slow queue-released responses.
[Sustained release score](phase2-sustained-release.md#release-result)

Borrowing the fixed success event preserved all 13,056 event records in
the follow-up. The trial met the 2 ms target in three of eight rounds
and lowered p95 against the same-source control in four. It stays opt-in.
[Success-event comparison](phase2-sustained-release.md#does-borrowing-the-success-event-improve-sustained-latency)

Borrowing unescaped JSON strings saved three native allocations and 8,177
bytes per evaluation of the 8 KiB fixture. An escaped padding value reduced
the saving to 14 bytes. Local Envoy passed the escaped-body and rollback
checks. Borrowed decoding added a median 6.06 ms at client p95 over the
router and passed the 2 ms target in two of eight rounds. Ordinary decoding
from the same source passed in four. Keep the trial opt-in.
[Native and Envoy decoder results](phase2-policy-allocations.md#does-borrowing-improve-proxy-latency)

Inside Wasm, borrowing reduced evaluation p95 by a median 0.5 µs in
each direction on the original fixture and 1–2 µs on the escaped cases.
[Wasm evaluation timings](phase2-policy-allocations.md#how-long-does-evaluation-take-inside-wasm)
[Prior quota-period comparison](phase2-latency.md#does-the-cpu-quota-period-affect-sustained-latency)

With two workers sharing one CPU, the retained filter met the 2 ms
added-p95 target in one of six rounds at the 100 ms release setting and
five of six at 10 ms. Mean queue delivery on slow responses increased
from 514.8 to 762.8 µs at the shorter period.
[Queue delivery and quota periods](phase2-sustained-release.md#does-a-shorter-cpu-quota-period-change-response-queue-delivery)

On the same exchanges at 100 ms, slow response callbacks occurred in
5.7% of queue releases in both the slow and other client groups. The
uninstrumented release score was +8.036 ms at p95 and passed in one of
eight rounds.
[Client phases and queue overlap](phase2-client-queue.md)

At 100 ms, slow clients waited a mean 11.825 ms for response headers on
the retained filter and 6.276 ms on the router. The filter's mean was
higher in all eight rounds. The original client scored +4.331 ms added
p95 and met the 2 ms target once.
[Post-TLS phase comparison](phase2-client-queue.md#where-does-client-time-go-after-tls)

Matching those client phases to Envoy on fresh exchanges, the largest
median increase for slow clients at 100 ms was +1.80 ms from the first
upstream request byte sent to the first response byte received. The
ordinary client scored +7.49 ms added p95 and passed once in eight rounds.
[Sustained forwarding measurements](phase2-client-spans.md)

At 100 ms, slow VeilGuard exchanges spent a mean 2.462 ms waiting for
the first upstream byte after sending the request, compared with 1.201 ms
on the router. The fixture handler averaged 0.062 ms and 0.168 ms
respectively. The original client passed in two of eight rounds.
[Upstream send and fixture handling](phase2-client-spans.md#what-happens-after-envoy-sends-the-request)

Prestarting four fixture workers narrowed the slow-client post-send gap
in three of eight rounds. The original fixture scored +5.10 ms added p95,
and both fixture modes passed twice. Keep the original release reference.
[Fixture worker comparison](phase2-fixture-workers.md)

At one CPU, the ordinary client scored +7.55 ms added p95 and missed the
target in all eight rounds. At two CPUs the proxy recorded zero throttling
in the ordinary batches, and scored +0.75 ms with six rounds within target.
The post-send wait gap narrowed in four rounds.
[Proxy CPU quota and sustained latency](phase2-cpu-headroom.md)

At one CPU, full TLS 1.3 handshakes scored +3.29 ms added p95 (3/8
within target), versus +0.58 ms with verified resumption (7/8).
VeilGuard used about 66 ms more worker CPU per batch than its router
in either mode. [Full and resumed mTLS handshakes](phase2-handshakes.md)

Reusing the admission-time rule passed native and Wasm enforcement checks,
including in-flight reload and rollback. It added +4.61 ms at client p95
(1/8 within target). The same-source ordinary build added +3.63 ms (3/8).
Keep rule reuse experimental. [Admission-time rule reuse](phase2-rule-reuse.md)

Two runs of the identical retained filter split the +2 ms verdict in 3/12
rounds. Both missed in the other nine. The median absolute paired gap was
2.282 ms at client p95 and 7.464 ms of worker CPU per batch.
[Retained-build repeatability](phase2-repeatability.md)

Fat LTO added +5.609 ms at client p95 and met the target in 1/8 rounds.
Each repeated thin control also passed once. Keep thin LTO.
[Thin and fat Rust link-time optimization](phase2-lto.md)

Reusing the request-header map for method and path reduced header and identity
reads from 12 to 8 per exchange. The trial added 3.741 ms at p95, meeting
the +2 ms target in 2/8 rounds. Worker CPU increased by 6.346 ms per batch
against the paired control mean. Keep snapshot admission experimental.
[Snapshot admission results](phase2-scope-snapshot.md)

Checking scope and representation in one pass preserved the wire denial
order. It saved a median 11.843 ms of worker CPU per batch against the
two-pass control mean. The median absolute gap between those controls was
17.216 ms. Single pass met the +2 ms target in 1/8 rounds. Keep the trial
experimental. [Single-pass admission results](phase2-single-pass.md)

At 40–41 fields the guest scans took 0.792 µs for two passes and 0.799 µs
for a single pass after clock correction. Single pass was faster in 2/6
paired rounds. [Header scan timing and clock calibration](phase2-header-timing.md)

The SDK request-map read took 2.794 µs at 8–9 fields and 5.329 µs at
40–41 fields. It took longer than both Rust scans combined in all 18 runs.
[Request-map read timings](phase2-request-map-timing.md)

At a fixed eight added fields, the SDK read took 13.51, 31.51 and 13.41 µs
for 16-, 128- and 1,024-byte values. Increasing from 16 to 1,024 bytes
cost a paired median 2.65 µs, with increases in four of six rounds.
[Fixed-count header value measurements](phase2-request-value-timing.md)

Identical 128-byte controls differed by a median absolute 5.827 µs per
map read. The slower control used more worker CPU in 8/8 rounds and
had more runnable wait in 7/8. Both 128-byte controls exceeded both
other lengths in 1/8 rounds.
[Paired 128-byte control results](phase2-request-value-controls.md)

The uninstrumented release run passed in 4/8 matched A pairs and 3/8
matched B pairs. Replacing just the router baseline flipped 4/16 filter
verdicts. Identical routers differed by a median absolute 9.681 ms at
client p95 and identical filters by 18.990 ms. The +2 ms gate remains
open. [Repeated release baselines](phase2-release-controls.md)

The four-window follow-up passed the +2 ms target in 7/16 matched pairs
in window 1 and 1/16 in window 4. Adjacent windows differed by a median
absolute 2.61 ms on routers and 2.19 ms on VeilGuard. Fresh duplicates
differed by 17.73 and 6.84 ms at their first windows, respectively.
The release gate remains open. [Four windows on the same proxy](phase2-release-windows.md)

Alternating 256-exchange windows reduced median midpoint separation from
4.150 s to 1.073 s. The matched VeilGuard-first minus router-first contrast
was −0.48 ms under alternation and −10.22 ms under grouping. Alternation
lowered added p95 in four of eight rounds.
[Warmed proxy schedule comparison](phase2-alternating-windows.md)

Two identical alternating routers crossed +2 ms in 5/32 paired windows
and −2 ms in the other direction in 11/32. The enforcing pair crossed
+2 ms in 28/32. Its position-matched difference exceeded the signed
router control by a median across rounds of 9.58 ms. The release gate
remains open. [Alternating plain-router control](phase2-alternating-router-control.md)

Under the alternating schedule, two minimal Wasm filters added a median
2.363 ms to client p95 over their router. VeilGuard added 5.914 ms over
its minimal-filter control and used more worker CPU in all eight rounds
(median +409.1 µs per exchange).
[Alternating minimal-filter comparison](phase2-alternating-dispatch.md)

Full policy versus a precomputed edit in the same binary gave a median
+0.698 ms client p95 difference and higher worker CPU in four of eight
rounds. Identical full-policy proxies differed by a median absolute
2.756 ms at p95.
[Paired full-policy and fixed-edit results](phase2-alternating-fixed-body.md)

Direct guest timing put the median full-policy increment over fixture
lookup at 8 µs per request and 7 µs per response. Empty clock pairs had
a p95 of 1 µs. Full-first rounds gave smaller differences than fixed-first
rounds. [In-guest evaluation and clock overhead](phase2-fixed-evaluation.md)

With both proxies warmed, full evaluation added a median 13.375 µs
per request and 13.0 µs per response over fixed lookup. The gap was
7.5 µs larger in both directions when fixed lookup received the first
timed window. Startup order gave similar medians.
[Warmed evaluation results](phase2-warmed-evaluation.md)

Switching the leader on the same two proxies increased the median
full-minus-fixed gap by 4.375 µs per request and 4.875 µs per response
when fixed lookup led. Both increases were positive in all eight rounds.
[Within-pair traffic order results](phase2-switch-leader-evaluation.md)

Under the same order switch, the uninstrumented retained filter added a
median 5.13 ms to end-to-end client p95 over its plain router. Eight of
32 matched positions met +2 ms. The router-led gap was higher in seven
of eight rounds, with a median within-round increase of 2.42 ms.
[Client p95 by traffic order](phase2-switch-leader-client.md)

On two identical plain routers, switching traffic order changed the
signed B-minus-A p95 gap by +3.67 ms across rounds, with a positive
shift in all eight. The separate enforcing session measured +2.42 ms.
[Plain-router order control](phase2-switch-leader-routers.md)

With both pairs in the same eight rounds, VeilGuard added a median
8.44 ms to client p95. Subtracting the router-control gap at each
position left +8.70 ms across rounds. Switching the traffic leader
increased that difference in four rounds and reduced it in four.
Only 6/32 direct enforcing comparisons met +2 ms.
[Matched control and enforcing pairs](phase2-switch-leader-matched.md)

With scheduler counters sampled around each window, worker CPU time
tracked the matched client p95 gap in 38/48 within-round comparisons.
Worker wait agreed in 30/48 and throttled time in 25/48. Only 1/32
direct VeilGuard comparisons met +2 ms.
[Per-window scheduler results](phase2-matched-window-scheduler.md)

With full handshakes, TLS and cryptography accounted for 52.1% of
plain-router worker samples and 41.7% under enforcement. Shared-library
samples increased in all eight rounds. Sampling raised VeilGuard client
p95 by a median 1.79 ms. Five of 16 sampling-off comparisons met +2 ms.
[Worker CPU profiles and sampling overhead](phase2-worker-profile.md)

In the call-chain follow-up, 109 of the 139 extra samples in the
shared-library bucket landed in a perf map with a Wasm-entry ancestor.
The other 30 were additional libc samples. A size-optimized Rust build
was 15.1% smaller and passed the +2 ms gate in five of eight rounds.
Its median p95 exceeded the same-round release control mean by 1.39 ms.
The retained build remains the release reference. [Caller attribution and gate trial](phase2-worker-callers.md)

Two local symbolization sessions verified that V8 inlining can attribute a known
hot loop to its caller. The retained filter resolved 61 of 68 perf-map samples
across 34 functions. In six longer runs, `memcmp` led outright four times.
A word-wise body readback retained exact-byte verification and met +2 ms
in five of eight first-window comparisons. Two identical release controls
differed by a median absolute 13.91 ms. The retained filter remains the reference.
[Guest function counts and readback trial](phase2-guest-symbols.md#do-the-same-functions-lead-in-longer-runs)

With the client and Docker Engine together in an arm64 Linux VM, duplicate
retained filters had a median absolute p95 gap of 18.61 ms and duplicate
routers had a 10.46 ms gap. Nine of 16 matched enforcement comparisons
met +2 ms. A second session on a two-vCPU VMware guest also passed nine
of 16. The median identical-filter gap was 10.14 ms. The VMware repeat
with scored-window CPU counters passed 12 of 16. The slower duplicate
used more Envoy worker CPU in all eight filter pairs and all eight router
pairs. A further session measured client and fixture CPU separately. It
passed 11 of 16. In its widest identical-filter gap, the client and fixture
accounted for 64% of the extra guest CPU outside Envoy workers. Moving the
client from the router’s vCPU to the fixture’s vCPU then reduced the plain
router p95 midpoint by a paired median of 3.38 ms. Identical-router gaps
still reached 17.75 ms. In the matched filter/router follow-up, proxy-sharing
met +2 ms in seven of eight rounds and fixture-sharing in five of eight.
Each placement had lower added p95 in four rounds. In the direct comparison
with identical bounded logs, default placement met +2 ms in all eight
rounds (median +0.10 ms) and proxy-sharing in six (median +1.30 ms).
At default placement with scored-window CPU sampling disabled and the same
bounded logs, duplicate matched pairs each passed 5/8. Four of six misses
persisted against either router. A repeat retaining the individual worker
deltas passed 13/16. In the two misses against both routers, both workers
accumulated excess CPU and runnable wait. The latency gate remains open.
With per-worker connection counts, 11/16 matched pairs met +2 ms. In all
three misses against both routers, both filter workers still used more
CPU and waited longer per connection. The largest miss was +167.035 ms.
A repeat that separated the 256 timed connections from the 16 warmups
passed 14/16. Both misses persisted against both routers, and both filter
workers still accumulated excess CPU and runnable wait per timed connection.
A client phase breakdown measured 1.619 ms more post-handshake HTTP time
per filter tail exchange than per router tail exchange. Ordinary and
instrumented timing each passed 7/8, with different rounds missing +2 ms.
A follow-up found longer waits for complete response headers on the filter
in all eight rounds (+1.692 ms per tail exchange overall). Ordinary timing
passed 7/8, with a +9.971 ms miss in round two. Matching client exchanges
to Envoy records showed that the largest increase occurred before request
forwarding (+1.068 ms per tail exchange). Ordinary timing passed 4/8 and
instrumented timing passed 8/8. Splitting that interval at the final
downstream byte found +0.816 ms per tail exchange after receipt and
−0.067 ms during receipt. The ordinary release control passed 7/8.
On the next run, 75% of the additional post-receipt time on tail exchanges
fell before upstream TCP setup. The median round gap for that interval
was +0.557 ms. Ordinary timing passed 7/8. Next, measure the request-body
callback and approval wait on those same exchanges to locate the pre-setup cost.
[Upstream TCP setup measurements](phase2-linux-controls.md#how-much-of-the-post-receipt-wait-overlapped-tcp-setup)

**Depends on:** proven callback, blocking, and memory semantics.

**Deliver:** strict policy schema, JSON parser, explicit field removal, secret-marker
blocking, metadata-only events, native policy validation/simulation, and the first
identifier detector with a documented synthetic corpus. Add detectors incrementally.

**Exit gate:** native/Wasm parity; duplicate-key rejection; malformed and oversize
input denial; valid output types; no payloads in telemetry; no release of an
original body after a failed transformation. Document unsupported formats.

## Phase 3 — API and AI egress · 0.3.0

**Depends on:** a complete JSON enforcement path.

**Deliver:** route/destination scoping, supported AI request schemas, outbound TLS
visibility guide, redaction coverage, and operational canaries. Complete PESEL,
IBAN, email, and phone detectors only with reviewed domain-specific tests.

**Exit gate:** controlled end-to-end requests prove prohibited fields never reach
the mock provider. Test retries, redirects, alternate routes, proxy bypass, and
connection reuse. Measure latency/memory on a named benchmark profile.

## Phase 4 — Tenant-aware MCP and exports · 0.4.0

**Depends on:** trusted identity mapping and safe event schemas.

**Deliver:** policy isolation, supported bounded MCP result structures, tenant
mapping, export thresholds, and rule conflict diagnostics. Streaming MCP remains
unsupported unless a separate safe algorithm and transport gate pass.

**Exit gate:** cross-tenant negative tests; forged-header rejection; all supported
MCP content fields inspected; count/size thresholds enforced before release;
no high-cardinality customer labels or dynamic fields in telemetry.

## Phase 5 — Hardening · 0.5.0 → 0.9.0

**Depends on:** stable core feature scope and reproducible host matrix.

**Deliver:** fuzzing campaigns, load/soak testing, resource isolation, policy upgrade
and rollback tooling, signed artifacts, SBOMs, dependency/license checks, independent
security review, disaster recovery exercises, and operator playbooks.

**Exit gate:** no unresolved critical/high security findings; agreed performance
budget met on reproducible profiles; fault recovery verified; support ownership
and private disclosure channel staffed. Define explicit exceptions if a finding
cannot be fixed before a non-production preview.

## Phase 6 — Stable contract · 1.0.0-rc.N → 1.0.0

**Depends on:** hardening evidence and operational ownership.

**Deliver:** stable public policy `v1`, migration guide, supported runtime matrix,
documented detector coverage, reproducible artifacts, and user acceptance results.

**Exit gate:** the release checklist is complete; first-time users can install,
verify enforcement, diagnose a synthetic block, and roll back using the book.
Publish precise limitations. No blanket "prevents all data loss" claim.

## Work ownership and sequence

| Workstream | Accountable role | Must coordinate with |
| --- | --- | --- |
| Engine, parser, detectors | Rust engineering lead | Security reviewer and application schema owners |
| Wasm/Envoy integration | Platform integration lead | Cluster owner and runtime maintainer |
| Policy and tenant semantics | Security architecture lead | Identity and authorization owners |
| CI and supply chain | Release engineering lead | Repository administrators |
| Book and operator experience | Developer experience lead | First-time users and support owner |

These are roles to assign, not assumed staffed teams. Do not estimate calendar
delivery until staffing and each phase's scope are agreed. Within each phase,
prioritize the smallest demonstrable protection boundary before more detectors.

## Open decisions

Record the target mesh minor and proxy digest, gateway versus sidecar topology,
verified identity property source, accepted JSON schemas, benchmark hardware,
event retention requirements, registry and signing authority, and support owner.
Resolve each before the milestone that depends on it; never copy private values
into this public design repository.
