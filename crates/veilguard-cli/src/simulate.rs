//! Offline body evaluation. Both successful and denied results omit payloads.
use serde::Deserialize;
use serde_json::value::RawValue;
use std::io::Read;
use std::process::ExitCode;
use veilguard_policy::{Direction, Policy};

// A JSON string can encode one input byte in up to six bytes, plus the policy and envelope.
const MAX_INPUT: usize = 6 * 65536 + 8192;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Simulation<'a> {
    #[serde(borrow)]
    policy: &'a RawValue,
    target: String,
    direction: Direction,
    content_type: String,
    body: String,
}

fn evaluate(bytes: &[u8]) -> Option<bool> {
    if bytes.iter().find(|c| !c.is_ascii_whitespace()) != Some(&b'{') {
        return None;
    }
    let case: Simulation = serde_json::from_slice(bytes).ok()?;
    let policy = Policy::compile(case.policy.get().as_bytes()).ok()?;
    Some(
        policy
            .redact(
                &case.target,
                case.direction,
                &case.content_type,
                case.body.as_bytes(),
            )
            .is_ok(),
    )
}

pub(crate) fn run(input: impl Read) -> ExitCode {
    let mut bytes = Vec::new();
    if input
        .take((MAX_INPUT + 1) as u64)
        .read_to_end(&mut bytes)
        .is_ok()
        && bytes.len() <= MAX_INPUT
    {
        match evaluate(&bytes) {
            Some(true) => {
                println!("Redact.");
                return ExitCode::SUCCESS;
            }
            Some(false) => {
                println!("Block.");
                return ExitCode::from(3);
            }
            None => (),
        }
    }
    eprintln!("Simulation input rejected.");
    ExitCode::from(2)
}
