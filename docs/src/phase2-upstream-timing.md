# Where does Envoy spend time before the upstream responds?

The [ordinary HTTPS study](phase2-rate-sweep.md#what-happened-between-the-request-write-and-the-response-headers)
placed 59.02% of VeilGuard's measured late-start overlap in the interval
between completing a request write and receiving complete response headers.
This experiment measures two intervals inside Envoy on the same exchanges.

| Envoy interval | Starts | Ends | Work covered |
| --- | --- | --- | --- |
| Before forwarding | First downstream request byte (`DS_RX_BEG`) | First upstream request byte sent (`US_TX_BEG`) | Request handling before the upstream write, including time acquiring an upstream connection |
| Upstream to first response byte | First upstream request byte sent (`US_TX_BEG`) | First upstream response byte received (`US_RX_BEG`) | Sending the request, fixture and transport work, and receiving the start of the response |

## How are the measurements associated?

Four clients schedule 550 requests/s on fresh authenticated connections.
In the observed runs, the local proxy returns two integer microsecond
durations with each synthetic response using Envoy's existing
`COMMON_DURATION` formatter. The client checks that each timing field
is present exactly once and contains a bounded decimal value. It also
checks the response bytes and records request-write completion and
response-header receipt using the ordinary HTTPS connection path.

Each client associates a delayed start with its own immediately preceding
exchange, including the final warmup when the first timed start is late.
The report groups predecessors for all timed starts, starts at least one
request slot late, and the subset of those late starts whose delay
overlapped the preceding response-header wait. One slot at this rate is
1/550 s. Only aggregate counts and durations are retained.

The Envoy columns describe the full server intervals for those selected
exchanges. The client header wait has different endpoints and runs on a
different clock. In particular, Envoy can receive part of the request
before the client's write returns, and the client can still be waiting
after Envoy receives the first response byte.

Eight rounds balance the order of plain router and VeilGuard runs, with
and without observation. The controls use the ordinary client without
internal timestamps and the proxy without the timing filter. All runs
use the same 8 KiB fixture and two-worker, one-CPU budget. A comparable
pair must meet the [scheduled-load checks](phase2-rate-sweep.md#how-to-read-the-comparison)
on both proxies.
