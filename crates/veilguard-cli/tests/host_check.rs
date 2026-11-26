//! Public CLI contract: bounded input, useful exit codes, and no input disclosure.

use std::io::Write;
use std::process::{Command, Output, Stdio};

const INPUT: &str = include_str!("../../../tests/host/fixtures/host-contract.json");
const PRIVATE_MARKER: &str = "SYNTHETIC_PRIVATE_CONFIGURATION_VALUE";

fn run(bytes: &[u8]) -> Output {
    let mut child = Command::new(env!("CARGO_BIN_EXE_veilguard"))
        .arg("host-check")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child.stdin.take().unwrap().write_all(bytes).unwrap();
    child.wait_with_output().unwrap()
}

#[test]
fn reports_only_fixed_checks_with_distinct_compatibility_exit_code() {
    let input = INPUT.replace("synthetic-veilguard", PRIVATE_MARKER);
    for (input, code) in [
        (input.clone(), 0),
        (input.replace("iteration\": true", "iteration\": false"), 3),
    ] {
        let output = run(input.as_bytes());
        assert_eq!(output.status.code(), Some(code));
        assert!(output.stderr.is_empty());
        let report: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
        assert_eq!(report.as_object().unwrap().len(), 5);
        assert_eq!(report["deployment_certified"], false);
        assert_eq!(report["identity_verified"], false);
        assert!(
            !String::from_utf8(output.stdout)
                .unwrap()
                .contains(PRIVATE_MARKER)
        );
    }
}

#[test]
fn malformed_or_oversized_input_has_a_generic_error_without_echo() {
    for bytes in [PRIVATE_MARKER.as_bytes().to_vec(), vec![b'x'; 65537]] {
        let output = run(&bytes);
        assert_eq!(output.status.code(), Some(2));
        assert!(output.stdout.is_empty());
        let message = String::from_utf8(output.stderr).unwrap();
        assert!(message.contains("no input was printed"));
        assert!(!message.contains(PRIVATE_MARKER));
    }
}
