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

#[test]
fn simulation_reports_only_the_decision() {
    let policy: serde_json::Value =
        serde_json::from_str(include_str!("../../../examples/phase2/policy.json")).unwrap();
    let mut case = serde_json::json!({"policy":policy,"target":"/demo","direction":"response","content_type":"application/json","body":""});
    for (body, code, out, err) in [
        (
            r#"{"customer":{"email":"SYNTHETIC-CANARY"},"retained":"SYNTHETIC-CANARY"}"#,
            0,
            "Redact.\n",
            "",
        ),
        (
            r#"{"customer":{"email":"SYNTHETIC-CANARY","email":42}}"#,
            3,
            "Block.\n",
            "",
        ),
        ("SYNTHETIC-CANARY", 3, "Block.\n", ""),
        ("", 2, "", "Simulation input rejected.\n"),
    ] {
        case["body"] = body.into();
        if body.is_empty() {
            case["policy"]["mode"] = "SYNTHETIC-CANARY".into();
        }
        let mut child = Command::new(env!("CARGO_BIN_EXE_veilguard"))
            .arg("simulate")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        child
            .stdin
            .take()
            .unwrap()
            .write_all(case.to_string().as_bytes())
            .unwrap();
        let result = child.wait_with_output().unwrap();
        assert_eq!(result.status.code(), Some(code));
        assert_eq!(result.stdout, out.as_bytes());
        assert_eq!(result.stderr, err.as_bytes());
    }
}

#[test]
fn event_simulation_keeps_invalid_configuration_out_of_the_event_stream() {
    let mut child = Command::new(env!("CARGO_BIN_EXE_veilguard"))
        .args(["simulate", "--event"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(br#"{"policy":"SYNTHETIC-CANARY"}"#)
        .unwrap();
    let result = child.wait_with_output().unwrap();
    assert_eq!(result.status.code(), Some(2));
    assert!(result.stdout.is_empty());
    assert_eq!(result.stderr, b"Simulation input rejected.\n");
}
