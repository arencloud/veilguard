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

pub(super) fn at_release(response: bool, source: &str) -> Option<Sample> {
    let now = now_us()?;
    let record = hostcalls::get_property(vec![key(response)]).ok()??;
    let (approved, elapsed) = record.split_at_checked(8)?;
    let sample = Sample {
        inspect_us: u64::from_le_bytes(elapsed.try_into().ok()?),
        wait_us: now.checked_sub(u64::from_le_bytes(approved.try_into().ok()?))?,
    };
    // A downstream observer in the synthetic lab reads these durations from
    // this stream. No request identifier or clock timestamp leaves the guest.
    let key = if response {
        "veilguard.bench.response_sample"
    } else {
        "veilguard.bench.request_sample"
    };
    let value = format!("{} {} {source}", sample.inspect_us, sample.wait_us);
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
