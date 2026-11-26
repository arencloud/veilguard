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
}

#[derive(Debug, PartialEq, Eq)]
struct Checks {
    buffering: bool,
    fail_closed: bool,
    v8_runtime_selected: bool,
}

impl Checks {
    fn passed(&self) -> bool {
        self.buffering && self.fail_closed && self.v8_runtime_selected
    }
}

fn inspect(bytes: &[u8]) -> Result<Checks, ()> {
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
        "{{\"buffering_option_enabled\":{},\"failure_policy_closed\":{},\"v8_runtime_selected\":{},\"identity_verified\":false,\"deployment_certified\":false}}",
        checks.buffering, checks.fail_closed, checks.v8_runtime_selected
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

    const GOOD: &str = r#"{"@type":"type.googleapis.com/envoy.extensions.filters.http.wasm.v3.Wasm","config":{"allow_on_headers_stop_iteration":true,"fail_open":false,"vm_config":{"runtime":"envoy.wasm.runtime.v8"}}}"#;

    #[test]
    fn distinguishes_host_capability_from_application_json() {
        assert!(inspect(GOOD.as_bytes()).unwrap().passed());
        let app_only = GOOD.replace(
            "\"allow_on_headers_stop_iteration\":true,",
            "\"configuration\":{\"value\":\"{\\\"allow_on_headers_stop_iteration\\\":true}\"},",
        );
        assert!(!inspect(app_only.as_bytes()).unwrap().buffering);
    }

    #[test]
    fn rejects_missing_or_disabled_options_and_unsafe_failure_modes() {
        for input in [
            GOOD.replace("iteration\":true", "iteration\":false"),
            GOOD.replace("\"allow_on_headers_stop_iteration\":true,", ""),
            GOOD.replace("\"fail_open\":false", "\"fail_open\":true"),
            GOOD.replace("\"fail_open\":false", "\"failure_policy\":\"FAIL_OPEN\""),
            GOOD.replace("\"fail_open\":false", "\"failure_policy\":\"FAIL_RELOAD\""),
            GOOD.replace("runtime.v8", "runtime.null"),
        ] {
            assert!(!inspect(input.as_bytes()).unwrap().passed());
        }
    }

    #[test]
    fn rejects_ambiguous_or_unrecognized_contracts_without_input_errors() {
        for input in [
            GOOD.replace(
                "\"fail_open\":false",
                "\"fail_open\":false,\"fail_open\":true",
            ),
            GOOD.replace("\"fail_open\":false", "\"failure_policy\":\"FUTURE_VALUE\""),
            GOOD.replace("http.wasm", "network.wasm"),
            format!("{GOOD}{GOOD}"),
            "private configuration text".to_owned(),
        ] {
            assert_eq!(inspect(input.as_bytes()), Err(()));
        }
        assert_eq!(inspect(&vec![b' '; MAX_BYTES + 1]), Err(()));
    }
}
