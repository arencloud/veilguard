//! Thin host adapter. All errors are fixed codes; no payload or identity logging.

use crate::config::{Config, Direction, IdentitySource, MAX_CONFIG_BYTES, Mode};
#[cfg(feature = "lab-header-timing")]
use crate::header_timing as snapshot_checks;
#[cfg(not(feature = "lab-header-timing"))]
use crate::headers as snapshot_checks;
#[cfg(feature = "lab-hostcalls")]
use crate::hostcall_profile as hostcalls;
use crate::identity::is_spiffe_id;
use crate::pair::{self, Binding, Role, State};
use crate::stream::{Outcome, Stream};
#[cfg(not(feature = "lab-hostcalls"))]
use proxy_wasm::hostcalls;
use proxy_wasm::traits::{Context, HttpContext, RootContext};
use proxy_wasm::types::{Action, BufferType, ContextType, MapType};
use std::cell::{Cell, RefCell};
use std::collections::BTreeMap;
use std::rc::Rc;
use std::time::{Duration, SystemTime};
use veilguard_policy::{BlockReason, DecisionEvent};

const DENIAL: &[u8] = b"veilguard: blocked\n";

proxy_wasm::main!({
    // The SDK installs a panic logger by default. Never log panic arguments.
    std::panic::set_hook(Box::new(|_| {}));
    proxy_wasm::set_root_context(|id| Box::new(Root::new(id)));
});

#[derive(Default)]
struct Slot {
    decision_events: bool,
    deadline: Cell<Option<SystemTime>>,
    blocked: Cell<bool>,
    response: Cell<bool>,
    binding: Option<Binding>,
    holding: Cell<bool>,
    released: Cell<bool>,
    headers_passed: Cell<bool>,
}

type Slots = Rc<RefCell<BTreeMap<u32, Rc<Slot>>>>;

struct Root {
    #[cfg(feature = "lab-wakeup")]
    wakeup: crate::wakeup::Queue,
    id: u32,
    config: Option<Rc<Config>>,
    slots: Slots,
}

impl Root {
    fn new(id: u32) -> Self {
        Self {
            #[cfg(feature = "lab-wakeup")]
            wakeup: Default::default(),
            id,
            config: None,
            slots: Rc::default(),
        }
    }

    fn check_pending(id: u32, slot: &Slot, _source: Release) {
        let Some(deadline) = slot.deadline.get() else {
            return;
        };
        if slot.blocked.get() || hostcalls::set_effective_context(id).is_err() {
            return;
        }
        let response = slot.response.get();
        if slot.binding.is_some() && pair_aborted() {
            slot.deadline.set(None);
            slot.blocked.set(true);
            return;
        }
        let approved = slot.holding.get()
            && slot
                .binding
                .as_ref()
                .is_some_and(|binding| pair_matches(binding, response, false, State::Approved));
        #[cfg(all(feature = "lab-wakeup", feature = "lab-faults"))]
        if matches!(_source, Release::Queue { .. }) && !approved {
            crate::wakeup::record_early_hint();
        }
        // Read this slot's clock after checking approval. A batch of pending
        // slots can span a deadline even when its first slot was still timely.
        if hostcalls::get_current_time().map_or(true, |now| deadline <= now) {
            slot.deadline.set(None);
            slot.blocked.set(true);
            deny_slot(slot, "timeout", BlockReason::Timeout);
            return;
        }
        if approved {
            slot.deadline.set(None);
            slot.holding.set(false);
            slot.released.set(true);
            #[cfg(feature = "lab-timing")]
            let timing = slot
                .decision_events
                .then(|| crate::timing::at_release(response, _source))
                .flatten();
            let result = if response {
                hostcalls::resume_http_response()
            } else {
                hostcalls::resume_http_request()
            };
            if result.is_err() {
                slot.blocked.set(true);
                deny_slot(slot, "pair-state", BlockReason::EnforcementFailed);
            } else if slot.decision_events {
                emit_event(response, Ok(()));
                #[cfg(feature = "lab-timing")]
                if let Some(sample) = timing {
                    sample.record(response, _source.name());
                }
            }
        }
    }
}

