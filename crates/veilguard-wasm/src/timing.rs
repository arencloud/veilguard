//! Local benchmark observations. The stream property is separate from the pair's
//! approval record. Missing or unusable samples have no effect on enforcement.

use proxy_wasm::{hostcalls, types::LogLevel};
use std::time::UNIX_EPOCH;

fn key(response: bool) -> &'static str {
    if response {
        "veilguard.bench.response"
    } else {
        "veilguard.bench.request"
    }
}

pub(super) fn now_us() -> Option<u64> {
    hostcalls::get_current_time()
        .ok()?
        .duration_since(UNIX_EPOCH)
        .ok()?
        .as_micros()
        .try_into()
        .ok()
}

pub(super) fn at_approval(response: bool, inspect_us: u64) {
    if let Some(now) = now_us() {
        let mut record = [0; 16];
        record[..8].copy_from_slice(&now.to_le_bytes());
        record[8..].copy_from_slice(&inspect_us.to_le_bytes());
        let _ = hostcalls::set_property(vec![key(response)], Some(&record));
    }
}

pub(super) struct Sample {
    inspect_us: u64,
    wait_us: u64,
}

#[cfg(feature = "lab-queue-timing")]
const ENQUEUED: &str = "veilguard.bench.response_enqueued";

#[cfg(feature = "lab-queue-timing")]
pub(super) fn after_enqueue() {
    if let Some(now) = now_us() {
        let _ = hostcalls::set_property(vec![ENQUEUED], Some(&now.to_le_bytes()));
    }
}

pub(super) fn at_release(response: bool, release: crate::adapter::Release) -> Option<Sample> {
    let now = now_us()?;
    let source = release.name();
    let record = hostcalls::get_property(vec![key(response)]).ok()??;
    let (approved, elapsed) = record.split_at_checked(8)?;
    let approved = u64::from_le_bytes(approved.try_into().ok()?);
    let sample = Sample {
        inspect_us: u64::from_le_bytes(elapsed.try_into().ok()?),
        wait_us: now.checked_sub(approved)?,
    };
    // A downstream observer in the synthetic lab reads these durations from
    // this stream. No request identifier or clock timestamp leaves the guest.
    let key = if response {
        "veilguard.bench.response_sample"
    } else {
        "veilguard.bench.request_sample"
    };
    let value = format!("{} {} {source}", sample.inspect_us, sample.wait_us);
    #[cfg(feature = "lab-queue-timing")]
    let value = if response && let crate::adapter::Release::Queue { entry_us } = release {
        let entry = entry_us?;
        let bytes = hostcalls::get_property(vec![ENQUEUED]).ok()??;
        let sent = u64::from_le_bytes(bytes.try_into().ok()?);
        let before = sent.checked_sub(approved)?;
        let delivery = entry.checked_sub(sent)?;
        let callback = now.checked_sub(entry)?;
        format!("{value} {before} {delivery} {callback}")
    } else {
        value
    };
    let _ = hostcalls::set_property(vec![key], Some(value.as_bytes()));
    Some(sample)
}

impl Sample {
    pub(super) fn record(&self, response: bool, source: &str) {
        let direction = if response { "response" } else { "request" };
        let _ = hostcalls::log(
            LogLevel::Info,
            &format!(
                "vg_bench {direction} {} {} {source}",
                self.inspect_us, self.wait_us
            ),
        );
    }
}
