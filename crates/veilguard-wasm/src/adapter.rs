//! Thin host adapter. All errors are fixed codes; no payload or identity logging.

use crate::config::{Config, Direction, IdentitySource, MAX_CONFIG_BYTES, Mode};
use crate::identity::is_spiffe_id;
use crate::stream::{Outcome, Stream};
use proxy_wasm::hostcalls;
use proxy_wasm::traits::{Context, HttpContext, RootContext};
use proxy_wasm::types::{Action, BufferType, ContextType, MapType};
use std::cell::{Cell, RefCell};
use std::collections::BTreeMap;
use std::rc::Rc;
use std::time::{Duration, SystemTime};

const DENIAL: &[u8] = b"veilguard: blocked\n";

proxy_wasm::main!({
    // The SDK installs a panic logger by default. Never log panic arguments.
    std::panic::set_hook(Box::new(|_| {}));
    proxy_wasm::set_root_context(|id| Box::new(Root::new(id)));
});

#[derive(Default)]
struct Slot {
    deadline: Cell<Option<SystemTime>>,
    blocked: Cell<bool>,
    response: Cell<bool>,
}

type Slots = Rc<RefCell<BTreeMap<u32, Rc<Slot>>>>;

struct Root {
    id: u32,
    config: Option<Rc<Config>>,
    slots: Slots,
}

impl Root {
    fn new(id: u32) -> Self {
        Self {
            id,
            config: None,
            slots: Rc::default(),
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
        if hostcalls::set_tick_period(Duration::from_millis(100)).is_err() {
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
        let slot = Rc::new(Slot::default());
        let registered = self.slots.borrow().len() < limit;
        if registered {
            self.slots.borrow_mut().insert(id, slot.clone());
        } else {
            slot.blocked.set(true);
        }
        let body_limit = self.config.as_ref().map_or(0, |c| c.max_body_bytes);
        Some(Box::new(Http {
            id,
            config: self.config.clone(),
            slot,
            slots: self.slots.clone(),
            registered,
            request: Stream::new(body_limit),
            response: Stream::new(body_limit),
        }))
    }

    fn on_tick(&mut self) {
        let now = hostcalls::get_current_time().expect("VG_CLOCK");
        // Collect before host calls: a local reply can trigger stream deletion.
        let expired: Vec<_> = self
            .slots
            .borrow()
            .iter()
            .filter(|(_, slot)| slot.deadline.get().is_some_and(|deadline| deadline <= now))
            .map(|(id, slot)| (*id, slot.clone()))
            .collect();
        for (id, slot) in expired {
            slot.deadline.set(None);
            slot.blocked.set(true);
            if hostcalls::set_effective_context(id).is_ok() {
                deny_host(slot.response.get(), "timeout");
            }
        }
        hostcalls::set_effective_context(self.id).expect("VG_CONTEXT");
    }
}

struct Http {
    id: u32,
    config: Option<Rc<Config>>,
    slot: Rc<Slot>,
    slots: Slots,
    registered: bool,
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
        self.request.deny();
        self.response.deny();
        self.slot.deadline.set(None);
        self.slot.blocked.set(true);
        deny_host(response, reason);
        Action::Pause
    }

    fn headers(&mut self, response: bool, end: bool) -> Action {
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
        let get = |name| hostcalls::get_map_value(map, name).ok().flatten();
        let supported = get("content-type")
            .is_some_and(|v| v.eq_ignore_ascii_case("application/json"))
            && get("content-encoding").is_none()
            && get("content-length")
                .is_none_or(|v| v.parse::<usize>().is_ok_and(|n| n <= config.max_body_bytes));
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
        Action::Pause
    }

    fn body(&mut self, response: bool, size: usize, end: bool) -> Action {
        if self.slot.blocked.get() {
            return Action::Pause;
        }
        let stream = if response {
            &mut self.response
        } else {
            &mut self.request
        };
        if stream.progress(size, end) == Outcome::Deny {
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
        let Ok(Some(bytes)) = hostcalls::get_buffer(buffer, 0, size) else {
            return self.deny(response, "incomplete");
        };
        if stream.finish(&bytes) != Outcome::Release {
            return self.deny(response, "fixture-mismatch");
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
            Some("trap_on_request") => panic!("VG_LAB_TRAP"),
            Some("exhaust_memory_on_request") => {
                // Exceeds the build's 16 MiB guest limit. Only in the lab binary;
                // black_box prevents the allocation from being optimized away.
                std::hint::black_box(vec![0x5a_u8; 17 * 1024 * 1024]);
                return self.deny(false, "incomplete");
            }
            _ => {}
        }
        if self.protected(false) {
            self.headers(false, end)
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
            self.deny(false, "request-rejected")
        } else {
            Action::Continue
        }
    }
    fn on_http_response_headers(&mut self, _: usize, end: bool) -> Action {
        // Locally generated denial must not recursively deny its own response.
        if self.slot.blocked.get() {
            return Action::Continue;
        }
        if self.protected(true) {
            self.headers(true, end)
        } else {
            Action::Continue
        }
    }
    fn on_http_response_body(&mut self, size: usize, end: bool) -> Action {
        if self.slot.blocked.get() {
            return Action::Continue;
        }
        if self.protected(true) {
            self.body(true, size, end)
        } else {
            Action::Continue
        }
    }
    fn on_http_response_trailers(&mut self, _: usize) -> Action {
        if self.slot.blocked.get() {
            return Action::Continue;
        }
        if self.protected(true) {
            self.deny(true, "response-rejected")
        } else {
            Action::Continue
        }
    }
}