// Disable outgoing-call helpers in both application contexts. The SDK's internal
// fallback NoopRoot still retains these imports: this is not a capability sandbox.
macro_rules! local_context {
    ($context:ty) => {
        impl Context for $context {
            fn dispatch_http_call(
                &self,
                _: &str,
                _: Vec<(&str, &str)>,
                _: Option<&[u8]>,
                _: Vec<(&str, &str)>,
                _: Duration,
            ) -> Result<u32, proxy_wasm::types::Status> {
                Err(proxy_wasm::types::Status::BadArgument)
            }
            fn dispatch_grpc_call(
                &self,
                _: &str,
                _: &str,
                _: &str,
                _: Vec<(&str, &[u8])>,
                _: Option<&[u8]>,
                _: Duration,
            ) -> Result<u32, proxy_wasm::types::Status> {
                Err(proxy_wasm::types::Status::BadArgument)
            }
            fn open_grpc_stream(
                &self,
                _: &str,
                _: &str,
                _: &str,
                _: Vec<(&str, &[u8])>,
            ) -> Result<u32, proxy_wasm::types::Status> {
                Err(proxy_wasm::types::Status::BadArgument)
            }
        }
    };
}

local_context!(Root);

impl RootContext for Root {
    fn on_configure(&mut self, size: usize) -> bool {
        self.config = None;
        // Accept the VM with a deny-only guard on invalid policy. Returning false
        // can NACK an xDS update and leave an earlier filter-free listener active.
        if size == 0 || size > MAX_CONFIG_BYTES {
            return true;
        }
        let Ok(Some(bytes)) = hostcalls::get_buffer(BufferType::PluginConfiguration, 0, size)
        else {
            return true;
        };
        let Ok(config) = Config::parse(&bytes) else {
            return true;
        };
        let tick_ms = if config.pair.is_some() { 10 } else { 100 };
        #[cfg(feature = "lab-fast-poll")]
        let tick_ms = if config.mode == Mode::JsonRemoval {
            1
        } else {
            tick_ms
        };
        if hostcalls::set_tick_period(Duration::from_millis(tick_ms)).is_err() {
            return true;
        }
        self.config = Some(Rc::new(config));
        true
    }

    fn get_type(&self) -> Option<ContextType> {
        Some(ContextType::HttpContext)
    }

    fn create_http_context(&self, id: u32) -> Option<Box<dyn HttpContext>> {
        let limit = self.config.as_ref().map_or(0, |c| c.max_active_streams);
        let slot = Rc::new(Slot {
            decision_events: self
                .config
                .as_ref()
                .is_some_and(|c| c.mode == Mode::JsonRemoval),
            binding: self.config.as_ref().and_then(|c| Binding::new(c)),
            ..Slot::default()
        });
        let registered = self.slots.borrow().len() < limit;
        if registered {
            self.slots.borrow_mut().insert(id, slot.clone());
        } else {
            slot.blocked.set(true);
        }
        let body_limit = self.config.as_ref().map_or(0, |c| c.max_body_bytes);
        Some(Box::new(Http {
            #[cfg(feature = "lab-wakeup")]
            wakeup: self.wakeup.clone(),
            id,
            config: self.config.clone(),
            slot,
            slots: self.slots.clone(),
            registered,
            #[cfg(any(not(feature = "lab-rule-reuse"), feature = "lab-fixed-body"))]
            path: String::new(),
            #[cfg(feature = "lab-rule-reuse")]
            selected: [None, None],
            request: Stream::new(body_limit),
            response: Stream::new(body_limit),
        }))
    }

    #[cfg(feature = "lab-wakeup")]
    fn on_queue_ready(&mut self, token: u32) {
        let Some(source) = Release::for_queue(&self.wakeup, token) else {
            return;
        };
        let Some(id) = crate::wakeup::next(token) else {
            return;
        };
        let slot = self.slots.borrow().get(&id).cloned();
        if let Some(slot) = slot
            && slot.holding.get()
        {
            Self::check_pending(id, &slot, source);
            hostcalls::set_effective_context(self.id).expect("VG_CONTEXT");
        }
    }

    fn on_tick(&mut self) {
        // Collect before host calls: a local reply can trigger stream deletion.
        let pending: Vec<_> = self
            .slots
            .borrow()
            .iter()
            .filter(|(_, slot)| slot.deadline.get().is_some())
            .map(|(id, slot)| (*id, slot.clone()))
            .collect();
        for (id, slot) in pending {
            Self::check_pending(id, &slot, Release::Tick);
        }
        hostcalls::set_effective_context(self.id).expect("VG_CONTEXT");
        #[cfg(any(feature = "lab-hostcalls", feature = "lab-body-timing"))]
        crate::body_calls::flush();
        #[cfg(feature = "lab-header-timing")]
        crate::header_timing::flush();
    }
}

