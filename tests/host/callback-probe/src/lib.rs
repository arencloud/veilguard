//! Synthetic callback microscope. NOT an enforcement module or release artifact.
//! Never reads payloads, identities, headers, or paths; reports fixed counters.

use proxy_wasm::hostcalls::{define_metric, increment_metric};
use proxy_wasm::traits::{Context, HttpContext, RootContext};
use proxy_wasm::types::{Action, ContextType, MetricType};

proxy_wasm::main!({
    std::panic::set_hook(Box::new(|_| {}));
    proxy_wasm::set_root_context(|_| Box::new(ProbeRoot::default()));
});

#[derive(Default)]
struct ProbeRoot {
    response: bool,
    early_continue: bool,
    counters: [u32; 3],
}

impl Context for ProbeRoot {}

impl RootContext for ProbeRoot {
    fn on_configure(&mut self, _: usize) -> bool {
        let Some(config) = self.get_plugin_configuration() else {
            return false;
        };
        (self.response, self.early_continue) = match config.as_slice() {
            b"request-pause" => (false, false),
            b"request-continue" => (false, true),
            b"response-pause" => (true, false),
            b"response-continue" => (true, true),
            _ => return false,
        };
        self.counters = ["vg_probe_headers", "vg_probe_body", "vg_probe_end"]
            .map(|name| define_metric(MetricType::Counter, name).expect("PROBE_METRIC"));
        true
    }

    fn get_type(&self) -> Option<ContextType> {
        Some(ContextType::HttpContext)
    }

    fn create_http_context(&self, _: u32) -> Option<Box<dyn HttpContext>> {
        Some(Box::new(Probe {
            response: self.response,
            early_continue: self.early_continue,
            counters: self.counters,
        }))
    }
}

struct Probe {
    response: bool,
    early_continue: bool,
    counters: [u32; 3],
}

impl Context for Probe {}

impl Probe {
    fn headers(&self) -> Action {
        increment_metric(self.counters[0], 1).expect("PROBE_METRIC");
        if self.early_continue {
            Action::Continue
        } else {
            Action::Pause
        }
    }

    fn body(&self, end: bool) -> Action {
        increment_metric(self.counters[1], 1).expect("PROBE_METRIC");
        if end {
            increment_metric(self.counters[2], 1).expect("PROBE_METRIC");
        }
        // Always hold the body, including at end-of-stream, to measure headers
        // independently of any application decision or local-response behavior.
        Action::Pause
    }
}

impl HttpContext for Probe {
    fn on_http_request_headers(&mut self, _: usize, _: bool) -> Action {
        if self.response {
            Action::Continue
        } else {
            self.headers()
        }
    }

    fn on_http_request_body(&mut self, _: usize, end: bool) -> Action {
        if self.response {
            Action::Continue
        } else {
            self.body(end)
        }
    }

    fn on_http_response_headers(&mut self, _: usize, _: bool) -> Action {
        if self.response {
            self.headers()
        } else {
            Action::Continue
        }
    }

    fn on_http_response_body(&mut self, _: usize, end: bool) -> Action {
        if self.response {
            self.body(end)
        } else {
            Action::Continue
        }
    }
}
