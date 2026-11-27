//! Phase-1 host experiment: fail-closed by default, fixed synthetic probe only.
//! No DLP detectors, arbitrary-content allow mode, or redaction are implemented.

pub mod config;
pub mod identity;
pub mod pair;
pub mod stream;

#[cfg(target_arch = "wasm32")]
mod adapter;
