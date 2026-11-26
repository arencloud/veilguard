//! Bounded identity syntax checks. Authenticity is the host's responsibility.

/// Accept the conservative SPIFFE URI subset used by this Istio experiment.
/// This checks shape, not trust-domain authorization or tenant membership.
/// URI escapes, empty/dot path segments, queries, fragments, and ports deny.
#[must_use]
pub fn is_spiffe_id(bytes: &[u8]) -> bool {
    if bytes.len() > 2048 {
        return false;
    }
    let Ok(text) = std::str::from_utf8(bytes) else {
        return false;
    };
    let Some((domain, path)) = text
        .strip_prefix("spiffe://")
        .and_then(|s| s.split_once('/'))
    else {
        return false;
    };
    let component = |s: &str| {
        !s.is_empty()
            && s != "."
            && s != ".."
            && s.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
    };
    component(domain)
        && !domain.bytes().any(|b| b.is_ascii_uppercase())
        && path.split('/').all(component)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_bounded_synthetic_identity_and_rejects_ambiguous_values() {
        assert!(is_spiffe_id(
            b"spiffe://example.invalid/ns/synthetic/sa/client"
        ));
        for invalid in [
            "spiffe://",
            "spiffe:///ns/test",
            "spiffe://example.invalid",
            "spiffe://example.invalid/ns//sa/client",
            "spiffe://example.invalid/../client",
            "spiffe://example.invalid/ns/test?x=1",
            "spiffe://example.invalid/ns/test#fragment",
            "spiffe://example.invalid:443/ns/test",
            "spiffe://user@example.invalid/ns/test",
            "spiffe://example.invalid/ns/%74est",
            "spiffe://EXAMPLE.invalid/ns/test",
            "spiffe://example.invalid/ns/test\n",
            "caller-supplied-header",
        ] {
            assert!(!is_spiffe_id(invalid.as_bytes()));
        }
        assert!(!is_spiffe_id(&[0xff]));
        assert!(!is_spiffe_id(&vec![b'a'; 2049]));
    }
}