struct Http {
    #[cfg(feature = "lab-wakeup")]
    wakeup: crate::wakeup::Queue,
    id: u32,
    config: Option<Rc<Config>>,
    slot: Rc<Slot>,
    slots: Slots,
    registered: bool,
    #[cfg(any(not(feature = "lab-rule-reuse"), feature = "lab-fixed-body"))]
    path: String,
    #[cfg(feature = "lab-rule-reuse")]
    selected: [Option<veilguard_policy::SelectedRule>; 2],
    request: Stream,
    response: Stream,
}

impl Drop for Http {
    fn drop(&mut self) {
        if self.registered {
            self.slots.borrow_mut().remove(&self.id);
        }
    }
}

local_context!(Http);

fn pair_aborted() -> bool {
    property(vec![pair::ABORT]).as_deref() == Some(b"1")
}

fn mark_pair_abort(slot: &Slot) {
    if slot.binding.is_some() {
        hostcalls::set_property(vec![pair::ABORT], Some(b"1")).expect("VG_PAIR");
    }
}

fn emit_event(response: bool, result: Result<(), BlockReason>) {
    let direction = policy_direction(response);
    #[cfg(feature = "lab-success-event")]
    if result.is_ok() {
        let _ = hostcalls::log(
            proxy_wasm::types::LogLevel::Info,
            DecisionEvent::fields_removed_json(direction),
        );
        return;
    }
    let event = DecisionEvent::new(direction, result);
    let _ = hostcalls::log(proxy_wasm::types::LogLevel::Info, &event.to_string());
}

fn deny_slot(slot: &Slot, reason: &'static str, category: BlockReason) {
    // The pair's stream-local abort flag also covers reentrant local replies.
    let first_denial = slot.decision_events && !pair_aborted();
    mark_pair_abort(slot);
    if first_denial {
        emit_event(slot.response.get(), Err(category));
    }
    if slot.response.get() && slot.binding.is_some() && slot.headers_passed.get() {
        // The response inspector no longer owns a headers map after Continue.
        // SDK set_map panics on BadArgument instead of returning Err; attempting
        // it would poison unrelated streams in the same VM. Reset this stream.
        hostcalls::reset_http_response().expect("VG_RESET");
    } else {
        deny_host(slot.response.get(), reason);
    }
}

fn pair_matches(binding: &Binding, response: bool, holder: bool, state: State) -> bool {
    property(vec![pair::key(response, holder)]).as_deref() == Some(binding.record(state).as_slice())
}

fn deny_host(response: bool, reason: &'static str) {
    if response {
        // Erase the held original response headers before constructing a denial.
        if hostcalls::set_map(MapType::HttpResponseHeaders, vec![(":status", "403")]).is_err() {
            hostcalls::reset_http_response().expect("VG_RESET");
            return;
        }
    }
    if hostcalls::send_http_response(
        403,
        vec![
            ("content-type", "text/plain"),
            ("cache-control", "no-store"),
            ("x-veilguard-reason", reason),
        ],
        Some(DENIAL),
    )
    .is_err()
    {
        if response {
            hostcalls::reset_http_response().expect("VG_RESET");
        } else {
            hostcalls::reset_http_request().expect("VG_RESET");
        }
    }
}

fn property(path: Vec<&str>) -> Option<Vec<u8>> {
    hostcalls::get_property(path).ok().flatten()
}

fn verified_peer(source: IdentitySource) -> bool {
    match source {
        IdentitySource::DownstreamTls => {
            property(vec!["connection", "mtls"]).as_deref() == Some(&[1])
                && property(vec!["connection", "peer_certificate_valid"]).as_deref() == Some(&[1])
                && property(vec!["connection", "uri_san_peer_certificate"])
                    .is_some_and(|san| is_spiffe_id(&san))
        }
        IdentitySource::IstioPeerPrincipal => {
            // Istio writes this at authenticated HBONE termination and propagates
            // it to the internal HTTP listener. No header or metadata fallback.
            // Correct provenance requires a reviewed waypoint configuration.
            property(vec!["filter_state", "io.istio.peer_principal"])
                .is_some_and(|principal| is_spiffe_id(&principal))
        }
        IdentitySource::ValidatedMtlsListener => {
            // Explicitly selected host trust contract, never an automatic fallback.
            // The active listener MUST require client certificates, validate their
            // chain against the approved CA, and reject untrusted certificates.
            // On resumed sessions Envoy preserves the authenticated peer identity
            // but its per-handshake peer_certificate_valid flag can be false.
            // Certificate presence alone is NOT proof of a correctly configured
            // listener: tls-check and negative wire probes are mandatory.
            property(vec!["connection", "mtls"]).as_deref() == Some(&[1])
                && property(vec!["connection", "uri_san_peer_certificate"])
                    .is_some_and(|san| is_spiffe_id(&san))
        }
    }
}

