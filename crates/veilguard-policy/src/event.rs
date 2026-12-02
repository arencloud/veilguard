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
