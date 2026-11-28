//! Exercise policy-check as a bounded, input-private CLI.
use std::{
    io::Write,
    process::{Command, Stdio},
};

#[test]
fn policy_check_uses_only_fixed_diagnostics() {
    let example = include_str!("../../../examples/phase2/policy.json");
    for (input, success) in [
        (example.to_string(), true),
        (example.replace("v1alpha1", "PRIVATE-TEST-CANARY"), false),
        (
            example.replace(
                "\"default_action\":",
                "\"default_action\":\"PRIVATE-TEST-CANARY\",\"default_action\":",
            ),
            false,
        ),
        (" ".repeat(4097), false),
    ] {
        let mut child = Command::new(env!("CARGO_BIN_EXE_veilguard"))
            .arg("policy-check")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        child
            .stdin
            .take()
            .unwrap()
            .write_all(input.as_bytes())
            .unwrap();
        let result = child.wait_with_output().unwrap();
        if success {
            assert!(result.status.success());
            assert_eq!(result.stdout, b"Policy compiled.\n");
            assert!(result.stderr.is_empty());
        } else {
            assert_eq!(result.status.code(), Some(2));
            assert_eq!(result.stderr, b"Policy rejected.\n");
            assert!(result.stdout.is_empty());
        }
    }
}