// Fault-build instrumentation only: a fixed counter proves that this request
// reached the selected fault branch. Host runtime evidence is required as well;
// a marker by itself does not establish that a VM actually failed.
#[cfg(feature = "lab-faults")]
fn record_lab_fault(role: Option<Role>, memory: bool) -> bool {
    let name = match (role, memory) {
        (Some(Role::Front), false) => "veilguard.lab.front.trap_attempts",
        (Some(Role::Front), true) => "veilguard.lab.front.memory_attempts",
        (Some(Role::Back), false) => "veilguard.lab.back.trap_attempts",
        (Some(Role::Back), true) => "veilguard.lab.back.memory_attempts",
        (None, false) => "veilguard.lab.single.trap_attempts",
        (None, true) => "veilguard.lab.single.memory_attempts",
    };
    hostcalls::define_metric(proxy_wasm::types::MetricType::Counter, name)
        .and_then(|id| hostcalls::increment_metric(id, 1))
        .is_ok()
}

#[cfg(feature = "replacement-probe")]
const PROBE_INPUT: &[u8] =
    br#"{"customer":{"name":"Example","email":"demo@example.invalid"},"count":2}"#;
#[cfg(feature = "replacement-probe")]
const PROBE_OUTPUT: &[u8] = br#"{"customer":{"name":"Example"},"count":2}"#;

fn edits_body(mode: Mode) -> bool {
    #[cfg(feature = "replacement-probe")]
    if mode == Mode::ReplacementProbe {
        return true;
    }
    mode == Mode::JsonRemoval
}

fn policy_direction(response: bool) -> veilguard_policy::Direction {
    if response {
        veilguard_policy::Direction::Response
    } else {
        veilguard_policy::Direction::Request
    }
}

impl Http {
    fn protected(&self, response: bool) -> bool {
        self.config.as_ref().is_none_or(|config| {
            matches!(
                (config.direction, response),
                (Direction::Both, _) | (Direction::Request, false) | (Direction::Response, true)
            )
        })
    }

    fn deny(&mut self, response: bool, reason: &'static str) -> Action {
        let category = match reason {
            "headers" | "scope" | "body-size" | "response-rejected" => {
                BlockReason::InspectionRejected
            }
            "timeout" => BlockReason::Timeout,
            _ => BlockReason::EnforcementFailed,
        };
        self.deny_with(response, reason, category)
    }

    fn deny_with(&mut self, response: bool, reason: &'static str, category: BlockReason) -> Action {
        self.request.deny();
        self.response.deny();
        self.slot.deadline.set(None);
        self.slot.blocked.set(true);
        self.slot.response.set(response);
        deny_slot(&self.slot, reason, category);
        Action::Pause
    }

    fn inspecting(&self, response: bool) -> bool {
        self.config
            .as_ref()
            .and_then(|c| c.pair.as_ref())
            .is_none_or(|pair| (pair.role == Role::Front) != response)
    }

