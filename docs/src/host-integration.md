# Host integration · Turning findings into release gates

> **Historical investigation.** The observations and artifact hashes below retain
> their original scope. See [current Phase 1 acceptance](phase1.md) and the
> [authenticated lab procedure](mesh-acceptance.md) for the current contract.

**Investigation update · 2026-11-27 · experimental only**

The second host experiment establishes authenticated identity on all four lab
attachment types. It also reproduces a TLS session-resumption limitation. The
single-filter buffering gate remains open: the tested stock WasmPlugin API cannot
enable the needed Envoy option. The [paired implementation](paired-filter.md)
now passes local body tests and the first [four-attachment mesh matrix](paired-mesh.md)
without that option. Complete authenticated acceptance remains pending. This
chapter preserves the earlier identity investigation and separates those contracts.

## Check the actual host setting locally

The Rust CLI now accepts one Envoy HTTP Wasm `typed_config` JSON object through
standard input. It checks the host option, fail-closed settings, V8 selection,
and an unambiguous local-file code source with an absolute path.
It emits only fixed field names and booleans, never configuration content.

```sh
cargo run -p veilguard-cli --locked -- host-check \
  < tests/host/fixtures/host-contract.json
```

```json
{"buffering_option_enabled":true,"failure_policy_closed":true,"v8_runtime_selected":true,"local_file_code_configured":true,"identity_verified":false,"deployment_certified":false}
```

Exit `0` means these static settings passed; `3` means a required setting failed;
`2` means unreadable, malformed, ambiguous, unsupported, or oversized input.
Input is limited to 64 KiB. Duplicate fields affecting a check are rejected.
Unknown host fields are generally ignored, so this is not a complete Envoy schema
validator. Code-source variants are parsed strictly: ambiguous or unknown variants
return `2`. Missing code, remote code, inline/environment code, and empty, relative
or control-character paths cannot pass the local-file check and return `3`.
The command does not open the named file or verify its checksum.
The synthetic fixture above describes a contract, not a runnable proxy bootstrap.

For a real deployment, save the selected **active** ECDS Wasm `typed_config`
locally under ignored `tmp/`, then pass that object to the command. Keep the
complete admin dump private; do not upload it to CI, an issue, or a hosted tool.
The CLI cannot establish that a configuration is active, attached to the intended
route, compatible with a particular binary, or backed by the approved module.
It also cannot authenticate a live connection. The two final report fields stay
false because those checks were not performed, not because identity was observed
to be invalid. All four saved cluster configurations failed the buffering check.
The [local reload experiment](host-lifecycle.md) also found that an ECDS dump can
show a rejected update while the worker still uses its earlier policy. Treat a
dump as diagnostic input, and establish enforcement through live traffic and
update outcomes before treating a rollout as complete.

The new `local_file_code_configured` field tightens the development CLI contract:
configurations that previously passed without specifying their module source now
fail. Istio's agent-resolved local file remains the intended profile. Direct
asynchronous remote loading through ECDS is excluded after a synthetic negative
request bypassed the unloaded module in the local test; see
[artifact loading and activation](host-activation.md). This is separate from the
WasmPlugin OCI downloader and does not establish a bypass in that path.

## Buffering integration decision

| Candidate | Finding | Decision |
| --- | --- | --- |
| Put the option in WasmPlugin `pluginConfig` | This is guest JSON, not Envoy `PluginConfig` | Rejected; the guest's strict parser denies unknown keys |
| Merge the generated ECDS config through EnvoyFilter | The reviewed implementation processes `EXTENSION_CONFIG` patches only for `ADD` | Not a working merge path |
| Replace the filter with separately generated configuration | Duplicates the deployment/configuration contract and needs separate topology proof | Not adopted as a portable solution |
| Forward the setting through a custom Istio extension API | Local patch experiment passed | Archived; excluded by the unmodified-platform requirement |
| Use stock header Pause / Continue | Pause suppresses body callbacks; Continue releases headers early in the local probe | Neither meets whole-message inspection; see [measured results](stock-host.md) |
| Compose two standard WasmPlugin instances | Earlier inspector receives body callbacks while companion holds headers | Local and first mesh body tests pass; complete installation and authenticated acceptance remain open |

