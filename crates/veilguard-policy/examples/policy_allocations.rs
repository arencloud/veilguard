//! Native allocation probe for the synthetic sustained benchmark fixture.
#[cfg(not(target_arch = "wasm32"))]
mod native {
    use serde::Deserialize;
    use serde_json::{Value, json};
    use stats_alloc::{INSTRUMENTED_SYSTEM, Region, Stats, StatsAlloc};
    use std::{alloc::System, hint::black_box, io};
    use veilguard_policy::{Direction, Policy};

    #[global_allocator]
    static ALLOCATOR: &StatsAlloc<System> = &INSTRUMENTED_SYSTEM;

    #[derive(Deserialize)]
    struct Fixture {
        policy: Value,
        original: String,
        edited: String,
    }

    fn measure(policy: &Policy, fixture: &Fixture, direction: Direction) -> Stats {
        let region = Region::new(ALLOCATOR);
        let result = policy.evaluate(
            "/bench-edited",
            direction,
            "application/json",
            black_box(fixture.original.as_bytes()),
        );
        let counts = region.change();
        assert!(
            result.as_deref() == Ok(fixture.edited.as_bytes()),
            "synthetic edit mismatch"
        );
        counts
    }

    pub(super) fn run() {
        let fixture: Fixture =
            serde_json::from_reader(io::stdin().lock()).expect("synthetic fixture");
        assert_eq!(fixture.original.len(), 8192);
        let policy = Policy::compile(&serde_json::to_vec(&fixture.policy).unwrap()).unwrap();
        let mut report = json!({});
        for (name, direction) in [
            ("request", Direction::Request),
            ("response", Direction::Response),
        ] {
            let first = measure(&policy, &fixture, direction);
            for _ in 1..256 {
                assert_eq!(
                    measure(&policy, &fixture, direction),
                    first,
                    "unstable counts"
                );
            }
            report[name] = json!({
                "evaluations": 256,
                "allocations_per_evaluation": first.allocations,
                "reallocations_per_evaluation": first.reallocations,
                "allocated_bytes_per_evaluation": first.bytes_allocated,
            });
        }
        println!("{report}");
    }
}

fn main() {
    #[cfg(not(target_arch = "wasm32"))]
    native::run();
}
