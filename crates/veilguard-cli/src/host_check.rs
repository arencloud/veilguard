//! Inspect the host-side contract without printing private configuration.

use serde::Deserialize;
use std::io::Read;
use std::process::ExitCode;

const MAX_BYTES: usize = 65536;
const HTTP_WASM: &str = "type.googleapis.com/envoy.extensions.filters.http.wasm.v3.Wasm";

// Unknown host fields are deliberately ignored; this is not a complete Envoy
// schema validator. Serde rejects duplicate fields that affect these checks.
#[derive(Deserialize)]
struct HttpWasm {
    #[serde(rename = "@type")]
    type_url: String,
    config: Plugin,
}

#[derive(Deserialize)]
struct Plugin {
    allow_on_headers_stop_iteration: Option<bool>,
    fail_open: Option<bool>,
    failure_policy: Option<FailurePolicy>,
    vm_config: Vm,
}

#[derive(Deserialize)]
enum FailurePolicy {
    #[serde(rename = "FAIL_CLOSED")]
    Closed,
    #[serde(rename = "FAIL_OPEN")]
    Open,
    #[serde(rename = "FAIL_RELOAD")]
    Reload,
}

#[derive(Deserialize)]
struct Vm {
    runtime: String,
    code: Option<Code>,
}

// Model protobuf oneofs as externally tagged enums: two source variants or
// duplicate source keys are ambiguous and must not receive a passing report.
#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum Code {
    Local(LocalCode),
    Remote(serde::de::IgnoredAny),
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum LocalCode {
    Filename(String),
    InlineBytes(serde::de::IgnoredAny),
    InlineString(serde::de::IgnoredAny),
    EnvironmentVariable(serde::de::IgnoredAny),
}

#[derive(Debug, PartialEq, Eq)]
pub(crate) struct Checks {
    buffering: bool,
    pub(crate) fail_closed: bool,
    pub(crate) v8_runtime_selected: bool,
    pub(crate) local_file_code: bool,
}

impl Checks {
    fn passed(&self) -> bool {
        self.buffering && self.fail_closed && self.v8_runtime_selected && self.local_file_code
    }
}

pub(crate) fn inspect(bytes: &[u8]) -> Result<Checks, ()> {
    if bytes.len() > MAX_BYTES {
        return Err(());
    }
    let host: HttpWasm = serde_json::from_slice(bytes).map_err(|_| ())?;
    if host.type_url != HTTP_WASM {
        return Err(());
    }
    Ok(Checks {
        buffering: host.config.allow_on_headers_stop_iteration == Some(true),
        // Conservatively reject contradictory legacy/new failure settings too.
        fail_closed: host.config.fail_open != Some(true)
            && matches!(
                host.config.failure_policy,
                None | Some(FailurePolicy::Closed)
            ),
        v8_runtime_selected: host.config.vm_config.runtime == "envoy.wasm.runtime.v8",
        // Istio's agent resolves OCI artifacts to local files. Direct remote
        // ECDS loading is outside this profile, even if fail-closed is selected.
        // This checks configuration shape only; it does not read or attest a file.
        local_file_code: matches!(
            host.config.vm_config.code,
            Some(Code::Local(LocalCode::Filename(ref filename)))
                if filename.starts_with('/') && filename.len() > 1
                    && !filename.chars().any(char::is_control)
        ),
    })
}

