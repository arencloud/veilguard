//! Payload-free decision contracts for VeilGuard.
//!
//! This foundation does not detect sensitive data, redact bytes, authenticate
//! identities, or enforce traffic. Adapters must establish inspection completeness
//! and execute the returned obligation before forwarding any protected bytes.

/// Whether a route enforces decisions or deliberately observes traffic only.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Mode {
    /// Apply the decision, blocking incomplete inspection.
    Enforce,
    /// Forward traffic unchanged; this mode does not prevent disclosure.
    Observe,
}

/// The strongest obligation selected by a future policy evaluator.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Obligation {
    /// Forward after complete inspection.
    Allow,
    /// Forward and emit a payload-free audit event.
    Audit,
    /// Require successful transformation and validation before forwarding.
    Redact,
    /// Do not forward protected bytes.
    Block,
}

/// Whether the adapter has completely inspected the protected message.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Inspection {
    /// Parsing, limits, identity, policy, and detector checks all succeeded.
    Complete,
    /// Any required check failed, was unsupported, or was not performed.
    Incomplete,
}

/// Metadata-only outcome; it deliberately cannot hold payloads or identities.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Decision {
    /// The action the adapter must actually perform.
    pub effective: Obligation,
    /// The action that enforcement mode would require.
    pub would_enforce: Obligation,
}

/// Resolve mode and completeness without inspecting or retaining a payload.
///
/// `Redact` is an obligation, never permission to release the original message.
/// A transformation failure must be handled as incomplete inspection.
#[must_use]
pub const fn decide(mode: Mode, inspection: Inspection, selected: Obligation) -> Decision {
    let would_enforce = match inspection {
        Inspection::Complete => selected,
        Inspection::Incomplete => Obligation::Block,
    };
    let effective = match mode {
        Mode::Enforce => would_enforce,
        Mode::Observe => Obligation::Audit,
    };
    Decision {
        effective,
        would_enforce,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ACTIONS: [Obligation; 4] = [
        Obligation::Allow,
        Obligation::Audit,
        Obligation::Redact,
        Obligation::Block,
    ];

    #[test]
    fn incomplete_enforcement_always_blocks() {
        for selected in ACTIONS {
            let decision = decide(Mode::Enforce, Inspection::Incomplete, selected);
            assert_eq!(decision.effective, Obligation::Block);
            assert_eq!(decision.would_enforce, Obligation::Block);
        }
    }

    #[test]
    fn complete_enforcement_preserves_every_obligation() {
        for selected in ACTIONS {
            let decision = decide(Mode::Enforce, Inspection::Complete, selected);
            assert_eq!(decision.effective, selected);
            assert_eq!(decision.would_enforce, selected);
        }
    }

    #[test]
    fn observation_never_claims_to_enforce() {
        for selected in ACTIONS {
            for inspection in [Inspection::Complete, Inspection::Incomplete] {
                let decision = decide(Mode::Observe, inspection, selected);
                assert_eq!(decision.effective, Obligation::Audit);
                assert_eq!(
                    decision.would_enforce,
                    decide(Mode::Enforce, inspection, selected).effective
                );
            }
        }
    }
}
