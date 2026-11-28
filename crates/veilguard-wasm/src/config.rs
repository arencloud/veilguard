//! Small, strict configuration for the host compatibility experiment.

use crate::pair::PairConfig;
use serde::Deserialize;

/// Maximum serialized configuration size, checked before parsing or host copying.
pub const MAX_CONFIG_BYTES: usize = 4096;
/// The only body accepted by explicitly enabled lab probe mode.
pub const FIXTURE: &[u8] = b"{\"fixture\":\"veilguard-phase1\"}";

/// Protected HTTP direction, independent of sidecar/gateway traffic direction.
#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Direction {
    /// Inspect the request before forwarding to the upstream.
    Request,
    /// Inspect the response before forwarding to the downstream.
    Response,
    /// Inspect both halves of the stream.
    Both,
}

/// This phase deliberately has no unrestricted forwarding mode.
#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    /// Deny immediately; this is the default.
    #[default]
    Deny,
    /// Lab-only compatibility probe accepting exactly [`FIXTURE`].
    SyntheticProbe,
    /// Rewrites one fixed laboratory message in the Phase 2 experiment.
    #[cfg(feature = "replacement-probe")]
    ReplacementProbe,
}

/// Host identity contract. Selection must match the reviewed listener topology.
#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum IdentitySource {
    /// A directly validated downstream mutual-TLS certificate.
    #[default]
    DownstreamTls,
    /// Istio's authenticated HBONE peer, propagated through trusted filter state.
    /// Only select this on a verified waypoint profile; never derive it from headers.
    IstioPeerPrincipal,
    /// Certificate identity on a listener requiring and validating client TLS.
    /// Requires separate active-listener preflight; unlike `downstream_tls`,
    /// this contract remains valid when the host resumes an authenticated session.
    ValidatedMtlsListener,
}

/// Runtime configuration; callers must validate through [`Config::parse`].
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Config {
    schema_version: String,
    /// Requested mode; defaults to deny.
    #[serde(default)]
    pub mode: Mode,
    /// Which HTTP messages this instance protects.
    pub direction: Direction,
    /// Cap on the cumulative buffered body, at most 64 KiB.
    pub max_body_bytes: usize,
    /// Cap on live HTTP contexts per plugin root, at most 128.
    pub max_active_streams: usize,
    /// Deadline for each buffered message, between 100 and 30,000 milliseconds.
    pub buffer_timeout_ms: u64,
    /// Require a peer identity from the explicitly selected trusted host source.
    #[serde(default = "require_identity")]
    pub require_peer_identity: bool,
    /// Explicit host identity source; defaults to direct downstream mutual TLS.
    #[serde(default)]
    pub identity_source: IdentitySource,
    /// Explicit acknowledgment required for synthetic probe mode.
    #[serde(default)]
    pub acknowledge_lab_only: bool,
    /// Fault injection is rejected unless built with the `lab-faults` feature.
    #[serde(default)]
    pub lab_fault: Option<String>,
    /// Experimental paired-filter contract; requires schema v1alpha2 and its build.
    #[serde(default)]
    pub pair: Option<PairConfig>,
}

const fn require_identity() -> bool {
    true
}

/// An intentionally payload-free configuration error.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct InvalidConfig;

impl Config {
    /// Parse strictly, including rejecting duplicate fields and unknown keys.
    pub fn parse(bytes: &[u8]) -> Result<Self, InvalidConfig> {
        Self::parse_with_features(
            bytes,
            cfg!(feature = "paired-filter"),
            cfg!(feature = "lab-faults"),
        )
    }

    /// Validate a document for native review without enabling a runtime feature.
    /// Paired schema is accepted, but fault injection is always rejected.
    /// This does not establish which artifact is running on a host.
    #[cfg(not(target_arch = "wasm32"))]
    pub fn parse_for_review(bytes: &[u8]) -> Result<Self, InvalidConfig> {
        Self::parse_with_features(bytes, true, false)
    }

