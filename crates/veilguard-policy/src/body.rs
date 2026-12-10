//! Bounded JSON field removal with original array positions and scalar spellings.
use crate::{BlockReason, Detector, Direction, Policy};
use BlockReason::InspectionRejected;
use serde::Deserialize;
use serde_json::value::RawValue;
use std::collections::BTreeSet;

const MAX_NODES: usize = 4096;
const SELECTOR_WORK: usize = 131_072;

#[cfg(not(feature = "lab-borrowed-strings"))]
type DecodedText<'a> = String;
#[cfg(feature = "lab-borrowed-strings")]
type DecodedText<'a> = std::borrow::Cow<'a, str>;

// Serde can borrow an unescaped string from the input slice. Escapes still
// require owned, decoded text for detectors, selectors and duplicate checks.
#[cfg(feature = "lab-borrowed-strings")]
#[derive(Deserialize)]
#[serde(transparent)]
struct BorrowedText<'a>(#[serde(borrow)] std::borrow::Cow<'a, str>);

/// A closed decision. No body, member name, path or parser diagnostic escapes.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Rejected;

impl Policy {
    /// Apply a matching rule to one complete JSON body. Publish only a successful result.
    pub fn redact(
        &self,
        target: &str,
        direction: Direction,
        media_type: &str,
        input: &[u8],
    ) -> Result<Vec<u8>, Rejected> {
        self.evaluate(target, direction, media_type, input)
            .map_err(|_| Rejected)
    }

    /// Evaluate a complete body and return an edited representation or a closed block category.
    pub fn evaluate(
        &self,
        target: &str,
        direction: Direction,
        media_type: &str,
        input: &[u8],
    ) -> Result<Vec<u8>, BlockReason> {
        let rule = self
            .rule(target, direction, media_type)
            .ok_or(InspectionRejected)?;
        self.evaluate_rule(rule, input)
    }

    fn evaluate_rule(&self, rule: &crate::Rule, input: &[u8]) -> Result<Vec<u8>, BlockReason> {
        let edits = &rule.removals;
        if input.len() > self.limits.max_body_bytes || edits.len() > self.limits.max_findings {
            return Err(InspectionRejected);
        }
        let mut parser = Parser {
            rest: input,
            detectors: &rule.block_on,
            output: Vec::with_capacity(input.len()),
            nodes: MAX_NODES,
            comparisons: SELECTOR_WORK,
            removed: 0,
            depth_limit: self.limits.max_json_depth,
        };
        let selectors: Vec<_> = edits.iter().map(Vec::as_slice).collect();
        parser.value(0, &selectors, true)?;
        if parser.peek().is_some()
            || parser.removed != edits.len()
            || parser.output.len() > input.len()
        {
            return Err(InspectionRejected);
        }
        // Verify the exact bytes that will be installed in the host buffer.
        serde_json::from_slice::<&RawValue>(&parser.output).map_err(|_| InspectionRejected)?;
        Ok(parser.output)
    }
}

#[cfg(feature = "lab-rule-reuse")]
impl crate::SelectedRule {
    /// Evaluate with the direction, edits, detectors and limits selected at admission.
    pub fn evaluate(&self, input: &[u8]) -> Result<Vec<u8>, BlockReason> {
        self.policy
            .evaluate_rule(&self.policy.rules[self.index], input)
    }
}

struct Parser<'a, 'p> {
    detectors: &'p [Detector],
    rest: &'a [u8],
    output: Vec<u8>,
    nodes: usize,
    comparisons: usize,
    removed: usize,
    depth_limit: usize,
}

