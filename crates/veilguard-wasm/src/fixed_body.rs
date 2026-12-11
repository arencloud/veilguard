//! Exact synthetic input and policy-verified output for the local CPU control.

use crate::config::InvalidConfig;
use veilguard_policy::{Direction, Policy};

pub(crate) const PATH: &str = "/bench-edited";

#[derive(Clone, Debug)]
pub(crate) struct FixedBody {
    original: Vec<u8>,
    edited: Vec<u8>,
}

impl FixedBody {
    pub(crate) fn prepare(policy: &Policy) -> Result<Self, InvalidConfig> {
        let suffix = br#"","fixture":true}"#;
        let mut original = br#"{"padding":""#.to_vec();
        original.resize(8192 - suffix.len(), b'x');
        let mut edited = original.clone();
        original.extend_from_slice(suffix);
        edited.extend_from_slice(br#""}"#);
        for side in [Direction::Request, Direction::Response] {
            let approved = policy.evaluate(PATH, side, "application/json", &original);
            if approved.as_deref() != Ok(edited.as_slice()) {
                return Err(InvalidConfig);
            }
        }
        Ok(Self { original, edited })
    }

    pub(crate) fn replacement(&self, path: &str, body: &[u8]) -> Option<&[u8]> {
        (path == PATH && body == self.original).then_some(self.edited.as_slice())
    }
}

/// Measure a clock pair and one decision on the same callback. Flush only durations.
#[cfg(all(target_arch = "wasm32", feature = "lab-fixed-body-timing"))]
pub(super) fn timed<T>(response: bool, mode: &str, operation: impl FnOnce() -> T) -> T {
    use crate::call_timing::{self, Batch};
    use std::{cell::Cell, hint::black_box};

    thread_local! { static TIMES: Cell<Batch<2>> = Cell::default(); }
    call_timing::measure(&TIMES, 0, || black_box(()));
    let result = call_timing::measure(&TIMES, 1, || black_box(operation()));
    let direction = if response { "response" } else { "request" };
    call_timing::flush(&TIMES, &format!("vg_eval {mode} {direction}"));
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{
        config::Config,
        pair::{Binding, State},
    };
    use serde_json::json;

    #[test]
    fn both_rules_must_authorize_the_exact_edit() {
        let mut policy: serde_json::Value =
            serde_json::from_str(include_str!("../../../examples/phase2/block-policy.json"))
                .unwrap();
        policy["limits"]["max_body_bytes"] = json!(65536);
        let mut rule = policy["routes"][0].clone();
        rule["path"] = json!(PATH);
        rule["remove_json_pointers"] = json!(["/fixture"]);
        let mut request = rule.clone();
        request["direction"] = json!("request");
        request["id"] = json!("request");
        policy["routes"] = json!([request, rule]);
        let compile =
            |doc: &serde_json::Value| Policy::compile(&serde_json::to_vec(doc).unwrap()).unwrap();
        let fixture = FixedBody::prepare(&compile(&policy)).unwrap();
        assert_eq!(fixture.original.len(), 8192);
        assert_eq!(
            fixture.replacement(PATH, &fixture.original),
            Some(fixture.edited.as_slice())
        );
        assert!(fixture.replacement("/other", &fixture.original).is_none());
        let mut changed = fixture.original.clone();
        changed[20] = b'y';
        assert!(fixture.replacement(PATH, &changed).is_none());
        let mut envelope = json!({
            "schema_version": "phase2.fixed-8k-lab", "mode": "json_removal", "direction": "both",
            "pair": {"role":"front","revision":"same-revision"}, "policy": policy,
            "max_body_bytes": 65536, "max_active_streams": 8, "buffer_timeout_ms": 500,
            "require_peer_identity": true, "acknowledge_lab_only": true
        });
        let approval = |doc: &serde_json::Value| {
            let config = Config::parse(&serde_json::to_vec(doc).unwrap()).unwrap();
            Binding::new(&config).unwrap().record(State::Approved)
        };
        let fixed_record = approval(&envelope);
        envelope["schema_version"] = json!("phase2.early-headers-8k-lab");
        #[cfg(feature = "lab-header-control")]
        assert_ne!(fixed_record, approval(&envelope));
        #[cfg(not(feature = "lab-header-control"))]
        assert!(Config::parse(&serde_json::to_vec(&envelope).unwrap()).is_err());
        envelope["schema_version"] = json!("phase2.removal-alpha1");
        assert_ne!(fixed_record, approval(&envelope));
        policy["routes"][1]["remove_json_pointers"] = json!(["/padding"]);
        assert!(FixedBody::prepare(&compile(&policy)).is_err());
    }
}
