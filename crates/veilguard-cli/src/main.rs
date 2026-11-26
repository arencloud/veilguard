//! Development-only VeilGuard entry point. Never accepts or echoes payloads.

use std::process::ExitCode;
use veilguard_core::{Inspection, Mode, Obligation, decide};

fn main() -> ExitCode {
    let mut args = std::env::args_os().skip(1);
    let command = args.next();
    if args.next().is_some() {
        eprintln!("Expected one command; use --help. Input is not echoed.");
        return ExitCode::from(2);
    }
    match command.as_deref().and_then(|value| value.to_str()) {
        None | Some("--help" | "-h") => println!(
            "VeilGuard — development foundation\n\n\
             Usage: veilguard [--help | --version | demo]\n\n\
             demo evaluates a synthetic decision; it does not inspect traffic.\n\
             No detector, redactor, policy loader, or proxy adapter is implemented."
        ),
        Some("--version" | "-V") => println!("veilguard {}", env!("CARGO_PKG_VERSION")),
        Some("demo") => {
            let decision = decide(Mode::Enforce, Inspection::Incomplete, Obligation::Allow);
            println!(
                "Synthetic decision: {:?} (incomplete inspection)",
                decision.effective
            );
        }
        _ => {
            eprintln!("Unknown command; use --help. Input is not echoed.");
            return ExitCode::from(2);
        }
    }
    ExitCode::SUCCESS
}
