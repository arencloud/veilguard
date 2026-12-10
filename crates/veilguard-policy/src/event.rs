//! Closed, versioned events shared by the simulator and paired host adapter.
use crate::Direction;
use std::fmt;

/// A fixed block category suitable for private operational telemetry.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum BlockReason {
    /// Scope, input, or inspection limits prevented an approved edit.
    InspectionRejected,
    /// A configured detector matched an original JSON string or member name.
    DetectorMatch,
    /// The host did not complete enforcement before the configured deadline.
    Timeout,
    /// A host, identity, pairing, or buffer operation prevented release.
    EnforcementFailed,
}

/// A decision record that cannot contain input values, identities, or arbitrary labels.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct DecisionEvent {
    direction: Direction,
    result: Result<(), BlockReason>,
}

impl DecisionEvent {
    /// Construct a record from the message direction and the completed decision.
    pub fn new(direction: Direction, result: Result<(), BlockReason>) -> Self {
        Self { direction, result }
    }

    /// Borrow the versioned success record for a completed edit.
    pub const fn fields_removed_json(direction: Direction) -> &'static str {
        match direction {
            Direction::Request => {
                r#"{"schema_version":"v1alpha1","action":"redact","direction":"request","reason":"fields_removed"}"#
            }
            Direction::Response => {
                r#"{"schema_version":"v1alpha1","action":"redact","direction":"response","reason":"fields_removed"}"#
            }
        }
    }
}

impl fmt::Display for DecisionEvent {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let direction = match self.direction {
            Direction::Request => "request",
            Direction::Response => "response",
        };
        let (action, reason) = match self.result {
            Ok(()) => ("redact", "fields_removed"),
            Err(BlockReason::InspectionRejected) => ("block", "inspection_rejected"),
            Err(BlockReason::DetectorMatch) => ("block", "detector_match"),
            Err(BlockReason::Timeout) => ("block", "timeout"),
            Err(BlockReason::EnforcementFailed) => ("block", "enforcement_failed"),
        };
        write!(
            f,
            r#"{{"schema_version":"v1alpha1","action":"{action}","direction":"{direction}","reason":"{reason}"}}"#
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn borrowed_success_records_match_the_canonical_formatter_byte_for_byte() {
        for side in [Direction::Request, Direction::Response] {
            assert_eq!(
                DecisionEvent::fields_removed_json(side),
                DecisionEvent::new(side, Ok(())).to_string()
            );
        }
    }
}
