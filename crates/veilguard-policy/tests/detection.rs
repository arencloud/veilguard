//! Shared synthetic corpus and compatibility gates for block-before-removal.
use serde::Deserialize;
use serde_json::{Value, json};
use veilguard_policy::{BlockReason, Direction, Policy};

const POLICY: &[u8] = include_bytes!("../../../examples/phase2/block-policy.json");
const LEGACY: &[u8] = include_bytes!("../../../examples/phase2/policy.json");

#[derive(Deserialize)]
struct Case {
    body: String,
    block: bool,
    marker_label: Option<String>,
}

#[test]
fn original_values_and_names_decide_release() {
    let policy = Policy::compile(POLICY).unwrap();
    let cases: Vec<Case> =
        serde_json::from_slice(include_bytes!("../../../tests/host/detector-cases.json")).unwrap();
    for case in cases {
        let body = if let Some(label) = case.marker_label {
            let dashes = "-".repeat(5);
            let boundary = format!(
                "{dashes}BEGIN {}{dashes}",
                label.replace(" KEY", r"\u0020KEY")
            );
            case.body.replace("{opening_boundary}", &boundary)
        } else {
            case.body
        };
        let out = policy.redact(
            "/demo",
            Direction::Response,
            "application/json",
            body.as_bytes(),
        );
        if case.block {
            assert!(out.is_err());
        } else {
            assert_eq!(
                out.unwrap(),
                br#"{"customer":{"name":"Example"},"count":2}"#
            );
        }
    }
}

#[test]
fn email_after_long_padding_still_blocks_a_removed_field() {
    let policy = Policy::compile(POLICY).unwrap();
    let padding = "x".repeat(2048);
    let input = format!(r#"{{"customer":{{"email":"{padding} user\u0040example.invalid"}}}}"#);
    assert_eq!(
        policy.evaluate(
            "/demo",
            Direction::Response,
            "application/json",
            input.as_bytes()
        ),
        Err(veilguard_policy::BlockReason::DetectorMatch)
    );
}

#[test]
fn mixed_string_representations_preserve_denial_reasons_and_retained_spelling() {
    let policy = Policy::compile(POLICY).unwrap();
    let evaluate = |body: &str| {
        policy.evaluate(
            "/demo",
            Direction::Response,
            "application/json",
            body.as_bytes(),
        )
    };
    // Both insertion orders must detect the same decoded key in a removed subtree.
    for body in [
        r#"{"customer":{"email":{"é":1,"\u00e9":2}}}"#,
        r#"{"customer":{"email":{"\u00e9":1,"é":2}}}"#,
    ] {
        assert_eq!(evaluate(body), Err(BlockReason::InspectionRejected));
    }
    assert_eq!(
        evaluate(r#"{"customer":{"em\u0061il":{"sample\u0040example.invalid":true}}}"#),
        Err(BlockReason::DetectorMatch),
    );
    assert_eq!(
        evaluate(r#"{"cust\u006fmer":{"em\u0061il":0,"note":"é\u00e9"}}"#).unwrap(),
        r#"{"cust\u006fmer":{"note":"é\u00e9"}}"#.as_bytes(),
    );
}

#[test]
fn versions_and_fingerprints_bind_the_effective_detectors() {
    // Digest produced by the pre-detector compiler for this checked-in example.
    let legacy = Policy::compile(LEGACY).unwrap();
    let digest: String = legacy
        .fingerprint()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    assert_eq!(
        digest,
        "7de7cb1dca5ca2d4cbf329ba0a13d084ecc76729a4b000b6f43db0acb14c97b0"
    );
    let mut doc: Value = serde_json::from_slice(POLICY).unwrap();
    let compile = |doc: &Value| Policy::compile(&serde_json::to_vec(doc).unwrap());
    let both = compile(&doc).unwrap();
    doc["routes"][0]["block_on"] = json!(["ascii_email", "private_key_marker"]);
    assert_eq!(both.fingerprint(), compile(&doc).unwrap().fingerprint());
    for bad in [
        Value::Null,
        json!("ascii_email"),
        json!(["unknown"]),
        json!([{"ascii_email":null}]),
        json!(["ascii_email", "ascii_email"]),
    ] {
        doc["routes"][0]["block_on"] = bad;
        assert!(compile(&doc).is_err());
    }
    doc["routes"][0]["block_on"] = json!(["private_key_marker"]);
    let one = compile(&doc).unwrap();
    assert_ne!(both.fingerprint(), one.fingerprint());
    let email = br#"{"customer":{"email":"sample@example.invalid"}}"#;
    assert!(
        one.redact("/demo", Direction::Response, "application/json", email)
            .is_ok()
    );
    doc["routes"][0]["block_on"] = json!([]);
    assert!(compile(&doc).is_ok());
    doc["schema_version"] = "v1alpha1".into();
    assert!(compile(&doc).is_err());
    doc["routes"][0].as_object_mut().unwrap().remove("block_on");
    assert_eq!(
        compile(&doc).unwrap().fingerprint(),
        Policy::compile(LEGACY).unwrap().fingerprint()
    );
    doc["schema_version"] = "v1alpha2".into();
    assert!(compile(&doc).is_err());
}

#[test]
fn detector_selection_is_local_to_the_matched_route() {
    let mut doc: Value = serde_json::from_slice(POLICY).unwrap();
    let mut other = doc["routes"][0].clone();
    other["id"] = "request-rule".into();
    other["direction"] = "request".into();
    other["block_on"] = json!([]);
    doc["routes"].as_array_mut().unwrap().push(other);
    let policy = Policy::compile(&serde_json::to_vec(&doc).unwrap()).unwrap();
    let body = br#"{"customer":{"email":"sample@example.invalid"}}"#;
    assert!(
        policy
            .redact("/demo", Direction::Response, "application/json", body)
            .is_err()
    );
    assert_eq!(
        policy
            .redact("/demo", Direction::Request, "application/json", body)
            .unwrap(),
        br#"{"customer":{}}"#
    );
}
