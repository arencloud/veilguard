//! Bounded, payload-free protocol between two filters on the same HTTP stream.
//! Records live in host filter state, never in caller-controlled HTTP headers.

use crate::config::{Config, Direction, IdentitySource, Mode};
use serde::Deserialize;

/// Position in request filter order; response order is reversed by Envoy.
#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Role {
    /// Inspect requests, hold response headers.
    Front,
    /// Hold request headers, inspect responses.
    Back,
}

/// Both instances must use the same revision and inspection configuration.
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PairConfig {
    /// Explicit position; never inferred from a request header.
    pub role: Role,
    /// Operator-selected compatibility revision, 1–32 ASCII label characters.
    pub revision: String,
}

impl PairConfig {
    pub(crate) fn valid(&self) -> bool {
        !self.revision.is_empty()
            && self.revision.len() <= 32
            && self
                .revision
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b".-_".contains(&b))
    }
}

/// Closed protocol states. Missing, malformed, and mismatched records never allow.
#[derive(Clone, Copy)]
pub enum State {
    /// Inspector received headers but has not completed inspection.
    Inspecting = 1,
    /// The companion holds headers under the identical configuration.
    Holding = 2,
    /// The inspector validated the complete body and verified any required replacement.
    Approved = 3,
}

/// Exact configuration binding, excluding role and lab fault injection only.
/// This is an equality contract between trusted filters, not a signature.
#[derive(Clone)]
pub struct Binding {
    inspecting: Vec<u8>,
    holding: Vec<u8>,
    approved: Vec<u8>,
}

impl Binding {
    /// Snapshot every enforcement setting used by this experimental schema.
    #[must_use]
    pub fn new(config: &Config) -> Option<Self> {
        let pair = config.pair.as_ref()?;
        let build = || {
            let mut bytes = b"VGPAIR\x01".to_vec();
            bytes.push(match config.mode {
                Mode::Deny => 0,
                Mode::SyntheticProbe => 1,
                Mode::CompileOnly => 3,
                Mode::JsonRemoval => 4,
                #[cfg(feature = "replacement-probe")]
                Mode::ReplacementProbe => 2,
            });
            bytes.push(match config.direction {
                Direction::Request => 1,
                Direction::Response => 2,
                Direction::Both => 3,
            });
            bytes.push(u8::from(config.require_peer_identity));
            bytes.push(match config.identity_source {
                IdentitySource::DownstreamTls => 1,
                IdentitySource::IstioPeerPrincipal => 2,
                IdentitySource::ValidatedMtlsListener => 3,
            });
            bytes.extend_from_slice(&(config.max_body_bytes as u64).to_le_bytes());
            bytes.extend_from_slice(&(config.max_active_streams as u64).to_le_bytes());
            bytes.extend_from_slice(&config.buffer_timeout_ms.to_le_bytes());
            if let Some(policy) = &config.policy {
                bytes.extend_from_slice(policy.fingerprint());
            }
            bytes.extend_from_slice(pair.revision.as_bytes());
            let record = |state: State| {
                let mut record = Vec::with_capacity(bytes.len() + 1);
                record.extend_from_slice(&bytes);
                record.push(state as u8);
                record
            };
            Self {
                inspecting: record(State::Inspecting),
                holding: record(State::Holding),
                approved: record(State::Approved),
            }
        };
        #[cfg(all(target_arch = "wasm32", feature = "lab-hostcalls"))]
        let binding = crate::hostcall_profile::record_bytes(build);
        #[cfg(not(all(target_arch = "wasm32", feature = "lab-hostcalls")))]
        let binding = build();
        Some(binding)
    }

    /// Return the owned wire record for callers that need a separate buffer.
    #[must_use]
    pub fn record(&self, state: State) -> Vec<u8> {
        self.record_bytes(state).to_vec()
    }

    /// Borrow the immutable wire record for this configuration and state.
    #[must_use]
    pub fn record_bytes(&self, state: State) -> &[u8] {
        match state {
            State::Inspecting => &self.inspecting,
            State::Holding => &self.holding,
            State::Approved => &self.approved,
        }
    }
}

/// Fixed state key, scoped by Envoy to this stream's filter chain.
#[must_use]
pub const fn key(response: bool, holder: bool) -> &'static str {
    match (response, holder) {
        (false, false) => "veilguard.pair.request.inspector",
        (false, true) => "veilguard.pair.request.holder",
        (true, false) => "veilguard.pair.response.inspector",
        (true, true) => "veilguard.pair.response.holder",
    }
}

/// Marks a local denial so both instances bypass their own generated response.
pub const ABORT: &str = "veilguard.pair.local_denial";
