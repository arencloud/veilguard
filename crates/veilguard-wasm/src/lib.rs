//! Experimental fail-closed Proxy-Wasm adapter for paired JSON removal and host probes.

pub mod config;
pub mod identity;
pub mod pair;
pub mod stream;

#[cfg(all(feature = "lab-fixed-body", any(target_arch = "wasm32", test)))]
mod fixed_body;

#[cfg(target_arch = "wasm32")]
mod adapter;

#[cfg(any(test, target_arch = "wasm32"))]
mod headers;

#[cfg(all(target_arch = "wasm32", feature = "lab-timing"))]
mod timing;

#[cfg(all(target_arch = "wasm32", feature = "lab-wakeup"))]
mod wakeup;

#[cfg(all(target_arch = "wasm32", feature = "lab-hostcalls"))]
mod hostcall_profile;

#[cfg(all(
    target_arch = "wasm32",
    any(
        feature = "lab-hostcalls",
        feature = "lab-body-timing",
        feature = "lab-fixed-body-timing",
        feature = "lab-header-timing"
    )
))]
mod call_timing;

#[cfg(all(target_arch = "wasm32", feature = "lab-header-timing"))]
mod header_timing;

#[cfg(all(target_arch = "wasm32", feature = "lab-body-timing"))]
mod body_timing;

#[cfg(target_arch = "wasm32")]
mod body_calls {
    #[cfg(feature = "lab-body-timing")]
    pub(crate) use crate::body_timing::{read_back, read_input, write_edit};
    #[cfg(all(feature = "lab-hostcalls", not(feature = "lab-body-timing")))]
    use crate::hostcall_profile as sdk;
    #[cfg(not(any(feature = "lab-body-timing", feature = "lab-hostcalls")))]
    use proxy_wasm::hostcalls as sdk;
    #[cfg(not(feature = "lab-body-timing"))]
    pub(crate) use sdk::{
        get_buffer as read_input, get_buffer as read_back, set_buffer as write_edit,
    };

    #[cfg(any(feature = "lab-hostcalls", feature = "lab-body-timing"))]
    pub(crate) fn flush() {
        #[cfg(feature = "lab-hostcalls")]
        crate::hostcall_profile::flush();
        #[cfg(feature = "lab-body-timing")]
        crate::body_timing::flush();
    }
}
