# The VeilGuard Book

![VeilGuard — Data loss prevention, by design.](assets/veilguard-cover.png)

**A practical design for protecting application traffic with Rust and Istio.**

An API returns a customer record. A service sends a prompt to an AI provider.
An MCP tool hands structured results to an agent. Each exchange crosses a
boundary where a small policy mistake can disclose more than intended.

VeilGuard aims to put an explicit decision at that boundary: inspect locally,
apply the right policy, and release only what that policy permits. This book
explains the product, its security assumptions, the architecture, and the work
required to earn confidence in it.

> **Edition 1 · 2026-11-27 · The proven experimental host boundary**
> The application is not production-ready. Unless marked **implemented**, runtime
> behavior in this book is a design requirement. Phase 1 authenticated acceptance is complete
> for four explicit attachment profiles; full DLP remains planned. Read the [Phase 1 evidence](phase1.md)
> before using the deny-only laboratory templates.

## Choose a reading path

| You are here to… | Begin with… |
| --- | --- |
| Understand the product | [Purpose and boundaries](purpose.md) |
| Run the current code | [Your first local session](getting-started.md) |
| Review security assumptions | [Security and privacy](security.md) |
| Build the Rust Wasm filter | [Architecture](architecture.md), then [inspection](inspection.md) |
| Integrate Istio | [Deploying with WasmPlugin](wasmplugin.md) |
| Plan delivery | [Development phases](roadmap.md) |
| Operate a future release | [Operations](operations.md) and [versioning](versioning.md) |

## What exists today

The Rust workspace contains a dependency-free decision core, a small developer
CLI, and an experimental Proxy-Wasm adapter. Native and real Envoy tests cover
configuration, bounded buffering, synthetic decisions, denial, and host failures. Repository checks and the documentation build are defined
in GitHub Actions. The diagrams are local SVG files, with explanatory prose so
their meaning is available without relying on color or visual layout.

The adapter can deny traffic or inspect one exact synthetic fixture. Real DLP
policy, detectors, and redaction remain planned. Its current host integration
contract, completed acceptance ledger, and limits are recorded in [Phase 1](phase1.md).

## How to read the diagrams

Solid arrows show a message or artifact moving between components. Dashed arrows
show configuration or metadata rather than application payloads. Teal denotes
the inspection boundary; copper denotes a decision or release gate. Every
diagram states its sequence or boundary in the surrounding text.
