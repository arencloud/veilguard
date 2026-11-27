//! Private TLS configuration must never appear in CLI output, including errors.
use std::{
    io::Write,
    process::{Command, Stdio},
};

#[test]
fn bounded_input_and_fixed_diagnostics() {
    for (expected, input) in [
        (2, br#"{"transport_socket":{"name":"SYNTHETIC_PRIVATE_IDENTITY"}}"#.to_vec()),
        (2, vec![b' '; 65537]),
        (0, br#"{"transport_socket":{"name":"tls","typed_config":{"@type":"type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.DownstreamTlsContext","require_client_certificate":true,"common_tls_context":{"validation_context":{"trusted_ca":{"filename":"/SYNTHETIC_PRIVATE_IDENTITY/ca.pem"}}}}}}"#.to_vec()),
    ] {
        let mut child = Command::new(env!("CARGO_BIN_EXE_veilguard"))
            .arg("tls-check").stdin(Stdio::piped()).stdout(Stdio::piped())
            .stderr(Stdio::piped()).spawn().unwrap();
        let _ = child.stdin.take().unwrap().write_all(&input);
        let output = child.wait_with_output().unwrap();
        assert!(!String::from_utf8_lossy(&output.stdout).contains("SYNTHETIC_PRIVATE_IDENTITY"));
        assert!(!String::from_utf8_lossy(&output.stderr).contains("SYNTHETIC_PRIVATE_IDENTITY"));
        assert_eq!(output.status.code(), Some(expected));
        if output.status.success() {
            let report: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
            assert_eq!(report["deployment_certified"], false);
            assert_eq!(report["live_identity_verified"], false);
        }
    }
}
