#!/usr/bin/env python3
"""Summarize paired rate-sweep observations without pooling requests across runs."""

import argparse
import json
from pathlib import Path
from statistics import median


def on_rate(run, target):
    lower, upper = target * 0.95, target * 1.05
    return (lower <= run["requests_per_second"] <= upper
            and lower <= run["schedule"]["starts_per_second"] <= upper)


def on_schedule(run, target, timed):
    # The runner takes rank floor(0.95 * timed). Count misses before rounding milliseconds.
    max_late = timed - timed * 95 // 100
    return on_rate(run, target) and run["schedule"]["late_by_slot"] <= max_late


def paired_stats(pairs):
    if not pairs:
        return {"pairs": 0}
    added = [round(guest["p95_ms"] - router["p95_ms"], 3) for router, guest in pairs]
    deadline = [guest["schedule"]["scheduled_to_end_p95_ms"] - router["schedule"]["scheduled_to_end_p95_ms"]
                for router, guest in pairs]
    return {"pairs": len(pairs), "median_added_exchange_p95_ms": round(median(added), 4),
            "within_2ms": sum(value <= 2 for value in added),
            "median_added_deadline_to_response_p95_ms": round(median(deadline), 4)}


def delay_summary(runs, group):
    rows = [r["schedule"]["start_delay"][group] for r in runs]
    sums = {field: sum(row[field] for row in rows) for field in rows[0]}
    if sums["delay_ns"] != sums["before_previous_ns"] + sums["in_flight_ns"] + sums["after_previous_ns"]:
        raise ValueError("Start delay components do not sum to measured delay")
    shares = [100 * row["in_flight_ns"] / row["delay_ns"] for row in rows if row["delay_ns"]]
    return {**sums,
            "in_flight_percent": round(100 * sums["in_flight_ns"] / sums["delay_ns"], 2) if shares else None,
            "median_run_in_flight_percent": round(median(shares), 2) if shares else None,
            "runs_with_delay": len(shares)}


def summarize(record):
    with_delay = record["format"] == "veilguard.phase2.start-delay/1"
    if not with_delay and record["format"] != "veilguard.phase2.rate-sweep/1":
        raise ValueError("Expected a VeilGuard rate-sweep record")
    timed = record["timed_per_proxy"]
    result = {}
    for rate in record["scheduled_rates"]:
        rounds = []
        for blocks in record["rounds"]:
            block, = (b for b in blocks if b["scheduled_requests_per_second"] == rate)
            runs = {(p["connection_mode"], p["profile"]): p for p in block["runs"]}
            expected = {(m, p) for m in ("fresh", "reused") for p in ("router", "retained")}
            if len(block["runs"]) != 4 or runs.keys() != expected:
                raise ValueError("Incomplete or duplicate proxy comparison")
            rounds.append(runs)

        complete = [row for row in rounds if all(on_schedule(p, rate, timed) for p in row.values())]
        summary = {"rounds": len(rounds), "fully_comparable_rounds": len(complete)}
        for mode in ("fresh", "reused"):
            pairs = [(r[mode, "router"], r[mode, "retained"]) for r in rounds]
            matched = [pair for pair in pairs if all(on_schedule(p, rate, timed) for p in pair)]
            mode_stats = {"all": paired_stats(pairs), "mode_comparable": paired_stats(matched),
                          "fully_comparable": paired_stats([(r[mode, "router"], r[mode, "retained"]) for r in complete])}
            for profile in ("router", "retained"):
                runs = [r[mode, profile] for r in rounds]
                mode_stats[profile] = {
                    "on_rate": sum(on_rate(p, rate) for p in runs),
                    "on_schedule": sum(on_schedule(p, rate, timed) for p in runs),
                    "median_completed_per_second": median(p["requests_per_second"] for p in runs),
                    "median_start_lag_p95_ms": median(p["schedule"]["start_lag_p95_ms"] for p in runs),
                    "runs_throttled": sum(p["cpu_throttling"]["nr_throttled"] > 0 for p in runs),
                    "throttled_periods": sum(p["cpu_throttling"]["nr_throttled"] for p in runs),
                    "quota_periods": sum(p["cpu_throttling"]["nr_periods"] for p in runs),
                }
                if with_delay:
                    mode_stats[profile]["start_delay"] = {group: delay_summary(runs, group)
                                                          for group in ("all", "late_by_slot")}
            summary[mode] = mode_stats
        result[rate] = summary
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    print(json.dumps(summarize(json.loads(parser.parse_args().record.read_bytes())), indent=2))
