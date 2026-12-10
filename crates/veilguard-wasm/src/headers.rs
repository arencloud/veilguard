//! Representation checks on a single snapshot of the current HTTP header map.

#[derive(Default)]
struct Scope<'a> {
    method_allowed: bool,
    path: Option<&'a [u8]>,
}

impl<'a> Scope<'a> {
    fn accept(&mut self, name: &str, value: &'a [u8]) -> bool {
        match name {
            ":method" if self.method_allowed => false,
            ":method" => {
                self.method_allowed = matches!(value, b"GET" | b"POST");
                self.method_allowed
            }
            ":path" => self.path.replace(value).is_none(),
            _ => true,
        }
    }

    fn target(self) -> Option<&'a [u8]> {
        if self.method_allowed { self.path } else { None }
    }
}

/// Borrow the target only when both required pseudo-headers are unambiguous.
#[cfg(any(not(feature = "lab-single-pass"), test))]
pub(super) fn request_target(fields: &[(String, Vec<u8>)]) -> Option<&[u8]> {
    let mut scope = Scope::default();
    for (name, value) in fields {
        if !scope.accept(name, value) {
            return None;
        }
    }
    scope.target()
}

pub(super) fn bounded_length(value: &[u8], limit: usize) -> Option<usize> {
    std::str::from_utf8(value)
        .ok()?
        .parse::<usize>()
        .ok()
        .filter(|&n| n <= limit)
}

#[derive(Default)]
struct Representation {
    json: bool,
    length: Option<usize>,
}

impl Representation {
    fn accept(&mut self, name: &mut str, value: &[u8], response: bool, limit: usize) -> bool {
        name.make_ascii_lowercase();
        match &*name {
            "content-type" => {
                if self.json || !value.eq_ignore_ascii_case(b"application/json") {
                    return false;
                }
                self.json = true;
                true
            }
            "content-length" => bounded_length(value, limit)
                .is_some_and(|n| self.length.replace(n).is_none_or(|prior| prior == n)),
            "content-encoding" | "signature" | "signature-input" | "content-range" | "range"
            | "trailer" | "upgrade" => false,
            ":status" if response => value == b"200",
            _ => true,
        }
    }
}

pub(super) fn supports_removal(
    fields: Vec<(String, Vec<u8>)>,
    response: bool,
    max_body_bytes: usize,
) -> bool {
    let mut representation = Representation::default();
    fields
        .into_iter()
        .all(|(mut name, value)| representation.accept(&mut name, &value, response, max_body_bytes))
        && representation.json
}

// The diagnostic borrows the map so its destruction is outside both timed scans.
#[cfg(all(
    feature = "lab-header-timing",
    not(feature = "lab-single-pass"),
    target_arch = "wasm32"
))]
pub(super) fn request_representation(fields: &mut [(String, Vec<u8>)], limit: usize) -> bool {
    let mut representation = Representation::default();
    fields
        .iter_mut()
        .all(|(name, value)| representation.accept(name, value, false, limit))
        && representation.json
}

#[cfg(feature = "lab-single-pass")]
pub(super) fn inspect_request(
    fields: &mut [(String, Vec<u8>)],
    max_body_bytes: usize,
) -> (Option<&[u8]>, bool) {
    let mut scope = Scope::default();
    let mut representation = Representation::default();
    let mut valid = true;
    for (name, value) in fields {
        // Scope uses exact pseudo-header names before representation normalizes case.
        if !scope.accept(name, value) {
            return (None, false);
        }
        // Even after a representation failure, finish checking the higher-priority scope.
        valid = valid && representation.accept(name, value, false, max_body_bytes);
    }
    (scope.target(), valid && representation.json)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scope_requires_unique_method_and_path_and_preserves_target_bytes() {
        let target = b"/demo?q=\xff";
        let accepted = [
            (":path".to_owned(), target.to_vec()),
            (":method".to_owned(), b"GET".to_vec()),
        ];
        assert_eq!(request_target(&accepted), Some(target.as_slice()));
        for (name, value) in &accepted {
            let mut fields = accepted.to_vec();
            fields.push((name.clone(), value.clone()));
            assert_eq!(request_target(&fields), None);
        }
        assert_eq!(request_target(&accepted[..1]), None);
        assert_eq!(request_target(&accepted[1..]), None);
        let mut fields = accepted.to_vec();
        fields[1].1 = b"POST".to_vec();
        assert_eq!(request_target(&fields), Some(target.as_slice()));
        fields[1].1 = b"PUT".to_vec();
        assert_eq!(request_target(&fields), None);
    }

    fn accepts(fields: &[(&str, &[u8])]) -> bool {
        supports_removal(
            fields
                .iter()
                .map(|(k, v)| (k.to_string(), v.to_vec()))
                .collect(),
            true,
            64,
        )
    }

    #[test]
    fn checks_the_complete_snapshot_before_accepting_json() {
        let json: (&str, &[u8]) = ("Content-Type", b"APPLICATION/JSON");
        let length: (&str, &[u8]) = ("Content-Length", b"64");
        assert!(accepts(&[json]));
        assert!(accepts(&[length, json, length, (":status", b"200")]));
        assert!(!accepts(&[length]));
        assert!(!accepts(&[json, json]));
        assert!(!accepts(&[("content-type", b"text/plain")]));
        for invalid in [b"65".as_slice(), b"", b"-1", &[0xff]] {
            assert!(!accepts(&[json, ("content-length", invalid)]));
        }
        assert!(!accepts(&[length, json, ("content-length", b"32")]));
        assert!(!accepts(&[json, (":status", b"206")]));
    }

    #[test]
    fn rejects_encoded_partial_or_signed_representations() {
        for name in [
            "Content-Encoding",
            "range",
            "content-range",
            "Signature",
            "signature-input",
            "trailer",
            "upgrade",
        ] {
            assert!(!accepts(&[
                (name, b""),
                ("content-type", b"application/json")
            ]));
        }
    }
    #[cfg(feature = "lab-single-pass")]
    #[test]
    fn one_pass_agrees_with_separate_checks_in_either_field_order() {
        let cases: &[(&str, &[u8])] = &[
            ("Content-Type", b"APPLICATION/JSON"),
            ("content-type", b"text/plain"),
            ("Content-Length", b"64"),
            ("content-length", b"65"),
            ("content-length", b"63"),
            ("content-length", b"\xff"),
            ("Signature", b""),
            ("Content-Encoding", b"gzip"),
            (":path", b"/duplicate"),
            (":method", b"POST"),
            (":METHOD", b"PUT"),
            ("x-example", b"\xff"),
        ];
        for first in cases {
            for second in cases {
                let mut fields = [
                    (":method", b"GET".as_slice()),
                    (":path", b"/demo?q=\xff"),
                    *first,
                    *second,
                ]
                .map(|(name, value)| (name.to_owned(), value.to_vec()));
                for _ in 0..fields.len() {
                    let target = request_target(&fields);
                    let supported = supports_removal(fields.to_vec(), false, 64);
                    let mut snapshot = fields.clone();
                    let (actual, representation) = inspect_request(&mut snapshot, 64);
                    assert_eq!(actual, target);
                    if target.is_some() {
                        assert_eq!(representation, supported);
                    }
                    fields.rotate_left(1);
                }
            }
        }
    }
}
