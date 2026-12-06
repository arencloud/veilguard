//! Worker-local diagnostic totals. Only counts, elapsed nanoseconds and clock errors leave the VM.

use proxy_wasm::{hostcalls as sdk, types::LogLevel};
use std::{cell::Cell, fmt::Write, thread::LocalKey};

#[derive(Clone, Copy)]
pub(super) struct Batch<const N: usize> {
    calls: [u32; N],
    nanos: [u64; N],
    invalid: u32,
}

impl<const N: usize> Default for Batch<N> {
    fn default() -> Self {
        Self {
            calls: [0; N],
            nanos: [0; N],
            invalid: 0,
        }
    }
}

pub(super) fn measure<T, const N: usize>(
    counters: &'static LocalKey<Cell<Batch<N>>>,
    index: usize,
    call: impl FnOnce() -> T,
) -> T {
    let start = sdk::get_current_time().ok();
    let result = call();
    let elapsed = sdk::get_current_time()
        .ok()
        .zip(start)
        .and_then(|(end, start)| end.duration_since(start).ok())
        .and_then(|d| u64::try_from(d.as_nanos()).ok());
    counters.with(|cell| {
        let mut batch = cell.get();
        batch.calls[index] += 1;
        if let Some(ns) = elapsed {
            batch.nanos[index] += ns;
        } else {
            batch.invalid += 1;
        }
        cell.set(batch);
    });
    result
}

pub(super) fn flush<const N: usize>(counters: &'static LocalKey<Cell<Batch<N>>>, prefix: &str) {
    let batch = counters.with(Cell::take);
    if batch.calls == [0; N] {
        return;
    }
    let mut message = String::from(prefix);
    for (count, ns) in batch.calls.into_iter().zip(batch.nanos) {
        write!(message, " {count} {ns}").expect("VG_FORMAT");
    }
    write!(message, " {}", batch.invalid).expect("VG_FORMAT");
    let _ = sdk::log(LogLevel::Info, &message);
}
