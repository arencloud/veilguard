//! Versioned, bounded linear scans over a single decoded JSON string or member name.
use serde::{Deserialize, Serialize};

#[derive(Clone, Copy, Deserialize, Eq, Ord, PartialEq, PartialOrd, Serialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Detector {
    PrivateKeyMarker,
    AsciiEmail,
}

impl Detector {
    pub(crate) fn matches(self, text: &str) -> bool {
        match self {
            Self::PrivateKeyMarker => text.match_indices("-----BEGIN ").any(|(start, prefix)| {
                let label = &text[start + prefix.len()..];
                label.starts_with("PRIVATE KEY-----")
                    || label.starts_with("ENCRYPTED PRIVATE KEY-----")
            }),
            // A decoded mailbox must contain an ASCII at sign.
            Self::AsciiEmail if !text.contains('@') => false,
            Self::AsciiEmail => text
                .split(|c: char| {
                    c.is_ascii() && !(c.is_ascii_alphanumeric() || ".+_%@-".contains(c))
                })
                .any(mailbox),
        }
    }
}

fn mailbox(token: &str) -> bool {
    // One sentence-ending period is common in prose.
    let token = token.strip_suffix('.').unwrap_or(token);
    if token.len() > 254 || !token.is_ascii() {
        return false;
    }
    let Some((local, domain)) = token.split_once('@') else {
        return false;
    };
    if local.is_empty() || local.len() > 64 || local.split('.').any(str::is_empty) {
        return false;
    }
    let Some((_, suffix)) = domain.rsplit_once('.') else {
        return false;
    };
    suffix.len() >= 2
        && suffix.bytes().all(|b| b.is_ascii_alphabetic())
        && domain.split('.').all(|label| {
            (1..=63).contains(&label.len())
                && !label.starts_with('-')
                && !label.ends_with('-')
                && label
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'-')
        })
}
