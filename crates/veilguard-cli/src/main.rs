//! Development tools. Host configuration is read locally and never echoed.

mod host_check;
mod pair_check;
mod simulate;
mod tls_check;

use std::process::ExitCode;
use veilguard_core::{Inspection, Mode, Obligation, decide};

fn policy_check(input: impl std::io::Read) -> ExitCode {
    use std::io::Read;
    let mut bytes = Vec::new();
    if input
        .take((veilguard_policy::MAX_POLICY_BYTES + 1) as u64)
        .read_to_end(&mut bytes)
        .is_err()
        || veilguard_policy::Policy::compile(&bytes).is_err()
    {
        eprintln!("Policy rejected.");
        return ExitCode::from(2);
    }
    println!("Policy compiled.");
    ExitCode::SUCCESS
}

fn main() -> ExitCode {
    let mut args = std::env::args_os().skip(1);
    let command = args.next();
    let option = args.next();
    let event_output = command.as_deref().is_some_and(|s| s == "simulate")
        && option.as_deref().is_some_and(|s| s == "--event");
    if (option.is_some() && !event_output) || args.next().is_some() {
        eprintln!("Expected one command; use --help. Input is not echoed.");
        return ExitCode::from(2);
    }
    match command.as_deref().and_then(|value| value.to_str()) {
        None | Some("--help" | "-h") => println!(
            "VeilGuard — experimental host tools\n\n\
             Usage: veilguard [--help | --version | demo | host-check | pair-check | tls-check | policy-check | simulate]\n\n\
             demo evaluates a synthetic decision; it does not inspect traffic.\n\
             simulate reads a JSON case from stdin. Add --event for versioned decision JSON.\n\
             policy-check compiles a bounded JSON policy from stdin.\n\
             host-check reads one Envoy HTTP Wasm typed_config JSON from stdin.\n\
             pair-check reads a selected HTTP chain and its ECDS resources.\n\
             tls-check reviews a selected mandatory client-TLS trust context.\n\
             It emits fixed capability checks, never configuration values.\n\
             Passing checks do not certify attachment, identity, or protection.\n\
             JSON field removal is experimental."
        ),
        Some("simulate") => return simulate::run(std::io::stdin().lock(), event_output),
        Some("policy-check") => return policy_check(std::io::stdin().lock()),
        Some("host-check") => return host_check::run(std::io::stdin().lock()),
        Some("pair-check") => return pair_check::run(std::io::stdin().lock()),
        Some("tls-check") => return tls_check::run(std::io::stdin().lock()),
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
