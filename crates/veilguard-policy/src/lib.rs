//! Strict compilation of the first bounded JSON removal policy.
mod body;
mod detector;
mod event;
pub use body::Rejected;
use detector::Detector;
pub use event::{BlockReason, DecisionEvent};

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;

/// Maximum serialized policy (the Wasm envelope has its own total size limit).
pub const MAX_POLICY_BYTES: usize = 4096;

/// Validation errors carry no input values.
#[derive(Debug, PartialEq, Eq)]
pub struct InvalidPolicy;

/// The protected half of the HTTP exchange.
#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "snake_case")]
pub enum Direction {
    /// Downstream to upstream.
    Request,
    /// Upstream to downstream.
    Response,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Document {
    schema_version: String,
    mode: String,
    policy_revision: String,
    default_action: String,
    limits: Limits,
    routes: Vec<Route>,
}

/// Ceilings selected by the policy author.
#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Limits {
    /// Bytes per complete message.
    pub max_body_bytes: usize,
    /// Maximum JSON container nesting.
    pub max_json_depth: usize,
    /// Maximum findings per evaluation.
    pub max_findings: usize,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Route {
    id: String,
    path: String,
    direction: Direction,
    content_types: Vec<String>,
    action: String,
    remove_json_pointers: Vec<String>,
    // Preserve the exact canonical encoding of previously compiled v1alpha1 rules.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    block_on: Option<Vec<Detector>>,
}

// Serde also accepts object notation for unit enums. Require detector names as
// JSON strings and distinguish an absent list from an explicit null.
fn route_shape(route: &serde_json::Value) -> bool {
    route.is_object()
        && route.get("block_on").is_none_or(|value| {
            value.as_array().is_some_and(|names| {
                names.len() <= 2 && names.iter().all(serde_json::Value::is_string)
            })
        })
}

struct Rule {
    path: String,
    direction: Direction,
    removals: Vec<Vec<String>>,
    block_on: Vec<Detector>,
}

/// A rule selected at admission, tied to the immutable policy that owns it.
#[cfg(feature = "lab-rule-reuse")]
pub struct SelectedRule {
    policy: std::rc::Rc<Policy>,
    index: usize,
}

/// Immutable compiled rules. The fingerprint is safe for pair comparison.
pub struct Policy {
    rules: Vec<Rule>,
    limits: Limits,
    fingerprint: [u8; 32],
}

impl std::fmt::Debug for Policy {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Policy { .. }")
    }
}

fn label(value: &str) -> bool {
    (1..=32).contains(&value.len())
        && value
            .bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || b"._-".contains(&c))
}

fn exact_path(value: &str) -> bool {
    value == "/"
        || (value.len() <= 256
            && value.strip_prefix('/').is_some_and(|rest| {
                rest.split('/').all(|s| {
                    !matches!(s, "" | "." | "..")
                        && s.bytes()
                            .all(|c| c.is_ascii_alphanumeric() || b"-._~".contains(&c))
                })
            }))
}

fn pointer(value: &str, depth: usize) -> Result<Vec<String>, InvalidPolicy> {
    if value.len() > 256 || value.chars().any(char::is_control) {
        return Err(InvalidPolicy);
    }
    let mut segments = Vec::new();
    for token in value.strip_prefix('/').ok_or(InvalidPolicy)?.split('/') {
        if segments.len() >= depth {
            return Err(InvalidPolicy);
        }
        let mut chars = token.chars();
        let mut decoded = String::new();
        while let Some(c) = chars.next() {
            decoded.push(if c == '~' {
                match chars.next() {
                    Some('0') => '~',
                    Some('1') => '/',
                    _ => return Err(InvalidPolicy),
                }
            } else {
                c
            });
        }
        segments.push(decoded);
    }
    Ok(segments)
}

