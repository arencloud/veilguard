//! Pair preflight must fail closed on ambiguity without revealing its input.
use serde_json::{Value, json};
use std::io::Write;
use std::process::{Command, Output, Stdio};

const PRIVATE: &str = "SYNTHETIC_PRIVATE_VALUE";

fn document() -> Value {
    let extensions: Vec<_> = ["front", "back"]
        .iter()
        .map(|role| {
            let policy = json!({"schema_version":"phase1.v1alpha2", "mode":"synthetic_probe",
            "direction":"both", "max_body_bytes":64, "max_active_streams":8,
            "buffer_timeout_ms":1500, "acknowledge_lab_only":true,
            "pair":{"role":role,"revision":"lab-1"}});
            json!({"name":role,"typed_config":{
            "@type":"type.googleapis.com/envoy.extensions.filters.http.wasm.v3.Wasm",
            "config":{"name":PRIVATE,"vm_config":{"runtime":"envoy.wasm.runtime.v8",
                "code":{"local":{"filename":format!("/lab/{PRIVATE}.wasm")}}},
                "configuration":{"@type":"type.googleapis.com/google.protobuf.StringValue",
                    "value":policy.to_string()}}}})
        })
        .collect();
    json!({"pair_names":["front","back"], "http_filters":[
        {"name":"front","config_discovery":{}},
        {"name":"back","config_discovery":{}},
        {"name":"router","typed_config":{}}
    ], "extensions":extensions})
}

fn run(bytes: &[u8]) -> Output {
    let mut child = Command::new(env!("CARGO_BIN_EXE_veilguard"))
        .arg("pair-check")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    // Oversized input can cause the child to close stdin before the writer finishes.
    let _ = child.stdin.take().unwrap().write_all(bytes);
    let output = child.wait_with_output().unwrap();
    assert!(!String::from_utf8_lossy(&output.stdout).contains(PRIVATE));
    assert!(!String::from_utf8_lossy(&output.stderr).contains(PRIVATE));
    output
}

fn check(input: &Value, code: i32) {
    let output = run(&serde_json::to_vec(input).unwrap());
    assert_eq!(output.status.code(), Some(code));
}

#[test]
fn accepts_stock_host_pair_without_claiming_activation_or_enabling_runtime_feature() {
    let input = document();
    let output = run(&serde_json::to_vec(&input).unwrap());
    assert!(output.status.success());
    let report: Value = serde_json::from_slice(&output.stdout).unwrap();
    for key in [
        "artifact_verified",
        "identity_verified",
        "deployment_certified",
    ] {
        assert_eq!(report[key], false);
    }
    let policy = input["extensions"][0]["typed_config"]["config"]["configuration"]["value"]
        .as_str()
        .unwrap();
    assert!(veilguard_wasm::config::Config::parse_for_review(policy.as_bytes()).is_ok());
    let mut inline = input.clone();
    for i in 0..2 {
        inline["http_filters"][i]
            .as_object_mut()
            .unwrap()
            .remove("config_discovery");
        inline["http_filters"][i]["typed_config"] = input["extensions"][i]["typed_config"].clone();
    }
    inline["extensions"] = json!([]);
    check(&inline, 0);
}