    fn headers(&mut self, response: bool, end: bool, prechecked: Option<bool>) -> Action {
        self.slot.headers_passed.set(false);
        if self.slot.blocked.get() {
            return self.deny(response, "incomplete");
        }
        let Some(config) = self.config.clone() else {
            return self.deny(response, "incomplete");
        };
        if config.mode == Mode::Deny {
            return self.deny(response, "deny-mode");
        }
        let map = if response {
            MapType::HttpResponseHeaders
        } else {
            MapType::HttpRequestHeaders
        };
        // HTTP field values may contain non-UTF-8 octets. The SDK's String
        // accessor unwraps UTF-8 and can panic an entire VM; inspect bytes.
        let supported = if config.mode == Mode::JsonRemoval {
            prechecked.unwrap_or_else(|| {
                hostcalls::get_map_bytes(map).is_ok_and(|fields| {
                    crate::headers::supports_removal(fields, response, config.max_body_bytes)
                })
            })
        } else {
            let get = |name| hostcalls::get_map_value_bytes(map, name).ok().flatten();
            get("content-type").is_some_and(|v| v.eq_ignore_ascii_case(b"application/json"))
                && get("content-encoding").is_none()
                && get("content-length").is_none_or(|v| {
                    crate::headers::bounded_length(&v, config.max_body_bytes).is_some()
                })
        };
        let stream = if response {
            &mut self.response
        } else {
            &mut self.request
        };
        if stream.headers(supported, end) == Outcome::Deny {
            return self.deny(response, "headers");
        }
        self.slot.response.set(response);
        let now = hostcalls::get_current_time().expect("VG_CLOCK");
        self.slot
            .deadline
            .set(now.checked_add(Duration::from_millis(config.buffer_timeout_ms)));
        if self.slot.deadline.get().is_none() {
            return self.deny(response, "incomplete");
        }
        if let Some(binding) = &self.slot.binding {
            let inspector = self.inspecting(response);
            if !inspector && !pair_matches(binding, response, false, State::Inspecting) {
                return self.deny(response, "pair-mismatch");
            }
            // Only edit the original map while this callback still owns it.
            if inspector && edits_body(config.mode) {
                if response
                    && config.mode == Mode::JsonRemoval
                    && hostcalls::set_map_value(map, "cache-control", Some("no-store")).is_err()
                {
                    return self.deny(response, "header-edit");
                }
                for name in [
                    "content-length",
                    "etag",
                    "digest",
                    "content-digest",
                    "repr-digest",
                    "content-md5",
                ] {
                    if hostcalls::remove_map_value(map, name).is_err() {
                        return self.deny(response, "header-edit");
                    }
                }
            }
            #[cfg(feature = "lab-header-control")]
            if !inspector && config.early_headers() {
                let record = binding.record(State::ForwardingHeaders);
                if hostcalls::set_property(vec![pair::key(response, true)], Some(&record)).is_err()
                {
                    return self.deny(response, "pair-state");
                }
                self.slot.deadline.set(None);
                self.slot.released.set(true);
                self.slot.headers_passed.set(true);
                return Action::Continue;
            }
            let record = binding.record(if inspector {
                State::Inspecting
            } else {
                State::Holding
            });
            if hostcalls::set_property(vec![pair::key(response, !inspector)], Some(&record))
                .is_err()
            {
                return self.deny(response, "pair-state");
            }
            #[cfg(feature = "lab-wakeup")]
            if !inspector
                && config.mode == Mode::JsonRemoval
                && let Some(pair) = &config.pair
                && let Some(token) = *self
                    .wakeup
                    .get_or_init(|| crate::wakeup::register(pair.role))
            {
                #[cfg(feature = "lab-faults")]
                let early_only = config.lab_fault.as_deref() == Some("early_wakeup_only");
                #[cfg(not(feature = "lab-faults"))]
                let early_only = false;
                if early_only {
                    // Duplicate premature notifications; omit the real destination
                    // so a later valid approval must use the watchdog.
                    for _ in 0..2 {
                        let _ =
                            hostcalls::enqueue_shared_queue(token, Some(&self.id.to_le_bytes()));
                    }
                } else {
                    crate::wakeup::listen(response, token, self.id);
                }
            }
            self.slot.holding.set(!inspector);
            self.slot.released.set(false);
            // Safe only with the companion present later in this direction's
            // chain. Pair installation/ordering is a separate deployment gate.
            if inspector {
                self.slot.headers_passed.set(true);
                return Action::Continue;
            }
        }
        Action::Pause
    }