    fn parse_with_features(
        bytes: &[u8],
        paired: bool,
        faults: bool,
    ) -> Result<Self, InvalidConfig> {
        if bytes.is_empty() || bytes.len() > MAX_CONFIG_BYTES {
            return Err(InvalidConfig);
        }
        let config: Self = serde_json::from_slice(bytes).map_err(|_| InvalidConfig)?;
        let schema_valid = match (config.schema_version.as_str(), &config.pair) {
            ("phase1.v1alpha1", None) => true,
            ("phase1.v1alpha2", Some(pair)) => {
                paired && config.acknowledge_lab_only && pair.valid()
            }
            _ => false,
        };
        #[cfg(feature = "replacement-probe")]
        let schema_valid = if config.mode == Mode::ReplacementProbe {
            paired
                && config.schema_version == "phase2.replacement-probe"
                && config.acknowledge_lab_only
                && config.pair.as_ref().is_some_and(PairConfig::valid)
        } else {
            schema_valid
        };
        let fault_supported = match config.lab_fault.as_deref() {
            None | Some("trap_on_request" | "exhaust_memory_on_request") => true,
            #[cfg(feature = "replacement-probe")]
            Some("withhold_replacement" | "expire_after_replacement") => {
                config.mode == Mode::ReplacementProbe
            }
            _ => false,
        };
        if !schema_valid
            || !(1..=65536).contains(&config.max_body_bytes)
            || !(1..=128).contains(&config.max_active_streams)
            || !(100..=30000).contains(&config.buffer_timeout_ms)
            || (config.mode == Mode::SyntheticProbe && !config.acknowledge_lab_only)
            || (config.identity_source == IdentitySource::ValidatedMtlsListener
                && (config.pair.is_none() || !config.acknowledge_lab_only))
            || (config.lab_fault.is_some()
                && (!faults || !config.acknowledge_lab_only || !fault_supported))
        {
            return Err(InvalidConfig);
        }
        Ok(config)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const VALID: &str = r#"{"schema_version":"phase1.v1alpha1","direction":"both","max_body_bytes":64,"max_active_streams":8,"buffer_timeout_ms":1000}"#;

    #[test]
    fn replacement_requires_matching_build_schema_role_and_acknowledgment() {
        let probe = br#"{"schema_version":"phase2.replacement-probe","mode":"replacement_probe","pair":{"role":"front","revision":"lab-1"},"acknowledge_lab_only":true,"direction":"both","max_body_bytes":128,"max_active_streams":8,"buffer_timeout_ms":500}"#;
        let mut doc: serde_json::Value = serde_json::from_slice(probe).unwrap();
        assert_eq!(
            Config::parse(probe).is_ok(),
            cfg!(feature = "replacement-probe")
        );
        for (field, value) in [
            ("schema_version", serde_json::json!("phase1.v1alpha2")),
            ("mode", serde_json::json!("synthetic_probe")),
            ("acknowledge_lab_only", serde_json::json!(false)),
            ("pair", serde_json::Value::Null),
        ] {
            let saved = doc[field].clone();
            doc[field] = value;
            assert!(Config::parse(&serde_json::to_vec(&doc).unwrap()).is_err());
            doc[field] = saved;
        }
    }

    #[test]
    fn defaults_require_identity_and_deny() {
        let config = Config::parse(VALID.as_bytes()).unwrap();
        assert_eq!(config.mode, Mode::Deny);
        assert!(config.require_peer_identity);
        assert_eq!(config.identity_source, IdentitySource::DownstreamTls);
    }

    #[test]
    fn rejects_ambiguous_unknown_and_out_of_range_configuration() {
        for input in [
            VALID.replace("\"both\"", "\"request\",\"direction\":\"both\""),
            VALID.replace("\"both\"", "\"both\",\"secret\":\"not-logged\""),
            VALID.replace(":64", ":0"),
            VALID.replace(":64", ":65537"),
            VALID.replace(":8", ":129"),
            VALID.replace(":1000", ":0"),
            VALID.replace("phase1.v1alpha1", "v1"),
            VALID.replace(
                "\"both\"",
                "\"both\",\"identity_source\":\"request_header\"",
            ),
            VALID.replace("\"both\"", "\"both\",\"mode\":\"synthetic_probe\""),
        ] {
            assert!(Config::parse(input.as_bytes()).is_err());
        }
        assert!(Config::parse(&vec![b' '; MAX_CONFIG_BYTES + 1]).is_err());
    }

    #[test]
    fn fault_injection_is_a_separate_build_and_requires_acknowledgment() {
        for fault in ["trap_on_request", "exhaust_memory_on_request"] {
            let config = VALID.replace(
                "\"both\"",
                &format!("\"both\",\"lab_fault\":\"{fault}\",\"acknowledge_lab_only\":true"),
            );
            assert_eq!(
                Config::parse(config.as_bytes()).is_ok(),
                cfg!(feature = "lab-faults")
            );
            assert!(
                Config::parse(
                    config
                        .replace("lab_only\":true", "lab_only\":false")
                        .as_bytes()
                )
                .is_err()
            );
        }
    }

    #[test]
    fn paired_schema_requires_explicit_build_acknowledgment_and_bounded_revision() {
        let paired = VALID.replace("phase1.v1alpha1", "phase1.v1alpha2").replace(
            "\"direction\"",
            r#""acknowledge_lab_only":true,"pair":{"role":"front","revision":"lab-1"},"direction""#,
        );
        assert_eq!(
            Config::parse(paired.as_bytes()).is_ok(),
            cfg!(feature = "paired-filter")
        );
        #[cfg(not(target_arch = "wasm32"))]
        assert!(Config::parse_for_review(paired.as_bytes()).is_ok());
        let listener = paired.replace(
            "\"direction\"",
            "\"identity_source\":\"validated_mtls_listener\",\"direction\"",
        );
        assert_eq!(
            Config::parse(listener.as_bytes()).is_ok(),
            cfg!(feature = "paired-filter")
        );
        assert!(
            Config::parse(
                VALID
                    .replace(
                        "\"direction\"",
                        "\"identity_source\":\"validated_mtls_listener\",\"direction\""
                    )
                    .as_bytes()
            )
            .is_err()
        );
        #[cfg(not(target_arch = "wasm32"))]
        assert!(
            Config::parse_for_review(
                paired
                    .replace(
                        "\"direction\"",
                        "\"lab_fault\":\"trap_on_request\",\"direction\""
                    )
                    .as_bytes()
            )
            .is_err()
        );
        for invalid in [
            paired.replace("phase1.v1alpha2", "phase1.v1alpha1"),
            paired.replace("lab_only\":true", "lab_only\":false"),
            paired.replace("\"front\"", "\"auto\""),
            paired.replace("lab-1", ""),
            paired.replace("lab-1", &"x".repeat(33)),
            paired.replace("lab-1", "contains space"),
            paired.replace("\"front\"", "\"front\",\"role\":\"back\""),
            VALID.replace("phase1.v1alpha1", "phase1.v1alpha2"),
        ] {
            assert!(Config::parse(invalid.as_bytes()).is_err());
        }
    }
}
