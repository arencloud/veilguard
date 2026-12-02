//! Acceptance at the native body boundary using synthetic values only.
use serde_json::json;
use veilguard_policy::{Direction, Policy, Rejected};
const EXAMPLE: &[u8] = include_bytes!("../../../examples/phase2/policy.json");

fn configured(pointers: &[&str], bytes: usize, depth: usize, findings: usize) -> Policy {
    let mut doc: serde_json::Value = serde_json::from_slice(EXAMPLE).unwrap();
    doc["routes"][0]["remove_json_pointers"] = json!(pointers);
    doc["limits"] = json!({"max_body_bytes":bytes,"max_json_depth":depth,"max_findings":findings});
    Policy::compile(&serde_json::to_vec(&doc).unwrap()).unwrap()
}
fn run(policy: &Policy, bytes: &[u8]) -> Result<Vec<u8>, Rejected> {
    policy.redact("/demo?x", Direction::Response, "application/json", bytes)
}

#[test]
fn edits_original_indices_escaped_keys_and_preserves_every_retained_token() {
    let policy = configured(
        &["/a~1b/~0", "/items/1", "/items/3", "/items/10", "/"],
        4096,
        8,
        8,
    );
    let input = br#" { "a\/b":{"\u007e":"hidden","keep":null},"items":[0,1,-0,3,4,5,6,7,8,9,10,11],"":"x","v":[true,false,"\ud83c\udf31",1.00000000000000000001,1e+99999,18446744073709551617] } "#;
    assert_eq!(run(&policy,input).unwrap(), br#"{"a\/b":{"keep":null},"items":[0,-0,4,5,6,7,8,9,11],"v":[true,false,"\ud83c\udf31",1.00000000000000000001,1e+99999,18446744073709551617]}"#);
}

#[test]
fn rejects_ambiguity_even_in_removed_subtrees() {
    let policy = configured(&["/x"], 4096, 8, 1);
    for input in [
        br#"{"x":0,"\u0078":1}"#.as_slice(),
        br#"{"x":{"a":1,"\u0061":2}}"#,
        br#"{"x":true,"other":[{"a":1,"a":2}]}"#,
        br#"{"x":"\ud800"}"#,
        b"{\"x\":\"\xff\"}",
        br#"{"x":1} []"#,
        br#"{"x":1,}"#,
        br#"{"x":[1,]}"#,
        br#"{"x":01}"#,
        br#"{"x":1e}"#,
        br#"{"x":.2}"#,
        b"{\x0b\"x\":0}",
        b"{}",
    ] {
        assert_eq!(run(&policy, input), Err(Rejected));
    }
    for selector in ["/x/00", "/x/-", "/x/2", "/x/0/missing"] {
        assert!(run(&configured(&[selector], 128, 4, 1), br#"{"x":[1,2]}"#).is_err());
    }
}

#[test]
fn enforces_byte_depth_finding_node_and_work_budgets() {
    let input = br#"{"x":[true],"y":false}"#;
    assert_eq!(
        run(&configured(&["/x", "/y"], input.len(), 2, 2), input).unwrap(),
        b"{}"
    );
    for (bytes, depth, findings) in [
        (input.len() - 1, 2, 2),
        (input.len(), 1, 2),
        (input.len(), 2, 1),
    ] {
        assert!(run(&configured(&["/x", "/y"], bytes, depth, findings), input).is_err());
    }
    let policy = configured(&["/x"], 65536, 2, 1);
    for (count, ok) in [(4094, true), (4095, false)] {
        let input = format!("{{\"x\":[{}]}}", vec!["0"; count].join(","));
        assert_eq!(run(&policy, input.as_bytes()).is_ok(), ok);
    }
    let keys: Vec<_> = (0..16)
        .map(|i| format!("long-synthetic-field-{i}"))
        .collect();
    let pointers: Vec<_> = keys.iter().map(|k| format!("/{k}")).collect();
    let rules: Vec<_> = pointers.iter().map(String::as_str).collect();
    let policy = configured(&rules, 65536, 1, 16);
    let mut object = serde_json::Map::new();
    for key in keys {
        object.insert(key, json!(0));
    }
    assert!(run(&policy, &serde_json::to_vec(&object).unwrap()).is_ok());
    for i in 0..500 {
        object.insert(format!("long-synthetic-extra-{i}"), json!(0));
    }
    assert!(run(&policy, &serde_json::to_vec(&object).unwrap()).is_err());
}
