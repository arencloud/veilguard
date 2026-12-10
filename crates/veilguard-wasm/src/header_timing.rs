//! Local guest-only request scan timings. Report only field counts and clock totals.
use crate::call_timing::{self, Batch};
use crate::headers;
use std::{cell::Cell, hint::black_box};

thread_local! {
    static TIMES: Cell<Batch<4>> = Cell::default();
    static WIDTH: Cell<Option<(usize, usize, u64)>> = const { Cell::new(None) };
}

#[cfg(feature = "lab-request-map-timing")]
thread_local! {
    static READS: Cell<Batch<2>> = Cell::default();
}

#[cfg(feature = "lab-request-map-timing")]
pub(super) fn read_map<T>(read: impl FnOnce() -> T) -> T {
    call_timing::measure(&READS, 0, || black_box(()));
    call_timing::measure(&READS, 1, || black_box(read()))
}

fn snapshot(width: usize) {
    WIDTH.with(|cell| {
        let (min, max, sum) = cell.get().unwrap_or((width, width, 0));
        cell.set(Some((min.min(width), max.max(width), sum + width as u64)));
    });
}

fn measured<T>(index: usize, operation: impl FnOnce() -> T) -> T {
    call_timing::measure(&TIMES, 0, || black_box(()));
    call_timing::measure(&TIMES, index, || black_box(operation()))
}

#[cfg(not(feature = "lab-single-pass"))]
pub(super) fn request_target(fields: &[(String, Vec<u8>)]) -> Option<&[u8]> {
    snapshot(fields.len());
    measured(1, || headers::request_target(fields))
}

#[cfg(not(feature = "lab-single-pass"))]
pub(super) fn request_representation(mut fields: Vec<(String, Vec<u8>)>, limit: usize) -> bool {
    measured(2, || headers::request_representation(&mut fields, limit))
}

#[cfg(feature = "lab-single-pass")]
pub(super) fn inspect_request(
    fields: &mut [(String, Vec<u8>)],
    limit: usize,
) -> (Option<&[u8]>, bool) {
    snapshot(fields.len());
    measured(3, || headers::inspect_request(fields, limit))
}

pub(super) fn flush() {
    #[cfg(feature = "lab-request-map-timing")]
    call_timing::flush(&READS, "vg_request_map");
    if let Some((min, max, sum)) = WIDTH.with(Cell::take) {
        call_timing::flush(&TIMES, &format!("vg_headers {min} {max} {sum}"));
    }
}
