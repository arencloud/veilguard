//! Review an explicitly selected downstream TLS context without echoing it.
//!
//! This is configuration preflight, not live authentication or path coverage.
use serde::Deserialize;
use std::{io::Read, process::ExitCode};

const MAX_BYTES: usize = 65536;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Input {
    transport_socket: Socket,
    /// Resolved active SDS validation secret, when the context uses SDS.
    validation_secret: Option<Secret>,
}

#[derive(Deserialize)]
struct Socket {
    name: String,
    typed_config: Tls,
}

#[derive(Deserialize)]
struct Tls {
    #[serde(rename = "@type")]
    type_url: String,
    require_client_certificate: Option<bool>,
    common_tls_context: Common,
}

#[derive(Deserialize)]
struct Common {
    custom_handshaker: Option<serde::de::IgnoredAny>,
    validation_context: Option<Validation>,
    validation_context_sds_secret_config: Option<Sds>,
    combined_validation_context: Option<Combined>,
}

#[derive(Deserialize)]
struct Sds {
    name: String,
}

#[derive(Deserialize)]
struct Combined {
    default_validation_context: Validation,
    validation_context_sds_secret_config: Sds,
}

#[derive(Deserialize)]
struct Secret {
    name: String,
    validation_context: Validation,
}

// Security-sensitive validation fields are modeled explicitly. Unknown fields
// require review rather than silently accepting a new validation mechanism.
#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields)]
struct Validation {
    trusted_ca: Option<Source>,
    #[serde(default)]
    allow_expired_certificate: bool,
    trust_chain_verification: Option<String>,
    custom_validator_config: Option<serde::de::IgnoredAny>,
    #[serde(default)]
    verify_certificate_spki: Vec<String>,
    #[serde(default)]
    verify_certificate_hash: Vec<String>,
    match_subject_alt_names: Option<serde::de::IgnoredAny>,
    match_typed_subject_alt_names: Option<serde::de::IgnoredAny>,
    crl: Option<serde::de::IgnoredAny>,
    only_verify_leaf_cert_crl: Option<bool>,
    require_signed_certificate_timestamp: Option<bool>,
    max_verify_depth: Option<u32>,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum Source {
    Filename(String),
    InlineBytes(String),
    InlineString(String),
    EnvironmentVariable(String),
}

impl Validation {
    fn safe(&self) -> bool {
        // Read optional constraints to make their intentional acceptance clear.
        let _ = (
            &self.match_subject_alt_names,
            &self.match_typed_subject_alt_names,
            &self.crl,
            self.only_verify_leaf_cert_crl,
            self.require_signed_certificate_timestamp,
            self.max_verify_depth,
        );
        !self.allow_expired_certificate
            && self.trust_chain_verification.as_deref().is_none_or(|v| v == "VERIFY_TRUST_CHAIN")
            && self.custom_validator_config.is_none()
            // Pins can have OR semantics with chain validation. The first profile
            // requires ordinary CA validation without alternate pin-only trust.
            && self.verify_certificate_spki.is_empty()
            && self.verify_certificate_hash.is_empty()
    }

    fn has_ca(&self) -> bool {
        match &self.trusted_ca {
            Some(Source::Filename(s)) => {
                s.starts_with('/') && s.len() > 1 && !s.chars().any(char::is_control)
            }
            Some(Source::InlineString(s)) => {
                s.starts_with("-----BEGIN CERTIFICATE-----")
                    && s.contains("-----END CERTIFICATE-----")
            }
            Some(Source::InlineBytes(s)) => {
                !s.is_empty()
                    && s.bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b"+/=".contains(&b))
            }
            Some(Source::EnvironmentVariable(s)) => {
                let _ = s;
                false
            }
            None => false,
        }
    }
}

#[derive(Debug)]
struct Checks {
    tls: bool,
    required: bool,
    chain: bool,
    ca: bool,
}

impl Checks {
    fn passed(&self) -> bool {
        self.tls && self.required && self.chain && self.ca
    }
}

