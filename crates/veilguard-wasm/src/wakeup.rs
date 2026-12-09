//! Optional local wake-up experiment. A hint identifies a potentially ready
//! context. Approval, abort state and deadlines are checked by the holder.

#[cfg(feature = "lab-hostcalls")]
use crate::hostcall_profile as hostcalls;
use crate::pair::Role;
#[cfg(not(feature = "lab-hostcalls"))]
use proxy_wasm::hostcalls;
use std::{cell::OnceCell, rc::Rc};

pub(super) type Queue = Rc<OnceCell<Option<u32>>>;

pub(super) fn register(role: Role) -> Option<u32> {
    // Register from an actual holder on this worker. Start at a host-assigned
    // connection counter's low bits to spread simultaneous worker starts.
    // The counter is never stored, transmitted, logged, or used for approval.
    let bytes = hostcalls::get_property(vec!["connection_id"]).ok()??;
    let start = u64::from_le_bytes(bytes.try_into().ok()?) % 64;
    let role = match role {
        Role::Front => "front",
        Role::Back => "back",
    };
    for offset in 0..64 {
        let index = (start + offset) % 64;
        let name = format!("veilguard.lab.ready.{role}.{index}");
        if hostcalls::resolve_shared_queue("", &name).ok()?.is_none() {
            return hostcalls::register_shared_queue(&name).ok();
        }
    }
    None
}

fn key(response: bool) -> &'static str {
    if response {
        "veilguard.bench.wakeup.response"
    } else {
        "veilguard.bench.wakeup.request"
    }
}

pub(super) fn listen(response: bool, token: u32, id: u32) {
    let mut address = [0; 8];
    address[..4].copy_from_slice(&token.to_le_bytes());
    address[4..].copy_from_slice(&id.to_le_bytes());
    let _ = hostcalls::set_property(vec![key(response)], Some(&address));
}

pub(super) fn notify(response: bool) {
    if let Ok(Some(bytes)) = hostcalls::get_property(vec![key(response)])
        && let Ok(address) = <[u8; 8]>::try_from(bytes)
    {
        let (token, context) = address.split_at(4);
        let token = u32::from_le_bytes(token.try_into().expect("VG_TOKEN"));
        let sent = hostcalls::enqueue_shared_queue(token, Some(context));
        #[cfg(feature = "lab-queue-timing")]
        if response && sent.is_ok() {
            crate::timing::after_enqueue();
        }
        let _ = sent;
    }
}

pub(super) fn next(token: u32) -> Option<u32> {
    let bytes = hostcalls::dequeue_shared_queue(token).ok()??;
    Some(u32::from_le_bytes(bytes.try_into().ok()?))
}

#[cfg(feature = "lab-faults")]
pub(super) fn record_early_hint() {
    let _ = hostcalls::define_metric(
        proxy_wasm::types::MetricType::Counter,
        "veilguard.lab.early_hint",
    )
    .and_then(|id| hostcalls::increment_metric(id, 1));
}