#[test]
fn rejects_missing_disabled_reversed_separated_and_skewed_peers() {
    let input = document();
    let mut cases = Vec::new();
    let mut changed = input.clone();
    changed["extensions"].as_array_mut().unwrap().pop();
    cases.push(changed);
    let mut changed = input.clone();
    changed["http_filters"].as_array_mut().unwrap().remove(1);
    cases.push(changed);
    let mut changed = input.clone();
    changed["http_filters"].as_array_mut().unwrap().swap(0, 1);
    cases.push(changed);
    let mut changed = input.clone();
    changed["http_filters"].as_array_mut().unwrap().swap(1, 2);
    cases.push(changed);
    for field in ["disabled", "is_optional"] {
        let mut changed = input.clone();
        changed["http_filters"][1][field] = json!(true);
        cases.push(changed);
    }
    let mut changed = input.clone();
    changed["http_filters"][1]["config_discovery"]["apply_default_config_without_warming"] =
        json!(true);
    cases.push(changed);
    let mut changed = input.clone();
    changed["http_filters"][1]["config_discovery"]["default_config"] = json!({});
    cases.push(changed);
    for (field, value) in [("revision", json!("lab-2")), ("role", json!("front"))] {
        let mut changed = input.clone();
        let target =
            &mut changed["extensions"][1]["typed_config"]["config"]["configuration"]["value"];
        let mut policy: Value = serde_json::from_str(target.as_str().unwrap()).unwrap();
        policy["pair"][field] = value;
        *target = json!(policy.to_string());
        cases.push(changed);
    }
    for changed in cases {
        check(&changed, 3);
    }
}

#[test]
fn rejects_fail_open_remote_code_and_duplicate_critical_fields() {
    let input = document();
    let mut changed = input.clone();
    changed["extensions"][0]["typed_config"]["config"]["fail_open"] = json!(true);
    check(&changed, 3);
    let mut changed = input.clone();
    changed["extensions"][0]["typed_config"]["config"]["vm_config"]["code"] = json!({"remote":{}});
    check(&changed, 3);
    let compact = input.to_string();
    for invalid in [
        compact.replace(
            "\"runtime\":",
            "\"runtime\":\"envoy.wasm.runtime.null\",\"runtime\":",
        ),
        compact.replace("\"filename\":", "\"filename\":\"/ambiguous\",\"filename\":"),
        compact.replace(
            "\"pair_names\":",
            "\"pair_names\":[\"x\",\"y\"],\"pair_names\":",
        ),
        format!("{compact}{compact}"),
        PRIVATE.to_owned(),
        "x".repeat(262145),
    ] {
        assert_eq!(run(invalid.as_bytes()).status.code(), Some(2));
    }
    let mut changed = input.clone();
    let duplicate = changed["extensions"][0].clone();
    changed["extensions"]
        .as_array_mut()
        .unwrap()
        .push(duplicate);
    check(&changed, 2);
    let mut changed = input.clone();
    let target = &mut changed["extensions"][0]["typed_config"]["config"]["configuration"]["value"];
    *target = json!(
        target
            .as_str()
            .unwrap()
            .replace("\"direction\":", "\"direction\":\"request\",\"direction\":")
    );
    check(&changed, 2);
}

#[test]
fn compile_only_checks_the_rule_contents_when_revisions_match() {
    let policy: Value =
        serde_json::from_str(include_str!("../../../examples/phase2/policy.json")).unwrap();
    let mut input = document();
    for extension in input["extensions"].as_array_mut().unwrap() {
        let value = &mut extension["typed_config"]["config"]["configuration"]["value"];
        let mut config: Value = serde_json::from_str(value.as_str().unwrap()).unwrap();
        config["schema_version"] = json!("phase2.compiler-alpha1");
        config["mode"] = json!("compile_only");
        config["max_body_bytes"] = policy["limits"]["max_body_bytes"].clone();
        config["policy"] = policy.clone();
        *value = json!(config.to_string());
    }
    check(&input, 0);
    let back = &mut input["extensions"][1]["typed_config"]["config"]["configuration"]["value"];
    let mut config: Value = serde_json::from_str(back.as_str().unwrap()).unwrap();
    config["policy"]["routes"][0]["remove_json_pointers"] = json!(["/customer/name"]);
    *back = json!(config.to_string());
    check(&input, 3);
    config["policy"]["routes"][0]["remove_json_pointers"] = json!(["/customer", "/customer/name"]);
    input["extensions"][1]["typed_config"]["config"]["configuration"]["value"] =
        json!(config.to_string());
    check(&input, 2);
}
