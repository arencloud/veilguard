//! Exact comparison of a host buffer readback with the intended replacement.
pub(crate) fn matches(actual: &[u8], expected: &[u8]) -> bool {
    if actual.len() != expected.len() {
        return false;
    }
    let (actual_words, actual_tail) = actual.as_chunks::<8>();
    let (expected_words, expected_tail) = expected.as_chunks::<8>();
    let mut difference = 0u64;
    for (a, b) in actual_words.iter().zip(expected_words) {
        difference |= u64::from_le_bytes(*a) ^ u64::from_le_bytes(*b);
    }
    difference == 0 && actual_tail == expected_tail
}

#[cfg(test)]
mod tests {
    use super::matches;

    #[test]
    fn exact_match_at_every_offset_and_tail_length() {
        let data: Vec<u8> = (0..=255).collect();
        for start in 0..8 {
            for size in 0..=65 {
                let expected = &data[start..start + size];
                let mut actual = expected.to_vec();
                assert!(matches(&actual, expected));
                for byte in 0..size {
                    actual[byte] ^= 0x80;
                    assert!(!matches(&actual, expected));
                    actual[byte] ^= 0x80;
                }
                actual.push(0);
                assert!(!matches(&actual, expected));
                assert!(!matches(expected, &actual));
            }
        }
    }

    #[test]
    fn rejects_differences_in_large_bodies() {
        let expected = vec![0x71; 8193];
        let mut actual = expected.clone();
        assert!(matches(&actual, &expected));
        for offset in [0, 7, 8, 4096, 8191, 8192] {
            actual[offset] ^= 1;
            assert!(!matches(&actual, &expected));
            actual[offset] ^= 1;
        }
    }
}
