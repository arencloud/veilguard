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
    StateRead,
    StateWrite,
    Abort,
    Queue,
    RecordBytes,
}

#[derive(Clone, Copy, Default)]
struct Batch {
    calls: [u32; 8],
    nanos: [u64; 8],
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
    if batch.calls == [0; 8] {
        return;
    }
    use std::fmt::Write;
    let mut message = String::from("vg_approval");
    for (count, ns) in batch.calls.into_iter().zip(batch.nanos) {
        write!(message, " {count} {ns}").expect("VG_FORMAT");
    }
    write!(message, " {}", batch.invalid).expect("VG_FORMAT");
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
wrap!(Queue, register_shared_queue(name: &str) -> u32);
wrap!(
    Queue,
    resolve_shared_queue(vm: &str, name: &str) -> Option<u32>
);
wrap!(
    Queue,
    enqueue_shared_queue(id: u32, value: Option<&[u8]>) -> ()
);
wrap!(Queue, dequeue_shared_queue(id: u32) -> Option<Bytes>);

// Time only the work of constructing immutable record bytes. These samples
// are guest operations, separate from the SDK calls that use the bytes.
pub(super) fn record_bytes<T>(prepare: impl FnOnce() -> T) -> T {
    measured(Group::RecordBytes, prepare)
}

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

fn property_group(path: &[&str], state: Group) -> Group {
    match path {
        ["connection" | "filter_state", ..] => Group::HeaderRead,
        [crate::pair::ABORT] => Group::Abort,
        [
            "connection_id" | "veilguard.bench.wakeup.request" | "veilguard.bench.wakeup.response",
        ] => Group::Queue,
        _ => state,
    }
}

pub(super) fn get_property(path: Vec<&str>) -> Result<Option<Bytes>, Status> {
    measured(property_group(&path, Group::StateRead), || {
        sdk::get_property(path)
    })
}

pub(super) fn set_property(path: Vec<&str>, value: Option<&[u8]>) -> Result<(), Status> {
    measured(property_group(&path, Group::StateWrite), || {
        sdk::set_property(path, value)
    })
}