    fn body(&mut self, response: bool, size: usize, end: bool) -> Action {
        if self.slot.blocked.get() {
            return Action::Pause;
        }
        if self
            .config
            .as_ref()
            .is_some_and(|c| c.mode == Mode::CompileOnly)
        {
            // A complete compiler pair denies during request headers.
            return self.deny(response, "incomplete");
        }
        if let Some(binding) = &self.slot.binding {
            if !self.inspecting(response) {
                return if self.slot.released.get() {
                    Action::Continue
                } else {
                    Action::Pause
                };
            }
            let expected = State::Holding;
            #[cfg(feature = "lab-header-control")]
            let expected = if self.config.as_ref().is_some_and(|c| c.early_headers()) {
                State::ForwardingHeaders
            } else {
                expected
            };
            if !pair_matches(binding, response, true, expected) {
                return self.deny(response, "pair-missing");
            }
            if self.slot.deadline.get().is_none_or(|deadline| {
                hostcalls::get_current_time().map_or(true, |now| now >= deadline)
            }) {
                return self.deny(response, "timeout");
            }
        }
        let stream = if response {
            &mut self.response
        } else {
            &mut self.request
        };
        let Some(config) = self.config.as_ref() else {
            return self.deny(response, "incomplete");
        };
        let expected: Option<&[u8]> = match config.mode {
            Mode::JsonRemoval => None,
            #[cfg(feature = "replacement-probe")]
            Mode::ReplacementProbe => Some(PROBE_INPUT),
            _ => Some(crate::config::FIXTURE),
        };
        if stream.progress_for_length(size, end, expected.map(<[u8]>::len)) == Outcome::Deny {
            return self.deny(response, "body-size");
        }
        if !end {
            return Action::Pause;
        }
        let buffer = if response {
            BufferType::HttpResponseBody
        } else {
            BufferType::HttpRequestBody
        };
        let Ok(Some(bytes)) = crate::body_calls::read_input(buffer, 0, size) else {
            return self.deny(response, "incomplete");
        };
        if bytes.len() != size || expected.is_some_and(|fixture| fixture != bytes) {
            return self.deny(response, "fixture-mismatch");
        }
        #[cfg(feature = "lab-timing")]
        let mut inspection_us = None;
        let edited;
        let output = match config.mode {
            #[cfg(feature = "lab-fixed-body")]
            Mode::JsonRemoval if let Some(fixture) = &config.fixed_body => {
                let lookup = || fixture.replacement(&self.path, &bytes);
                #[cfg(feature = "lab-fixed-body-timing")]
                let lookup = || crate::fixed_body::timed(response, "fixed", lookup);
                let Some(output) = lookup() else {
                    return self.deny_with(
                        response,
                        "json-rejected",
                        BlockReason::InspectionRejected,
                    );
                };
                Some(output)
            }
            Mode::JsonRemoval => {
                #[cfg(not(feature = "lab-rule-reuse"))]
                let Some(policy) = &config.policy else {
                    return self.deny(response, "incomplete");
                };
                #[cfg(feature = "lab-timing")]
                let started = crate::timing::now_us();
                #[cfg(not(feature = "lab-rule-reuse"))]
                let evaluate = || {
                    policy.evaluate(
                        &self.path,
                        policy_direction(response),
                        "application/json",
                        &bytes,
                    )
                };
                #[cfg(feature = "lab-rule-reuse")]
                let evaluate = || {
                    self.selected[usize::from(response)]
                        .as_ref()
                        .ok_or(BlockReason::InspectionRejected)
                        .and_then(|rule| rule.evaluate(&bytes))
                };
                #[cfg(feature = "lab-fixed-body-timing")]
                let evaluate = || crate::fixed_body::timed(response, "full", evaluate);
                edited = match evaluate() {
                    Ok(body) => body,
                    Err(category) => return self.deny_with(response, "json-rejected", category),
                };
                #[cfg(feature = "lab-timing")]
                {
                    inspection_us =
                        started.and_then(|start| crate::timing::now_us()?.checked_sub(start));
                }
                Some(edited.as_slice())
            }
            #[cfg(feature = "replacement-probe")]
            Mode::ReplacementProbe => Some(PROBE_OUTPUT),
            _ => None,
        };
        if stream.complete(size) != Outcome::Release {
            return self.deny(response, "incomplete");
        }
        if let Some(output) = output {
            #[cfg(feature = "lab-faults")]
            let fault = self.config.as_ref().and_then(|c| c.lab_fault.as_deref());
            #[cfg(not(feature = "lab-faults"))]
            let fault: Option<&str> = None;

            if fault != Some("withhold_replacement")
                && crate::body_calls::write_edit(buffer, 0, size, output).is_err()
            {
                return self.deny(response, "body-edit");
            }
            // Read up to the original length so trailing original bytes fail verification.
            if crate::body_calls::read_back(buffer, 0, size)
                .ok()
                .flatten()
                .as_deref()
                != Some(output)
            {
                return self.deny(response, "body-edit");
            }
            #[cfg(feature = "lab-faults")]
            if fault == Some("expire_after_replacement") {
                self.slot.deadline.set(Some(std::time::UNIX_EPOCH));
            }
            if self.slot.deadline.get().is_none_or(|deadline| {
                hostcalls::get_current_time().map_or(true, |now| now >= deadline)
            }) {
                return self.deny(response, "timeout");
            }
        }
        #[cfg(feature = "lab-timing")]
        if let Some(elapsed) = inspection_us {
            crate::timing::at_approval(response, elapsed);
        }
        if let Some(binding) = &self.slot.binding
            && hostcalls::set_property(
                vec![pair::key(response, false)],
                Some(&binding.record(State::Approved)),
            )
            .is_err()
        {
            return self.deny(response, "pair-state");
        }
        #[cfg(feature = "lab-header-control")]
        if config.early_headers() {
            // The benchmark holder has already continued. Match the held lane's
            // decision event count after verifying the exact edit in the inspector.
            emit_event(response, Ok(()));
            self.slot.deadline.set(None);
            return Action::Continue;
        }
        #[cfg(feature = "lab-wakeup")]
        if config.mode == Mode::JsonRemoval {
            crate::wakeup::notify(response);
        }
        self.slot.deadline.set(None);
        Action::Continue
    }
}

