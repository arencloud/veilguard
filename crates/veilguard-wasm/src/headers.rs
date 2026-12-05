//! Representation checks on a single snapshot of the current HTTP header map.

pub(super) fn bounded_length(value: &[u8], limit: usize) -> Option<usize> {
    std::str::from_utf8(value)
        .ok()?
        .parse::<usize>()
        .ok()
        .filter(|&n| n <= limit)
}

pub(super) const STALE_HEADERS: [&str; 6] = [
    "content-length",
    "etag",
    "digest",
    "content-digest",
    "repr-digest",
    "content-md5",
];

pub(super) fn removal_plan(
    fields: Vec<(String, Vec<u8>)>,
    response: bool,
    max_body_bytes: usize,
) -> Option<[bool; STALE_HEADERS.len()]> {
    let mut json = false;
    let mut length = None;
    let mut present = [false; STALE_HEADERS.len()];
    for (mut name, value) in fields {
        name.make_ascii_lowercase();
        match name.as_str() {
            "content-type" => {
                if json || !value.eq_ignore_ascii_case(b"application/json") {
                    return None;
                }
                json = true;
            }
            "content-length" => {
                let n = bounded_length(&value, max_body_bytes)?;
                if length.replace(n).is_some_and(|prior| prior != n) {
                    return None;
                }
            }
            "content-encoding" | "signature" | "signature-input" | "content-range" | "range"
            | "trailer" | "upgrade" => return None,
            ":status" if response && value != b"200" => return None,
            _ => {}
        }
        if let Some(index) = STALE_HEADERS.iter().position(|&stale| stale == name) {
            present[index] = true;
        }
    }
    json.then_some(present)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn accepts(fields: &[(&str, &[u8])]) -> bool {
        removal_plan(
            fields
                .iter()
                .map(|(k, v)| (k.to_string(), v.to_vec()))
                .collect(),
            true,
            64,
        )
        .is_some()
    }

    #[test]
    fn selects_only_present_fields_and_collapses_repeated_names() {
        let fields = ["Content-Type", "ETag", "eTaG", "Content-Digest", "X-Other"]
            .map(|name| (name.to_owned(), b"application/json".to_vec()));
        let plan = removal_plan(fields.into(), false, 64).unwrap();
        let selected: Vec<_> = STALE_HEADERS
            .into_iter()
            .zip(plan)
            .filter_map(|(name, present)| present.then_some(name))
            .collect();
        assert_eq!(selected, ["etag", "content-digest"]);
    }

    #[test]
    fn selects_each_stale_field_independently() {
        for (index, name) in STALE_HEADERS.iter().enumerate() {
            let fields = vec![
                ("content-type".into(), b"application/json".to_vec()),
                (name.to_ascii_uppercase(), b"24".to_vec()),
            ];
            let mut expected = [false; STALE_HEADERS.len()];
            expected[index] = true;
            assert_eq!(removal_plan(fields, true, 64), Some(expected));
        }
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
