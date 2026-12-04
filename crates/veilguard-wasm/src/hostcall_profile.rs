//! Local diagnostic wrappers for SDK calls on the successful JSON path.
//! Counters are worker/VM totals across streams. No call arguments are retained.

use proxy_wasm::hostcalls as sdk;
pub(super) use proxy_wasm::hostcalls::*;
use proxy_wasm::types::{BufferType, Bytes, LogLevel, MapType, Status};
use std::cell::Cell;

#[derive(Clone, Copy)]
enum Group {
    HeaderRead,
    HeaderWrite,
    Body,
    Pair,
}

#[derive(Clone, Copy, Default)]
struct Batch {
    calls: [u32; 4],
    nanos: [u64; 4],
    invalid: u32,
}

thread_local! {
    static BATCH: Cell<Batch> = Cell::default();
}

fn measured<T>(group: Group, call: impl FnOnce() -> T) -> T {
    let start = sdk::get_current_time().ok();
    let result = call();
    let elapsed = sdk::get_current_time()
        .ok()
        .zip(start)
        .and_then(|(end, start)| end.duration_since(start).ok())
        .and_then(|d| u64::try_from(d.as_nanos()).ok());
    BATCH.with(|cell| {
        let mut batch = cell.get();
        let i = group as usize;
        batch.calls[i] += 1;
        if let Some(ns) = elapsed {
            batch.nanos[i] += ns;
        } else {
            batch.invalid += 1;
        }
        cell.set(batch);
    });
    result
}

pub(super) fn flush() {
    let batch = BATCH.with(Cell::take);
    if batch.calls == [0; 4] {
        return;
    }
    let [a, b, c, d] = batch.calls;
    let [aw, bw, cw, dw] = batch.nanos;
    let message = format!(
        "vg_calls {a} {aw} {b} {bw} {c} {cw} {d} {dw} {}",
        batch.invalid
    );
    let _ = sdk::log(LogLevel::Info, &message);
}

macro_rules! wrap {
    ($group:ident, $name:ident($($arg:ident: $ty:ty),*) -> $out:ty) => {
        pub(super) fn $name($($arg: $ty),*) -> Result<$out, Status> {
            measured(Group::$group, || sdk::$name($($arg),*))
        }
    };
}

wrap!(
    HeaderRead,
    get_map_bytes(map: MapType) -> Vec<(String, Bytes)>
);
wrap!(
    HeaderRead,
    get_map_value_bytes(map: MapType, name: &str) -> Option<Bytes>
);
wrap!(
    HeaderWrite,
    set_map_value(map: MapType, name: &str, value: Option<&str>) -> ()
);
wrap!(
    HeaderWrite,
    remove_map_value(map: MapType, name: &str) -> ()
);
wrap!(
    Body,
    set_buffer(buffer: BufferType, start: usize, size: usize, value: &[u8]) -> ()
);
wrap!(
    Pair,
    set_property(path: Vec<&str>, value: Option<&[u8]>) -> ()
);
wrap!(Pair, register_shared_queue(name: &str) -> u32);
wrap!(
    Pair,
    resolve_shared_queue(vm: &str, name: &str) -> Option<u32>
);
wrap!(
    Pair,
    enqueue_shared_queue(id: u32, value: Option<&[u8]>) -> ()
);
wrap!(Pair, dequeue_shared_queue(id: u32) -> Option<Bytes>);

pub(super) fn get_buffer(
    buffer: BufferType,
    start: usize,
    size: usize,
) -> Result<Option<Bytes>, Status> {
    if matches!(
        buffer,
        BufferType::HttpRequestBody | BufferType::HttpResponseBody
    ) {
        measured(Group::Body, || sdk::get_buffer(buffer, start, size))
    } else {
        sdk::get_buffer(buffer, start, size)
    }
}

pub(super) fn get_property(path: Vec<&str>) -> Result<Option<Bytes>, Status> {
    let group = match path.first().copied() {
        Some("connection" | "filter_state") => Group::HeaderRead,
        _ => Group::Pair,
    };
    measured(group, || sdk::get_property(path))
}
