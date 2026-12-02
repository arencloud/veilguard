//! Experimental fail-closed Proxy-Wasm adapter for paired JSON removal and host probes.

pub mod config;
pub mod identity;
pub mod pair;
pub mod stream;

#[cfg(target_arch = "wasm32")]
mod adapter;