impl<'a> Parser<'a, '_> {
    fn peek(&mut self) -> Option<u8> {
        while let [b' ' | b'\n' | b'\r' | b'\t', rest @ ..] = self.rest {
            self.rest = rest;
        }
        self.rest.first().copied()
    }

    fn take(&mut self, byte: u8) -> Result<(), BlockReason> {
        if self.peek() != Some(byte) {
            return Err(InspectionRejected);
        }
        self.rest = &self.rest[1..];
        Ok(())
    }

    fn token<T: Deserialize<'a>>(&mut self) -> Result<(&'a [u8], T), BlockReason> {
        let mut tokens = serde_json::Deserializer::from_slice(self.rest).into_iter::<T>();
        let value = tokens
            .next()
            .ok_or(InspectionRejected)?
            .map_err(|_| InspectionRejected)?;
        let (raw, rest) = self.rest.split_at(tokens.byte_offset());
        self.rest = rest;
        Ok((raw, value))
    }

    fn checked_string(&mut self) -> Result<(&'a [u8], DecodedText<'a>), BlockReason> {
        #[cfg(not(feature = "lab-borrowed-strings"))]
        let (raw, decoded) = self.token::<String>()?;
        #[cfg(feature = "lab-borrowed-strings")]
        let (raw, BorrowedText(decoded)) = self.token()?;
        if self
            .detectors
            .iter()
            .any(|detector| detector.matches(&decoded))
        {
            return Err(BlockReason::DetectorMatch);
        }
        Ok((raw, decoded))
    }

    fn value(&mut self, depth: usize, edits: &[&[String]], emit: bool) -> Result<(), BlockReason> {
        self.nodes = self.nodes.checked_sub(1).ok_or(InspectionRejected)?;
        let byte = self.peek().ok_or(InspectionRejected)?;
        match byte {
            b'{' | b'[' => {
                if depth >= self.depth_limit {
                    return Err(InspectionRejected);
                }
                self.container(byte, depth + 1, edits, emit)
            }
            _ => {
                let raw = match byte {
                    b'"' => self.checked_string()?.0,
                    b'-' | b'0'..=b'9' | b't' | b'f' | b'n' => self.token::<&RawValue>()?.0,
                    _ => return Err(InspectionRejected),
                };
                if emit {
                    self.output.extend_from_slice(raw);
                }
                Ok(())
            }
        }
    }

    fn children<'p>(
        &mut self,
        edits: &[&'p [String]],
        key: &str,
    ) -> Result<(bool, Vec<&'p [String]>), BlockReason> {
        let mut children = Vec::new();
        for edit in edits {
            let (first, rest) = edit.split_first().ok_or(InspectionRejected)?;
            let cost = 1 + key.len().min(first.len());
            self.comparisons = self
                .comparisons
                .checked_sub(cost)
                .ok_or(InspectionRejected)?;
            if first == key {
                if rest.is_empty() {
                    self.removed += 1;
                    return Ok((true, children));
                }
                children.push(rest);
            }
        }
        Ok((false, children))
    }

    fn container(
        &mut self,
        open: u8,
        depth: usize,
        edits: &[&[String]],
        emit: bool,
    ) -> Result<(), BlockReason> {
        let object = open == b'{';
        let close = if object { b'}' } else { b']' };
        self.take(open)?;
        if emit {
            self.output.push(open);
        }
        let mut keys = BTreeSet::new();
        let mut index = 0usize;
        let mut wrote_member = false;
        while self.peek() != Some(close) {
            if index != 0 {
                self.take(b',')?;
            }
            let (raw_key, remove, children) = if object {
                if self.peek() != Some(b'"') {
                    return Err(InspectionRejected);
                }
                let (raw, key) = self.checked_string()?;
                let (remove, children) = self.children(edits, &key)?;
                if !keys.insert(key) {
                    return Err(InspectionRejected);
                }
                self.take(b':')?;
                (Some(raw), remove, children)
            } else if edits.is_empty() {
                (None, false, Vec::new())
            } else {
                let (remove, children) = self.children(edits, &index.to_string())?;
                (None, remove, children)
            };
            let keep = emit && !remove;
            if keep {
                if wrote_member {
                    self.output.push(b',');
                }
                wrote_member = true;
                if let Some(raw) = raw_key {
                    self.output.extend_from_slice(raw);
                    self.output.push(b':');
                }
            }
            // Validate every subtree, including members selected for removal.
            self.value(depth, &children, keep)?;
            index += 1;
        }
        self.take(close)?;
        if emit {
            self.output.push(close);
        }
        Ok(())
    }
}