impl HttpContext for Http {
    fn on_http_request_headers(&mut self, _: usize, end: bool) -> Action {
        if self.slot.blocked.get() || self.config.is_none() {
            return self.deny(false, "request-rejected");
        }
        let config = self.config.as_ref().expect("VG_CONFIG");
        if config.require_peer_identity && !verified_peer(config.identity_source) {
            return self.deny(false, "request-rejected");
        }
        #[cfg(feature = "lab-faults")]
        match config.lab_fault.as_deref() {
            Some("trap_on_request") => {
                if !record_lab_fault(config.pair.as_ref().map(|p| p.role), false) {
                    return self.deny(false, "lab-metric-unavailable");
                }
                panic!("VG_LAB_TRAP");
            }
            Some("exhaust_memory_on_request") => {
                if !record_lab_fault(config.pair.as_ref().map(|p| p.role), true) {
                    return self.deny(false, "lab-metric-unavailable");
                }
                // Exceeds the build's 16 MiB guest limit. Only in the lab binary;
                // black_box prevents the allocation from being optimized away.
                std::hint::black_box(vec![0x5a_u8; 17 * 1024 * 1024]);
                return self.deny(false, "incomplete");
            }
            _ => {}
        }
        #[cfg(feature = "lab-scope-snapshot")]
        let snapshot = if config.mode == Mode::JsonRemoval && self.protected(false) {
            let read = || hostcalls::get_map_bytes(MapType::HttpRequestHeaders);
            #[cfg(feature = "lab-request-map-timing")]
            let result = crate::header_timing::read_map(read);
            #[cfg(not(feature = "lab-request-map-timing"))]
            let result = read();
            let Ok(fields) = result else {
                return self.deny(false, "headers");
            };
            Some(fields)
        } else {
            None
        };
        #[cfg(not(feature = "lab-scope-snapshot"))]
        let snapshot: Option<Vec<(String, Vec<u8>)>> = None;
        #[cfg(feature = "lab-single-pass")]
        let mut snapshot = snapshot;
        #[cfg(feature = "lab-single-pass")]
        let (snapshot_target, prechecked) = snapshot
            .as_deref_mut()
            .map(|fields| snapshot_checks::inspect_request(fields, config.max_body_bytes))
            .unzip();
        #[cfg(not(feature = "lab-single-pass"))]
        let snapshot_target = snapshot.as_deref().map(snapshot_checks::request_target);
        if config.mode == Mode::JsonRemoval {
            let owned_target;
            let target = if let Some(target) = snapshot_target {
                target
            } else {
                let map = MapType::HttpRequestHeaders;
                if !matches!(
                    hostcalls::get_map_value_bytes(map, ":method")
                        .ok()
                        .flatten()
                        .as_deref(),
                    Some(b"GET" | b"POST")
                ) {
                    return self.deny(false, "scope");
                }
                owned_target = hostcalls::get_map_value_bytes(map, ":path").ok().flatten();
                owned_target.as_deref()
            };
            let Some(target) = target else {
                return self.deny(false, "scope");
            };
            let path = target.split(|b| *b == b'?').next().unwrap_or_default();
            let Ok(path) = std::str::from_utf8(path) else {
                return self.deny(false, "scope");
            };
            #[cfg(feature = "lab-header-control")]
            if config.early_headers() && path != crate::fixed_body::PATH {
                return self.deny(false, "scope");
            }
            #[cfg(not(feature = "lab-rule-reuse"))]
            if !config.policy.as_ref().is_some_and(|p| {
                [false, true].into_iter().all(|response| {
                    !self.protected(response)
                        || p.removals(path, policy_direction(response), "application/json")
                            .is_some()
                })
            }) {
                return self.deny(false, "scope");
            }
            #[cfg(feature = "lab-rule-reuse")]
            {
                let Some(policy) = &config.policy else {
                    return self.deny(false, "scope");
                };
                for response in [false, true] {
                    if self.protected(response) {
                        let Some(rule) =
                            policy.select(path, policy_direction(response), "application/json")
                        else {
                            return self.deny(false, "scope");
                        };
                        self.selected[usize::from(response)] = Some(rule);
                    }
                }
            }
            #[cfg(any(not(feature = "lab-rule-reuse"), feature = "lab-fixed-body"))]
            {
                self.path = path.to_owned();
            }
        }
        // Establish the pair contract even when only responses are protected.
        // Otherwise a back instance configured response-only could skip the
        // request gate while a mismatched front expects request protection.
        if let Some(binding) = &self.slot.binding {
            let front = config.pair.as_ref().is_some_and(|p| p.role == Role::Front);
            if front {
                if property(vec![pair::key(false, false)]).is_some() {
                    return self.deny(false, "pair-duplicate");
                }
                if hostcalls::set_property(
                    vec![pair::key(false, false)],
                    Some(&binding.record(State::Inspecting)),
                )
                .is_err()
                {
                    return self.deny(false, "pair-state");
                }
            } else if !pair_matches(binding, false, false, State::Inspecting) {
                return self.deny(false, "pair-mismatch");
            } else if config.mode == Mode::CompileOnly {
                return self.deny(false, "policy-compiled");
            }
        }
        if self.protected(false) {
            #[cfg(not(feature = "lab-single-pass"))]
            let prechecked = snapshot.map(|fields| {
                #[cfg(feature = "lab-header-timing")]
                {
                    crate::header_timing::request_representation(fields, config.max_body_bytes)
                }
                #[cfg(not(feature = "lab-header-timing"))]
                {
                    crate::headers::supports_removal(fields, false, config.max_body_bytes)
                }
            });
            self.headers(false, end, prechecked)
        } else {
            Action::Continue
        }
    }
    fn on_http_request_body(&mut self, size: usize, end: bool) -> Action {
        if self.protected(false) {
            self.body(false, size, end)
        } else {
            Action::Continue
        }
    }
    fn on_http_request_trailers(&mut self, _: usize) -> Action {
        if self.protected(false) {
            self.deny_with(false, "request-rejected", BlockReason::InspectionRejected)
        } else {
            Action::Continue
        }
    }
    fn on_http_response_headers(&mut self, _: usize, end: bool) -> Action {
        // Locally generated denial must not recursively deny its own response.
        if self.slot.blocked.get() || (self.slot.binding.is_some() && pair_aborted()) {
            self.slot.deadline.set(None);
            return Action::Continue;
        }
        if self.protected(true) {
            self.headers(true, end, None)
        } else {
            Action::Continue
        }
    }
    fn on_http_response_body(&mut self, size: usize, end: bool) -> Action {
        if self.slot.blocked.get() || (self.slot.binding.is_some() && pair_aborted()) {
            return Action::Continue;
        }
        if self.protected(true) {
            self.body(true, size, end)
        } else {
            Action::Continue
        }
    }
    fn on_http_response_trailers(&mut self, _: usize) -> Action {
        if self.slot.blocked.get() || (self.slot.binding.is_some() && pair_aborted()) {
            return Action::Continue;
        }
        if self.protected(true) {
            self.deny(true, "response-rejected")
        } else {
            Action::Continue
        }
    }
}

#[derive(Clone, Copy)]
pub(super) enum Release {
    Tick,
    #[cfg(feature = "lab-wakeup")]
    Queue {
        #[cfg(feature = "lab-queue-timing")]
        entry_us: Option<u64>,
    },
}

impl Release {
    #[cfg(feature = "lab-wakeup")]
    fn for_queue(queue: &crate::wakeup::Queue, token: u32) -> Option<Self> {
        #[cfg(feature = "lab-queue-timing")]
        let entry_us = crate::timing::now_us();
        (queue.get() == Some(&Some(token))).then_some(Self::Queue {
            #[cfg(feature = "lab-queue-timing")]
            entry_us,
        })
    }

    #[cfg(feature = "lab-timing")]
    pub(super) fn name(self) -> &'static str {
        match self {
            Self::Tick => "tick",
            #[cfg(feature = "lab-wakeup")]
            Self::Queue { .. } => "queue",
        }
    }
}