impl Policy {
    /// Compile once at configuration load. Enforce byte limits before parsing.
    pub fn compile(input: &[u8]) -> Result<Self, InvalidPolicy> {
        if input.len() > MAX_POLICY_BYTES {
            return Err(InvalidPolicy);
        }
        // Serde's struct visitors also accept positional arrays. Check JSON
        // object shapes, then deserialize the original bytes to catch duplicate keys.
        let shape: serde_json::Value = serde_json::from_slice(input).map_err(|_| InvalidPolicy)?;
        if !shape["limits"].is_object()
            || !shape["routes"]
                .as_array()
                .is_some_and(|r| r.iter().all(route_shape))
        {
            return Err(InvalidPolicy);
        }
        let mut doc: Document = serde_json::from_slice(input).map_err(|_| InvalidPolicy)?;
        let limits = doc.limits;
        if !matches!(doc.schema_version.as_str(), "v1alpha1" | "v1alpha2")
            || doc.mode != "enforce"
            || doc.default_action != "block"
            || !label(&doc.policy_revision)
            || !(1..=65536).contains(&limits.max_body_bytes)
            || !(1..=32).contains(&limits.max_json_depth)
            || !(1..=128).contains(&limits.max_findings)
            || !(1..=16).contains(&doc.routes.len())
        {
            return Err(InvalidPolicy);
        }
        let mut ids = BTreeSet::new();
        let mut scopes = BTreeSet::new();
        let mut rules = Vec::new();
        doc.routes.sort_by(|a, b| a.id.cmp(&b.id));
        for route in &mut doc.routes {
            if !label(&route.id)
                || !ids.insert(route.id.clone())
                || !exact_path(&route.path)
                || !scopes.insert((route.path.clone(), route.direction))
                || route.content_types != ["application/json"]
                || route.action != "redact"
                || !(1..=16).contains(&route.remove_json_pointers.len())
            {
                return Err(InvalidPolicy);
            }
            if route.block_on.is_some() != (doc.schema_version == "v1alpha2") {
                return Err(InvalidPolicy);
            }
            if let Some(detectors) = &mut route.block_on {
                detectors.sort_unstable();
                if detectors.windows(2).any(|pair| pair[0] == pair[1]) {
                    return Err(InvalidPolicy);
                }
            }
            route.remove_json_pointers.sort();
            let mut removals = route
                .remove_json_pointers
                .iter()
                .map(|p| pointer(p, limits.max_json_depth))
                .collect::<Result<Vec<_>, _>>()?;
            removals.sort();
            if removals.windows(2).any(|p| p[1].starts_with(&p[0])) {
                return Err(InvalidPolicy);
            }
            rules.push(Rule {
                path: route.path.clone(),
                direction: route.direction,
                removals,
                block_on: route.block_on.clone().unwrap_or_default(),
            });
        }
        let canonical = serde_json::to_vec(&doc).map_err(|_| InvalidPolicy)?;
        Ok(Self {
            rules,
            limits,
            fingerprint: Sha256::digest(canonical).into(),
        })
    }

    /// Match an exact path (query excluded), direction and supported media type.
    /// Missing scope has the policy's default block action.
    pub fn removals(
        &self,
        target: &str,
        direction: Direction,
        media_type: &str,
    ) -> Option<&[Vec<String>]> {
        self.rule(target, direction, media_type)
            .map(|rule| rule.removals.as_slice())
    }

    fn rule(&self, target: &str, direction: Direction, media_type: &str) -> Option<&Rule> {
        self.rule_index(target, direction, media_type)
            .map(|index| &self.rules[index])
    }

    /// Keep a matched rule and its limits alive for this exchange.
    #[cfg(feature = "lab-rule-reuse")]
    pub fn select(
        self: &std::rc::Rc<Self>,
        target: &str,
        direction: Direction,
        media_type: &str,
    ) -> Option<SelectedRule> {
        self.rule_index(target, direction, media_type)
            .map(|index| SelectedRule {
                policy: std::rc::Rc::clone(self),
                index,
            })
    }

    fn rule_index(&self, target: &str, direction: Direction, media_type: &str) -> Option<usize> {
        let path = target.split_once('?').map_or(target, |(path, _)| path);
        if !media_type.eq_ignore_ascii_case("application/json") {
            return None;
        }
        self.rules
            .iter()
            .position(|r| r.path == path && r.direction == direction)
    }

