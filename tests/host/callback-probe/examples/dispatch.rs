//! Local CPU control. Two independent HTTP filters continue each callback.

use proxy_wasm::hostcalls::{define_metric, increment_metric};
use proxy_wasm::traits::{Context, HttpContext, RootContext};
use proxy_wasm::types::{Action, ContextType, MetricType};

proxy_wasm::main!({
    std::panic::set_hook(Box::new(|_| {}));
    proxy_wasm::set_root_context(|_| Box::new(Dispatch::default()));
});

#[derive(Clone, Copy, Default)]
struct Dispatch {
    #[cfg(feature = "dispatch-counts")]
    counters: [u32; 6],
}

impl Context for Dispatch {}

impl RootContext for Dispatch {
    fn on_configure(&mut self, _: usize) -> bool {
        let config = self.get_plugin_configuration();
        let role = match config.as_deref() {
            Some(b"dispatch-front") => "front",
            Some(b"dispatch-back") => "back",
            _ => return false,
        };
        let counter = |name| {
            define_metric(MetricType::Counter, &format!("vg_dispatch_{role}_{name}"))
                .expect("DISPATCH_METRIC")
        };
        increment_metric(counter("ready"), 1).expect("DISPATCH_READY");
        #[cfg(feature = "dispatch-counts")]
        {
            self.counters = [
                "request_headers",
                "request_body",
                "request_end",
                "response_headers",
                "response_body",
                "response_end",
            ]
            .map(counter);
        }
        true
    }

    fn get_type(&self) -> Option<ContextType> {
        Some(ContextType::HttpContext)
    }

    fn create_http_context(&self, _: u32) -> Option<Box<dyn HttpContext>> {
        Some(Box::new(*self))
    }
}

impl Dispatch {
    fn observe(&self, _index: usize, _end_of_body: bool) -> Action {
        #[cfg(feature = "dispatch-counts")]
        {
            increment_metric(self.counters[_index], 1).expect("DISPATCH_COUNT");
            if _end_of_body {
                increment_metric(self.counters[_index + 1], 1).expect("DISPATCH_END");
            }
        }
        Action::Continue
    }
}

impl HttpContext for Dispatch {
    fn on_http_request_headers(&mut self, _: usize, _: bool) -> Action {
        self.observe(0, false)
    }
    fn on_http_request_body(&mut self, _: usize, end: bool) -> Action {
        self.observe(1, end)
    }
    fn on_http_response_headers(&mut self, _: usize, _: bool) -> Action {
        self.observe(3, false)
    }
    fn on_http_response_body(&mut self, _: usize, end: bool) -> Action {
        self.observe(4, end)
    }
}