pub(crate) fn run(input: impl Read) -> ExitCode {
    let mut bytes = Vec::new();
    if input
        .take((MAX_BYTES + 1) as u64)
        .read_to_end(&mut bytes)
        .is_err()
    {
        eprintln!("Host check input unreadable; no input was printed.");
        return ExitCode::from(2);
    }
    let Ok(checks) = inspect(&bytes) else {
        eprintln!(
            "Expected one HTTP Wasm typed_config JSON, at most 64 KiB; no input was printed."
        );
        return ExitCode::from(2);
    };
    println!(
        "{{\"buffering_option_enabled\":{},\"failure_policy_closed\":{},\"v8_runtime_selected\":{},\"local_file_code_configured\":{},\"identity_verified\":false,\"deployment_certified\":false}}",
        checks.buffering, checks.fail_closed, checks.v8_runtime_selected, checks.local_file_code
    );
    if checks.passed() {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(3)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const GOOD: &str = include_str!("../../../tests/host/fixtures/host-contract.json");

    fn compact_good() -> String {
        serde_json::to_string(&serde_json::from_str::<serde_json::Value>(GOOD).unwrap()).unwrap()
    }

    #[test]
    fn distinguishes_host_capability_from_application_json() {
        assert!(inspect(GOOD.as_bytes()).unwrap().passed());
        let app_only = compact_good().replace(
            "\"allow_on_headers_stop_iteration\":true,",
            "\"configuration\":{\"value\":\"{\\\"allow_on_headers_stop_iteration\\\":true}\"},",
        );
        assert!(!inspect(app_only.as_bytes()).unwrap().buffering);
    }

    #[test]
    fn rejects_missing_or_disabled_options_and_unsafe_failure_modes() {
        let good = compact_good();
        for input in [
            good.replace("iteration\":true", "iteration\":false"),
            good.replace("\"allow_on_headers_stop_iteration\":true,", ""),
            good.replace("\"failure_policy\":\"FAIL_CLOSED\"", "\"fail_open\":true"),
            good.replace("FAIL_CLOSED", "FAIL_OPEN"),
            good.replace("FAIL_CLOSED", "FAIL_RELOAD"),
            good.replace("runtime.v8", "runtime.null"),
        ] {
            assert!(!inspect(input.as_bytes()).unwrap().passed());
        }
    }

    #[test]
    fn rejects_ambiguous_or_unrecognized_contracts_without_input_errors() {
        let good = compact_good();
        for input in [
            good.replace(
                "\"failure_policy\":\"FAIL_CLOSED\"",
                "\"fail_open\":false,\"fail_open\":true",
            ),
            good.replace("FAIL_CLOSED", "FUTURE_VALUE"),
            good.replace("http.wasm", "network.wasm"),
            format!("{GOOD}{GOOD}"),
            "private configuration text".to_owned(),
        ] {
            assert_eq!(inspect(input.as_bytes()), Err(()));
        }
        assert_eq!(inspect(&vec![b' '; MAX_BYTES + 1]), Err(()));
    }

    #[test]
    fn requires_unambiguous_local_file_code_without_echoing_source() {
        let good = compact_good();
        let source = r#"{"local":{"filename":"/lab/module.wasm"}}"#;
        for replacement in [
            "null",
            r#"{"remote":{"http_uri":{"uri":"https://example.invalid/module.wasm"}}}"#,
            r#"{"local":{"inline_bytes":"AA=="}}"#,
            r#"{"local":{"inline_string":"synthetic"}}"#,
            r#"{"local":{"environment_variable":"SYNTHETIC_MODULE"}}"#,
            r#"{"local":{"filename":""}}"#,
            r#"{"local":{"filename":"module.wasm"}}"#,
            r#"{"local":{"filename":"/"}}"#,
            r#"{"local":{"filename":"/lab/\nmodule.wasm"}}"#,
        ] {
            let checks = inspect(good.replace(source, replacement).as_bytes()).unwrap();
            assert!(!checks.local_file_code && !checks.passed());
        }
        for replacement in [
            r#"{"local":{"filename":"/lab/module.wasm"},"remote":{}}"#,
            r#"{"local":{"filename":"/lab/module.wasm","inline_string":"synthetic"}}"#,
            r#"{"local":{"filename":"/lab/a.wasm","filename":"/lab/b.wasm"}}"#,
            r#"{"local":{"filename":"/lab/a.wasm"},"local":{"filename":"/lab/b.wasm"}}"#,
        ] {
            assert_eq!(
                inspect(good.replace(source, replacement).as_bytes()),
                Err(())
            );
        }
    }
}
