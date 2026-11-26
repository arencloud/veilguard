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

> **Edition 0 · 2026-11-26 · Architecture and foundation**
> The application is not production-ready. Unless marked **implemented**, runtime
> behavior in this book is a design requirement. Example policies and deployment
> files are proposals, not runnable protection. No Wasm module is published.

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

The Rust workspace contains a dependency-free decision core and a CLI that shows
help, version, and a synthetic fail-closed decision. Tests cover the mode and
completeness contract. Repository checks and the documentation build are defined
in GitHub Actions. The diagrams are local SVG files, with explanatory prose so
their meaning is available without relying on color or visual layout.

The core is deliberately small. It cannot inspect bytes, authenticate a caller,
load a policy, mutate an HTTP body, or intercept traffic. Those capabilities have
explicit milestones and acceptance tests in this book.

## How to read the diagrams

Solid arrows show a message or artifact moving between components. Dashed arrows
show configuration or metadata rather than application payloads. Teal denotes
the inspection boundary; copper denotes a decision or release gate. Every
diagram states its sequence or boundary in the surrounding text.
