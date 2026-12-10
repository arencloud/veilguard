//! Representation checks on a single snapshot of the current HTTP header map.

/// Borrow the target only when both required pseudo-headers are unambiguous.
pub(super) fn request_target(fields: &[(String, Vec<u8>)]) -> Option<&[u8]> {
    let mut method_allowed = false;
    let mut path = None;
    for (name, value) in fields {
        match name.as_str() {
            ":method" if !method_allowed && matches!(value.as_slice(), b"GET" | b"POST") => {
                method_allowed = true;
            }
            ":method" => return None,
            ":path" if path.is_none() => path = Some(value.as_slice()),
            ":path" => return None,
            _ => {}
        }
    }
    if method_allowed { path } else { None }
}

pub(super) fn bounded_length(value: &[u8], limit: usize) -> Option<usize> {
    std::str::from_utf8(value)
        .ok()?
        .parse::<usize>()
        .ok()
        .filter(|&n| n <= limit)
}

pub(super) fn supports_removal(
    fields: Vec<(String, Vec<u8>)>,
    response: bool,
    max_body_bytes: usize,
) -> bool {
    let mut json = false;
    let mut length = None;
    for (mut name, value) in fields {
        name.make_ascii_lowercase();
        match name.as_str() {
            "content-type" => {
                if json || !value.eq_ignore_ascii_case(b"application/json") {
                    return false;
                }
                json = true;
            }
            "content-length" => {
                let Some(n) = bounded_length(&value, max_body_bytes) else {
                    return false;
                };
                if length.replace(n).is_some_and(|prior| prior != n) {
                    return false;
                }
            }
            "content-encoding" | "signature" | "signature-input" | "content-range" | "range"
            | "trailer" | "upgrade" => return false,
            ":status" if response && value != b"200" => return false,
            _ => {}
        }
    }
    json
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
}
