//! Static preflight for one selected HTTP chain, never an activation certificate.

use serde::Deserialize;
use serde_json::value::RawValue;
use std::{collections::HashSet, io::Read, process::ExitCode};
use veilguard_wasm::{
    config::Config,
    pair::{Binding, Role, State},
};

const MAX_BYTES: usize = 262144;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Input {
    pair_names: [String; 2],
    http_filters: Vec<Filter>,
    extensions: Vec<Extension>,
}

#[derive(Deserialize)]
struct Filter {
    name: String,
    typed_config: Option<Box<RawValue>>,
    config_discovery: Option<Discovery>,
    #[serde(default)]
    disabled: bool,
    #[serde(default)]
    is_optional: bool,
}

#[derive(Deserialize)]
struct Discovery {
    default_config: Option<Box<RawValue>>,
    #[serde(default)]
    apply_default_config_without_warming: bool,
}

#[derive(Deserialize)]
struct Extension {
    name: String,
    typed_config: Box<RawValue>,
}

#[derive(Deserialize)]
struct Wasm {
    config: Plugin,
}

#[derive(Deserialize)]
struct Plugin {
    configuration: Guest,
}

#[derive(Deserialize)]
struct Guest {
    #[serde(rename = "@type")]
    type_url: String,
    value: String,
}

#[derive(Default, Debug)]
struct Checks {
    ordered_adjacent: bool,
    resources_resolved: bool,
    host_contract: bool,
    policies_match: bool,
}

impl Checks {
    fn passed(&self) -> bool {
        self.ordered_adjacent
            && self.resources_resolved
            && self.host_contract
            && self.policies_match
    }
}

fn resolve<'a>(input: &'a Input, filter: &'a Filter) -> Option<&'a RawValue> {
    if filter.disabled || filter.is_optional {
        return None;
    }
    match (&filter.typed_config, &filter.config_discovery) {
        (Some(config), None) => Some(config),
        (None, Some(discovery))
            if discovery.default_config.is_none()
                && !discovery.apply_default_config_without_warming =>
        {
            input
                .extensions
                .iter()
                .find(|extension| extension.name == filter.name)
                .map(|extension| extension.typed_config.as_ref())
        }
        _ => None,
    }
}

fn policy(raw: &RawValue) -> Result<Config, ()> {
    let wasm: Wasm = serde_json::from_str(raw.get()).map_err(|_| ())?;
    if wasm.config.configuration.type_url != "type.googleapis.com/google.protobuf.StringValue" {
        return Err(());
    }
    Config::parse_for_review(wasm.config.configuration.value.as_bytes()).map_err(|_| ())
}

fn inspect(bytes: &[u8]) -> Result<Checks, ()> {
    if bytes.len() > MAX_BYTES {
        return Err(());
    }
    let input: Input = serde_json::from_slice(bytes).map_err(|_| ())?;
    if input.pair_names.iter().any(String::is_empty) || input.pair_names[0] == input.pair_names[1] {
        return Err(());
    }
    let mut names = HashSet::new();
    if input
        .http_filters
        .iter()
        .any(|filter| !names.insert(&filter.name))
    {
        return Err(());
    }
    names.clear();
    if input
        .extensions
        .iter()
        .any(|extension| !names.insert(&extension.name))
    {
        return Err(());
    }
    let mut checks = Checks::default();
    let indices: Vec<_> = input
        .pair_names
        .iter()
        .filter_map(|name| {
            input
                .http_filters
                .iter()
                .position(|filter| &filter.name == name)
        })
        .collect();
    let [front, back] = indices.as_slice() else {
        return Ok(checks);
    };
    checks.ordered_adjacent = *back == front + 1;
    let (Some(first), Some(second)) = (
        resolve(&input, &input.http_filters[*front]),
        resolve(&input, &input.http_filters[*back]),
    ) else {
        return Ok(checks);
    };
    checks.resources_resolved = true;
    let hosts = [
        crate::host_check::inspect(first.get().as_bytes())?,
        crate::host_check::inspect(second.get().as_bytes())?,
    ];
    checks.host_contract = hosts
        .iter()
        .all(|host| host.fail_closed && host.v8_runtime_selected && host.local_file_code);
    let (first, second) = (policy(first)?, policy(second)?);
    if first.pair.as_ref().map(|pair| pair.role) == Some(Role::Front)
        && second.pair.as_ref().map(|pair| pair.role) == Some(Role::Back)
        && let (Some(first), Some(second)) = (Binding::new(&first), Binding::new(&second))
    {
        checks.policies_match = first.record(State::Inspecting) == second.record(State::Inspecting);
    }
    Ok(checks)
}

pub(crate) fn run(input: impl Read) -> ExitCode {
    let mut bytes = Vec::new();
    if input
        .take((MAX_BYTES + 1) as u64)
        .read_to_end(&mut bytes)
        .is_err()
    {
        eprintln!("Pair check input unreadable; no input was printed.");
        return ExitCode::from(2);
    }
    let Ok(checks) = inspect(&bytes) else {
        eprintln!(
            "Expected a valid selected-chain document, at most 256 KiB; no input was printed."
        );
        return ExitCode::from(2);
    };
    println!(
        "{{\"ordered_adjacent\":{},\"resources_resolved\":{},\"host_contract\":{},\"policies_match\":{},\"artifact_verified\":false,\"identity_verified\":false,\"deployment_certified\":false}}",
        checks.ordered_adjacent,
        checks.resources_resolved,
        checks.host_contract,
        checks.policies_match
    );
    if checks.passed() {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(3)
    }
}
