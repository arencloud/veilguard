//! Experimental fail-closed Proxy-Wasm adapter for paired JSON removal and host probes.

pub mod config;
pub mod identity;
pub mod pair;
pub mod stream;

#[cfg(all(feature = "lab-fixed-body", any(target_arch = "wasm32", test)))]
mod fixed_body;

#[cfg(target_arch = "wasm32")]
mod adapter;

#[cfg(any(test, target_arch = "wasm32"))]
mod headers;

#[cfg(all(target_arch = "wasm32", feature = "lab-timing"))]
mod timing;

#[cfg(all(target_arch = "wasm32", feature = "lab-wakeup"))]
mod wakeup;

#[cfg(all(target_arch = "wasm32", feature = "lab-hostcalls"))]
mod hostcall_profile;
