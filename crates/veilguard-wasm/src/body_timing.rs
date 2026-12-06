//! Local timings for the three body SDK calls and a back-to-back clock reference.
//! Call sites distinguish the two reads even though they use identical SDK arguments.

use crate::call_timing::{self, Batch};
#[cfg(feature = "lab-hostcalls")]
use crate::hostcall_profile as sdk;
#[cfg(not(feature = "lab-hostcalls"))]
use proxy_wasm::hostcalls as sdk;
use proxy_wasm::types::{BufferType, Bytes, Status};
use std::cell::Cell;

thread_local! {
    static REQUEST: Cell<Batch<4>> = Cell::default();
    static RESPONSE: Cell<Batch<4>> = Cell::default();
}

#[derive(Clone, Copy)]
enum Operation {
    ClockPair,
    ReadInput,
    WriteEdit,
    ReadBack,
}

fn measured<T>(buffer: BufferType, op: Operation, call: impl FnOnce() -> T) -> T {
    let counters = match buffer {
        BufferType::HttpRequestBody => &REQUEST,
        BufferType::HttpResponseBody => &RESPONSE,
        _ => unreachable!("VG_BODY_BUFFER"),
    };
    call_timing::measure(counters, op as usize, call)
}

pub(crate) fn read_input(
    buffer: BufferType,
    start: usize,
    len: usize,
) -> Result<Option<Bytes>, Status> {
    measured(buffer, Operation::ClockPair, || ());
    measured(buffer, Operation::ReadInput, || {
        sdk::get_buffer(buffer, start, len)
    })
}

pub(crate) fn write_edit(
    buffer: BufferType,
    start: usize,
    len: usize,
    data: &[u8],
) -> Result<(), Status> {
    measured(buffer, Operation::WriteEdit, || {
        sdk::set_buffer(buffer, start, len, data)
    })
}

pub(crate) fn read_back(
    buffer: BufferType,
    start: usize,
    len: usize,
) -> Result<Option<Bytes>, Status> {
    measured(buffer, Operation::ReadBack, || {
        sdk::get_buffer(buffer, start, len)
    })
}

pub(crate) fn flush() {
    call_timing::flush(&REQUEST, "vg_body request");
    call_timing::flush(&RESPONSE, "vg_body response");
}