The source check uses the [WasmPlugin API](https://github.com/istio/api/blob/master/extensions/v1alpha1/wasm.proto)
and [ECDS patch implementation](https://github.com/istio/istio/blob/master/pilot/pkg/networking/core/envoyfilter/extension_configuration_patch.go).
The absence of an ECDS merge path is a source finding; no production patch or
control-plane upgrade was performed. An EnvoyFilter that modifies a TLS cluster
is a different operation and does not solve the ECDS buffering problem.

### Archived upstream experiment

The [archived patch bundle](istio-proposal.md) implements the following
specification against pinned sources and passed local tests. It is **not an
existing released API field or a submitted PR**, and adopting it is not part of
Phase 1. The experiment:

1. Introduces an optional host-level setting on the extension API, preserving
   absence/default behavior for existing users. For WasmPlugin, a proposed JSON
   name is `allowOnHeadersStopIteration`; its final name requires upstream review.
2. Forwards the optional value into Envoy's
   `PluginConfig.allow_on_headers_stop_iteration`, including any compatibility
   conversion from WasmPlugin to the current internal extension representation.
3. Preserves the value in common HTTP filter generation and the agent rewrite
   without copying it into the guest's policy JSON.
4. Adds API/schema, translation, host-generation and agent tests for unset, false
   and true; network plugin combinations are rejected.
5. Runs local wire tests on the generated configurations, including chunking,
   last-byte request mismatch, response mismatch and timeout.

This research demonstrates the effect of the missing host setting; it does not
provide an allowed deployment solution. No custom CRD or control plane is required
or recommended for VeilGuard's delivery path.

No application change can turn an unknown guest policy key into this host field.
Keep `Pause` and bounded timeout denial until a supported integration passes the
wire tests. No blanket host default change or ABI-version spoofing is proposed.
See [Envoy's host contract](https://www.envoyproxy.io/docs/envoy/latest/api-v3/extensions/wasm/v3/wasm.proto.html).

## Explicit identity sources

`require_peer_identity` remains enabled by default. The new `identity_source`
field selects exactly one contract; there is no automatic fallback.

| Value | Required host evidence | Lab result |
| --- | --- | --- |
| `downstream_tls` (default) | mTLS present, certificate validation true, bounded SPIFFE URI SAN | Full handshakes accepted in local Envoy and sidecar/gateway labs |
| `istio_peer_principal` | Authenticated HBONE peer propagated as `filter_state["io.istio.peer_principal"]` | Waypoint positive and wrong-source negative tests passed |

The URI checker rejects malformed/oversized identities, URI escapes, ports,
queries and fragments. It is a conservative syntax subset, not authorization.
Trust-domain allowlists, caller-to-tenant mapping, and entitlement checks remain
future policy work. A valid peer identity does not imply permission to receive
sensitive data.

The waypoint setting is appropriate only after reviewing the listener chain:
HBONE termination must require and validate client certificates, set the principal
from the peer certificate SAN, and propagate that state to the internal HTTP
listener. No header-to-state writer may replace it. The lab verified the
certificate-required context and certificate-SAN writer in active configuration.
The [Istio waypoint implementation](https://github.com/istio/istio/blob/master/pilot/pkg/networking/core/listener_waypoint.go)
and [identity propagation issue](https://github.com/istio/istio/issues/62852)
explain why direct downstream TLS properties are insufficient at the internal
HTTP listener. This internal contract requires revalidation on mesh upgrades.

The sidecar lab used explicit `STRICT` PeerAuthentication and `ISTIO_MUTUAL`
DestinationRule. Gateway listeners used `HTTPS` / `ISTIO_MUTUAL`, with matching
service protocol and client SNI. These were internal gateway hops, not public
Internet ingress or mandatory external egress routes. The ambient fixture also
used strict peer authentication to reject an unmeshed caller. Forged identity
headers from that caller did not release the fixture at any of the four targets.
This does not exhaustively prove resistance to every alternate route or bypass.
After those identity checks, authenticated body probes still timed out closed at
all four attachments, isolating the missing host buffering option. All three
follow-up lab namespaces were removed after ownership verification.

## TLS resumption: an additional host gate

The pinned local Envoy 1.40.2 accepted the fixture after a full mutual-TLS handshake.
When the same authenticated TLS 1.2 session was explicitly resumed,
`peer_certificate_valid` did not satisfy the adapter and the request was denied.
The test checks `session_reused` so an ordinary second handshake cannot be mistaken
for resumption. The sidecar lab also reported certificate presence and a valid URI
shape while the certificate-valid property became false on subsequent connections.
The local reproduction supports session resumption as the explanation for that
cluster behavior; it is not a claim about every TLS version or host build.

The adapter retains the validation check and fails closed. There is no fallback
to certificate presence alone. The local suite also demonstrates that disabling
both stateful and stateless server resumption restores repeated full-handshake
success. This is an availability mitigation with a handshake cost, not a claim
that resumed connections are unauthenticated.

For the **archived diagnostic cluster experiment**, an EnvoyFilter set `UpstreamTlsContext.max_session_keys`
to `0` only on the lab client's three exact destination clusters. The merged TLS
certificate contexts remained present. Three successive identity checks then
passed at each of the four attachment types, including the waypoint's separate
identity source. The archived lab-only template below
requires an existing explicit mutual-TLS destination rule and active-configuration
verification. It is not a Phase 1 delivery dependency, a production recommendation,
or a fix for every caller. The newer paired mesh experiments install no EnvoyFilter.
See [Envoy's TLS settings](https://github.com/envoyproxy/data-plane-api/blob/main/envoy/extensions/transport_sockets/tls/v3/tls.proto).

```yaml
{{#include ../../deploy/istio/lab/disable-client-resumption.yaml.example}}
```

A supported profile must demonstrate stable validation evidence across its
actual connection lifecycle using released platform features. The diagnostic
EnvoyFilter above does not close that gate. Do not infer success from one request
or weaken the certificate-validation requirement to make a probe pass.

## Acceptance ledger

- Implemented: bounded Rust host-setting check; explicit waypoint identity source;
  conservative URI validation; local TLS positive/negative and resumption tests.
- Verified in isolated cluster profiles: authenticated full handshakes, waypoint
  filter-state provenance, repeated identity checks with the lab mitigation,
  wrong-source denial, and unmeshed forged-header rejection.
- Follow-up: paired buffering passes the first mesh body matrix on stock APIs;
  see [paired mesh validation](paired-mesh.md) for its separate evidence and limits.
- Still open: stable resumption behavior, the complete authenticated acceptance
  matrix, all bypass paths, continuous rollout coverage, and the remaining
  [Phase 1 gates](phase1.md).

No production support or Phase 1 completion is claimed. Application code remains
Rust; Python/OpenSSL are synthetic test and packaging tools.
