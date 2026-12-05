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
    /// Phase 2 compiler rehearsal. The complete pair denies every request.
    CompileOnly,
    /// Apply compiled JSON removals on the explicitly protected HTTP directions.
    JsonRemoval,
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
    #[cfg(all(feature = "lab-fixed-body", any(target_arch = "wasm32", test)))]
    #[serde(skip)]
    pub(crate) fixed_body: Option<crate::fixed_body::FixedBody>,
    /// Immutable validated policy snapshot for the compiler rehearsal.
    #[serde(default, deserialize_with = "compile_policy")]
    pub policy: Option<std::rc::Rc<veilguard_policy::Policy>>,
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

fn compile_policy<'de, D: serde::Deserializer<'de>>(
    deserializer: D,
) -> Result<Option<std::rc::Rc<veilguard_policy::Policy>>, D::Error> {
    let raw = <&serde_json::value::RawValue>::deserialize(deserializer)?;
    let policy = veilguard_policy::Policy::compile(raw.get().as_bytes())
        .map_err(|_| serde::de::Error::custom("invalid policy"))?;
    Ok(Some(std::rc::Rc::new(policy)))
}

const fn require_identity() -> bool {
    true
}

/// An intentionally payload-free configuration error.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct InvalidConfig;

impl Config {
    /// Local exact-fixture diagnostic that exposes headers before body verification.
    #[cfg(feature = "lab-header-control")]
    pub(crate) fn early_headers(&self) -> bool {
        self.schema_version == "phase2.early-headers-8k-lab"
    }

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
        let valid_pair = paired
            && config.acknowledge_lab_only
            && config.pair.as_ref().is_some_and(PairConfig::valid);
        #[cfg(all(feature = "lab-fixed-body", any(target_arch = "wasm32", test)))]
        let mut config = config;
        let schema = config.schema_version.as_str();
        #[cfg(all(feature = "lab-fixed-body", any(target_arch = "wasm32", test)))]
        let schema = if schema == "phase2.fixed-8k-lab"
            || (cfg!(feature = "lab-header-control") && schema == "phase2.early-headers-8k-lab")
        {
            if config.mode != Mode::JsonRemoval || config.direction != Direction::Both {
                return Err(InvalidConfig);
            }
            config.fixed_body = Some(crate::fixed_body::FixedBody::prepare(
                config.policy.as_deref().ok_or(InvalidConfig)?,
            )?);
            "phase2.removal-alpha1"
        } else {
            schema
        };
        let schema_valid = match (schema, config.mode) {
            ("phase1.v1alpha1", Mode::Deny | Mode::SyntheticProbe) => {
                config.pair.is_none() && config.policy.is_none()
            }
            ("phase1.v1alpha2", Mode::Deny | Mode::SyntheticProbe) => {
                valid_pair && config.policy.is_none()
            }
            #[cfg(feature = "replacement-probe")]
            ("phase2.replacement-probe", Mode::ReplacementProbe) => {
                valid_pair && config.policy.is_none()
            }
            ("phase2.compiler-alpha1", Mode::CompileOnly)
            | ("phase2.removal-alpha1", Mode::JsonRemoval) => {
                valid_pair
                    && config.require_peer_identity
                    && config.policy.as_ref().is_some_and(|policy| {
                        if policy.limits().max_body_bytes != config.max_body_bytes {
                            return false;
                        }
                        match config.mode {
                            Mode::CompileOnly => config.direction == Direction::Both,
                            _ => {
                                policy.has_direction(veilguard_policy::Direction::Request)
                                    == (config.direction != Direction::Response)
                                    && policy.has_direction(veilguard_policy::Direction::Response)
                                        == (config.direction != Direction::Request)
                            }
                        }
                    })
                    && serde_json::from_slice::<serde_json::Value>(bytes)
                        .is_ok_and(|v| v["pair"].is_object())
            }
            _ => false,
        };
        let fault_supported = match config.lab_fault.as_deref() {
            None => true,
            Some("trap_on_request" | "exhaust_memory_on_request") => {
                !matches!(config.mode, Mode::CompileOnly | Mode::JsonRemoval)
            }
            #[cfg(feature = "lab-wakeup")]
            Some("early_wakeup_only") => config.mode == Mode::JsonRemoval,
            Some("withhold_replacement" | "expire_after_replacement") => match config.mode {
                Mode::JsonRemoval => true,
                #[cfg(feature = "replacement-probe")]
                Mode::ReplacementProbe => true,
                _ => false,
            },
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
    fn compile_only_requires_a_valid_paired_identity_and_policy_contract() {
        let policy: serde_json::Value =
            serde_json::from_str(include_str!("../../../examples/phase2/policy.json")).unwrap();
        let sample = serde_json::json!({
            "schema_version": "phase2.compiler-alpha1",
            "mode": "compile_only",
            "direction": "both",
            "pair": {"role": "front", "revision": "rev-1"},
            "max_body_bytes": 4096,
            "max_active_streams": 8,
            "buffer_timeout_ms": 1000,
            "acknowledge_lab_only": true,
            "policy": policy,
        });
        let validate = |doc: &serde_json::Value, paired| {
            Config::parse_with_features(&serde_json::to_vec(doc).unwrap(), paired, true).is_ok()
        };
        assert!(validate(&sample, true));
        assert!(!validate(&sample, false));
        for (key, value) in [
            ("schema_version", serde_json::json!("phase1.v1alpha2")),
            ("mode", serde_json::json!("synthetic_probe")),
            ("direction", serde_json::json!("response")),
            ("max_body_bytes", serde_json::json!(512)),
            ("require_peer_identity", serde_json::json!(false)),
            ("acknowledge_lab_only", serde_json::json!(false)),
            ("lab_fault", serde_json::json!("trap_on_request")),
            ("pair", serde_json::json!(["front", "rev-1"])),
            ("policy", serde_json::Value::Null),
        ] {
            let mut changed = sample.clone();
            changed[key] = value;
            assert!(!validate(&changed, true));
        }
        let mut removal = sample.clone();
        removal["schema_version"] = "phase2.removal-alpha1".into();
        removal["mode"] = "json_removal".into();
        assert!(!validate(&removal, true)); // response-only policy under a both-directions profile
        removal["direction"] = "response".into();
        assert!(validate(&removal, true));
        assert!(!validate(&removal, false));
        for fault in ["withhold_replacement", "expire_after_replacement"] {
            removal["lab_fault"] = fault.into();
            let bytes = serde_json::to_vec(&removal).unwrap();
            assert!(validate(&removal, true));
            assert!(Config::parse_with_features(&bytes, true, false).is_err());
            #[cfg(not(target_arch = "wasm32"))]
            assert!(Config::parse_for_review(&bytes).is_err());
        }
        removal.as_object_mut().unwrap().remove("lab_fault");
        removal["require_peer_identity"] = false.into();
        assert!(!validate(&removal, true));
        let mut missing = sample;
        missing.as_object_mut().unwrap().remove("policy");
        assert!(!validate(&missing, true));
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