    /// Whether this policy configures removal rules for the given half of the exchange.
    pub fn has_direction(&self, direction: Direction) -> bool {
        self.rules.iter().any(|rule| rule.direction == direction)
    }

    /// Limits checked during compilation.
    pub fn limits(&self) -> Limits {
        self.limits
    }

    /// SHA-256 over a deterministic encoding of every validated policy field.
    pub fn fingerprint(&self) -> &[u8; 32] {
        &self.fingerprint
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const EXAMPLE: &str = include_str!("../../../examples/phase2/policy.json");

    #[test]
    fn compiles_scope_and_unescapes_pointer_tokens_once() {
        let policy = Policy::compile(
            EXAMPLE
                .replace("/customer/email", "/a~1b/~01/~0/")
                .as_bytes(),
        )
        .unwrap();
        assert_eq!(
            policy
                .removals("/demo?q=1", Direction::Response, "Application/JSON")
                .unwrap()[0],
            ["a/b", "~1", "~", ""]
        );
        for target in ["/demo/", "/demo%2f", "/demo#fragment", "/other"] {
            assert!(
                policy
                    .removals(target, Direction::Response, "application/json")
                    .is_none()
            );
        }
        assert!(
            policy
                .removals("/demo", Direction::Request, "application/json")
                .is_none()
        );
        assert!(
            policy
                .removals("/demo", Direction::Response, "text/plain")
                .is_none()
        );
    }

    #[test]
    fn rejects_ambiguous_scopes_edits_and_out_of_bounds_policies() {
        for (from, to) in [
            ("v1alpha1", "v2"),
            ("enforce", "observe"),
            ("block", "allow"),
            ("response", "both"),
            ("application/json", "text/json"),
            ("redact", "unknown"),
            ("/demo", "/a/../demo"),
            ("/demo", "/demo?q"),
            ("4096", "65537"),
            ("16", "0"),
            ("32", "129"),
            ("/customer/email", "/bad~2"),
            ("\"/customer/email\"", "\"/a\",\"/a/b\""),
            ("\"/customer/email\"", "\"/a~1b\",\"/a~1b\""),
            ("\"mode\":", "\"extra\":true,\"mode\":"),
            ("\"path\":", "\"pa\\u0074h\":\"/other\",\"path\":"),
            (
                "\"max_body_bytes\":",
                "\"max_body_bytes\":42,\"max_body_bytes\":",
            ),
            (
                "{\"max_body_bytes\": 4096, \"max_json_depth\": 16, \"max_findings\": 32}",
                "[4096,16,32]",
            ),
        ] {
            let changed = EXAMPLE.replace(from, to);
            assert_ne!(changed, EXAMPLE);
            assert!(Policy::compile(changed.as_bytes()).is_err());
        }
        let mut doc: serde_json::Value = serde_json::from_str(EXAMPLE).unwrap();
        let mut rule = doc["routes"][0].clone();
        rule["id"] = "other".into();
        doc["routes"].as_array_mut().unwrap().push(rule);
        assert!(Policy::compile(&serde_json::to_vec(&doc).unwrap()).is_err());
        assert!(Policy::compile(&vec![b' '; MAX_POLICY_BYTES + 1]).is_err());
    }

    #[test]
    fn fingerprints_cover_rules_and_limits_independently_of_revision() {
        let src = EXAMPLE.replace("\"/customer/email\"", "\"/customer/email\",\"/name\"");
        let fingerprint = |s: &str| *Policy::compile(s.as_bytes()).unwrap().fingerprint();
        let expected = fingerprint(&src);
        assert_eq!(
            expected,
            fingerprint(&src.replace(
                "\"/customer/email\",\"/name\"",
                "\"/name\", \"/customer/email\""
            ))
        );
        for (a, b) in [
            ("4096", "8192"),
            ("16", "17"),
            ("32", "33"),
            ("/demo", "/test"),
            ("response", "request"),
            ("/name", "/other"),
            ("synthetic-api", "other-api"),
            ("synthetic-demo-1", "rev-2"),
        ] {
            assert_ne!(expected, fingerprint(&src.replace(a, b)));
        }
    }
}