fn inspect(bytes: &[u8]) -> Result<Checks, ()> {
    if bytes.len() > MAX_BYTES {
        return Err(());
    }
    let input: Input = serde_json::from_slice(bytes).map_err(|_| ())?;
    let tls = input.transport_socket.typed_config;
    let common = tls.common_tls_context;
    let count = usize::from(common.validation_context.is_some())
        + usize::from(common.validation_context_sds_secret_config.is_some())
        + usize::from(common.combined_validation_context.is_some());
    if count > 1 {
        return Err(());
    }
    let mut chain = false;
    let mut ca = false;
    if let Some(v) = common.validation_context {
        if input.validation_secret.is_some() {
            return Err(());
        }
        chain = v.safe();
        ca = v.has_ca();
    } else {
        let (sds, defaults) = if let Some(c) = common.combined_validation_context {
            (
                Some(c.validation_context_sds_secret_config),
                c.default_validation_context,
            )
        } else {
            (
                common.validation_context_sds_secret_config,
                Validation::default(),
            )
        };
        if let (Some(sds), Some(secret)) = (sds, input.validation_secret)
            && !sds.name.is_empty()
            && sds.name == secret.name
        {
            chain = defaults.safe() && secret.validation_context.safe();
            ca = defaults.has_ca() || secret.validation_context.has_ca();
        }
    }
    Ok(Checks {
        tls: matches!(
            input.transport_socket.name.as_str(),
            "envoy.transport_sockets.tls" | "tls"
        ) && tls.type_url
            == "type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.DownstreamTlsContext",
        required: tls.require_client_certificate == Some(true),
        chain: chain && common.custom_handshaker.is_none(),
        ca,
    })
}

pub(crate) fn run(input: impl Read) -> ExitCode {
    let mut bytes = Vec::new();
    if input
        .take((MAX_BYTES + 1) as u64)
        .read_to_end(&mut bytes)
        .is_err()
    {
        eprintln!("TLS check input unreadable; no input was printed.");
        return ExitCode::from(2);
    }
    let Ok(c) = inspect(&bytes) else {
        eprintln!(
            "Expected a selected TLS socket and optional active validation secret, at most 64 KiB; no input was printed."
        );
        return ExitCode::from(2);
    };
    println!(
        "{{\"downstream_tls\":{},\"client_certificate_required\":{},\"chain_validation_required\":{},\"ca_source_configured\":{},\"live_identity_verified\":false,\"path_coverage_verified\":false,\"deployment_certified\":false}}",
        c.tls, c.required, c.chain, c.ca
    );
    if c.passed() {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(3)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const GOOD: &str = r#"{"transport_socket":{"name":"envoy.transport_sockets.tls","typed_config":{"@type":"type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.DownstreamTlsContext","require_client_certificate":true,"common_tls_context":{"validation_context":{"trusted_ca":{"filename":"/synthetic/ca.pem"}}}}}}"#;

    #[test]
    fn requires_certificate_validation_and_explicit_trust() {
        assert!(inspect(GOOD.as_bytes()).unwrap().passed());
        for bad in [
            GOOD.replace("certificate\":true", "certificate\":false"),
            GOOD.replace(
                "\"trusted_ca\":",
                "\"allow_expired_certificate\":true,\"trusted_ca\":",
            ),
            GOOD.replace(
                "\"trusted_ca\":",
                "\"trust_chain_verification\":\"ACCEPT_UNTRUSTED\",\"trusted_ca\":",
            ),
            GOOD.replace(
                "\"trusted_ca\":",
                "\"custom_validator_config\":{},\"trusted_ca\":",
            ),
            GOOD.replace(
                "\"trusted_ca\":",
                "\"verify_certificate_hash\":[\"synthetic\"],\"trusted_ca\":",
            ),
            GOOD.replace("/synthetic/ca.pem", "relative"),
            GOOD.replace(
                "\"common_tls_context\":{",
                "\"common_tls_context\":{\"custom_handshaker\":{},",
            ),
        ] {
            assert!(!inspect(bad.as_bytes()).unwrap().passed());
        }
        assert!(
            inspect(
                GOOD.replace(
                    "certificate\":true",
                    "certificate\":true,\"require_client_certificate\":false"
                )
                .as_bytes()
            )
            .is_err()
        );
        assert!(
            inspect(
                GOOD.replace(
                    "\"trusted_ca\":",
                    "\"unknown_validation_option\":true,\"trusted_ca\":"
                )
                .as_bytes()
            )
            .is_err()
        );
    }

    #[test]
    fn resolves_only_matching_active_validation_secret() {
        let mut doc: serde_json::Value = serde_json::from_str(GOOD).unwrap();
        doc["transport_socket"]["typed_config"]["common_tls_context"] = serde_json::json!({"combined_validation_context":{"default_validation_context":{},"validation_context_sds_secret_config":{"name":"synthetic-root"}}});
        assert!(
            !inspect(&serde_json::to_vec(&doc).unwrap())
                .unwrap()
                .passed()
        );
        doc["validation_secret"] = serde_json::json!({"name":"synthetic-root","validation_context":{"trusted_ca":{"filename":"/synthetic/ca.pem"}}});
        assert!(
            inspect(&serde_json::to_vec(&doc).unwrap())
                .unwrap()
                .passed()
        );
        doc["validation_secret"]["name"] = "different".into();
        assert!(
            !inspect(&serde_json::to_vec(&doc).unwrap())
                .unwrap()
                .passed()
        );
    }
}
