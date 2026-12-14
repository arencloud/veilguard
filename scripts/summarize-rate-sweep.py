#!/usr/bin/env python3
"""Summarize paired rate-sweep observations without pooling requests across runs."""

import argparse
from collections import Counter
from itertools import combinations
import json
import re
from math import isfinite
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


def phase_summary(runs, group, phase_names):
    phases = {}
    for phase in phase_names:
        parts = [r["schedule"]["previous_phases"][group][phase] for r in runs]
        phases[phase] = {key: sum(row[key] for row in parts)
                         for key in ("overlap_ns", "duration_ns", "overlapping_requests")}
    total = sum(v["overlap_ns"] for v in phases.values())
    if total != sum(r["schedule"]["start_delay"][group]["in_flight_ns"] for r in runs):
        raise ValueError("Phase totals do not reconcile with the preceding-exchange overlap")
    shares = {}
    for phase, values in phases.items():
        by_run = [100 * r["schedule"]["previous_phases"][group][phase]["overlap_ns"]
                  / r["schedule"]["start_delay"][group]["in_flight_ns"] for r in runs
                  if r["schedule"]["start_delay"][group]["in_flight_ns"]]
        shares[phase] = {**values, "percent_of_overlap": round(100 * values["overlap_ns"] / total, 2) if total else None,
                         "median_run_percent": round(median(by_run), 2) if by_run else None}
    return {"runs": len(runs), "phases": shares}


def envoy_summary(runs, group):
    rows = [r["schedule"]["preceding_envoy"][group] for r in runs]
    count = sum(row["requests"] for row in rows)
    stats = {"requests": count, "runs_with_samples": sum(row["requests"] > 0 for row in rows)}
    for field in ("before_forward_us", "upstream_first_byte_us", "client_header_wait_ns", "client_header_overlap_ns"):
        total = sum(row[field] for row in rows)
        means = [row[field] / row["requests"] for row in rows if row["requests"]]
        stats[field] = {"sum": total, "mean": round(total / count, 3) if count else None,
                        "median_run_mean": round(median(means), 3) if means else None}
    stats["before_longer"] = sum(row["before_longer"] for row in rows)
    stats["equal"] = sum(row["equal"] for row in rows)
    return stats


def completion_summary(runs, body_end=False):
    result = {}
    for group in ("all", "at_or_above_total_p95"):
        rows = [r["completion"][group] for r in runs]
        count = sum(r["streams"] for r in rows)
        summary = {"streams": count}
        fields = ("before_forward", "upstream_first_byte", "response_forward", "to_downstream_first_byte")
        if body_end:
            fields += ("upstream_receipt", "to_last_upstream", "forward_during_receipt", "forward_after_receipt", "signed_gap")
            for order in ("downstream_first", "same_microsecond", "upstream_complete_first"):
                summary[order] = sum(r[order] for r in rows)
            forward_us = sum(r["response_forward"]["sum_us"] for r in rows)
            hold_us = sum(r["forward_after_receipt"]["sum_us"] for r in rows)
            summary["post_receipt_percent"] = round(100 * hold_us / forward_us, 2) if forward_us else None
        for field in fields:
            summary[field] = {
                "mean_us": round(sum(r[field]["sum_us"] for r in rows) / count, 3) if count else None,
                "median_run_p95_us": median(r[field]["p95_us"] for r in rows) if rows else None,
            }
        result[group] = summary
    return result


def summarize_delay_phases(record, timed_client, phase_names, *, lane_field="client"):
    rate, timed = record["scheduled_requests_per_second"], record["timed_per_proxy"]
    rounds = [{(p["profile"], p[lane_field]): p for p in row} for row in record["rounds"]]
    expected = {(proxy, client) for proxy in ("router", "retained") for client in ("ordinary", timed_client)}
    if any(len(row) != 4 or keyed.keys() != expected for row, keyed in zip(record["rounds"], rounds)):
        raise ValueError("Missing or duplicate proxy/client measurement")
    result = {}
    for client in ("ordinary", timed_client):
        pairs = [(r["router", client], r["retained", client]) for r in rounds]
        comparable = [pair for pair in pairs if all(on_schedule(p, rate, timed) for p in pair)]
        result[client] = {"all": paired_stats(pairs), "comparable": paired_stats(comparable)}
        if client in ("completion_log", "body_end_log"):
            for key, subset in (("all", pairs), ("comparable", comparable)):
                delta = [v["completion"]["all"]["response_forward"]["p95_us"]
                         - r["completion"]["all"]["response_forward"]["p95_us"] for r, v in subset]
                result[client][key]["median_added_response_forward_p95_us"] = median(delta) if delta else None
                if client == "body_end_log":
                    delta = [v["completion"]["all"]["forward_after_receipt"]["p95_us"]
                             - r["completion"]["all"]["forward_after_receipt"]["p95_us"] for r, v in subset]
                    result[client][key]["median_added_post_receipt_p95_us"] = median(delta) if delta else None
        for profile in ("router", "retained"):
            runs = [r[profile, client] for r in rounds]
            data = {"qualified_runs": sum(on_schedule(r, rate, timed) for r in runs),
                    "late_starts": sum(r["schedule"]["late_by_slot"] for r in runs),
                    "throttled_runs": sum(r["cpu_throttling"]["nr_throttled"] > 0 for r in runs)}
            if client in ("completion_log", "body_end_log"):
                matched = [r for pair in comparable for r in pair if r["profile"] == profile]
                data["completion"] = completion_summary(runs, body_end=client == "body_end_log")
                data["comparable_completion"] = completion_summary(matched, body_end=client == "body_end_log")
            elif client == timed_client:
                matched = [r for pair in comparable for r in pair if r["profile"] == profile]
                data["phases"] = {group: phase_summary(runs, group, phase_names) for group in ("all", "late_by_slot")}
                data["comparable_late_phases"] = phase_summary(matched, "late_by_slot", phase_names)
                if timed_client == "envoy_timed":
                    data["envoy"] = {group: envoy_summary(runs, group)
                                     for group in ("all", "late_by_slot", "late_header_overlap")}
                    data["comparable_envoy"] = envoy_summary(matched, "late_header_overlap")
            result[client][profile] = data
    effects = {}
    for profile in ("router", "retained"):
        pairs = [(r[profile, "ordinary"], r[profile, timed_client]) for r in rounds]
        effects[profile] = {}
        for label, subset in (("all", pairs), ("comparable", [pair for pair in pairs if all(on_schedule(p, rate, timed) for p in pair)])):
            stats = {"pairs": len(subset)}
            if subset:
                stats.update(p95_delta_ms=round(median(t["p95_ms"] - o["p95_ms"] for o, t in subset), 4),
                             throughput_delta_rps=round(median(t["requests_per_second"] - o["requests_per_second"] for o, t in subset), 3),
                             late_start_delta=median(t["schedule"]["late_by_slot"] - o["schedule"]["late_by_slot"] for o, t in subset))
            effects[profile][label] = stats
    result[timed_client + "_minus_ordinary"] = effects
    return result


def release_source_means(groups):
    by_source = {}
    for source in ("queue", "tick"):
        rows = [g["by_source"][source] for g in groups]
        streams = sum(row["streams"] for row in rows)
        stats = {"streams": streams}
        if streams:
            stats.update({key.removesuffix("_us") + "_mean_us": round(sum(row[key] for row in rows) / streams, 3)
                          for key in rows[0] if key != "streams"})
        by_source[source] = stats
    return by_source


def summarize_response_release(record):
    lanes = (("retained", "off"), ("retained", "spans"), ("diagnostic", "spans"), ("diagnostic", "joined"))
    queue_timing = record["format"] == "veilguard.phase2.queue-callback/1"
    if queue_timing:
        lanes = (("retained", "spans"), ("rebuilt", "spans"), ("diagnostic", "spans"), ("diagnostic", "joined"))
    rounds = []
    for block in record["rounds"]:
        runs = {(r["build"], r["observation"]): r for r in block}
        if len(block) != len(lanes) or runs.keys() != set(lanes):
            raise ValueError("Incomplete or duplicate response release comparison")
        rounds.append(runs)
    if not rounds:
        raise ValueError("Empty response release comparison")
    result = {"observed": {}, "paired_effects": {}}
    for lane in lanes:
        if lane[1] == "off":
            continue
        data = {}
        for cohort in ("all", "at_or_above_post_receipt_p95"):
            groups = [r[lane]["completion"][cohort] for r in rounds]
            count = sum(g["streams"] for g in groups)
            summary = {"streams": count, "upstream_complete_first": sum(g["upstream_complete_first"] for g in groups)}
            fields = ["post_receipt"]
            if lane[1] == "joined":
                fields.extend(["response_evaluate", "approval_wait"])
                summary["release_source"] = {s: sum(g["release_source"][s] for g in groups) for s in ("queue", "tick")}
                if queue_timing:
                    summary["by_source"] = release_source_means(groups)
            for field in fields:
                summary[field + "_mean_us"] = round(sum(g[field]["sum_us"] for g in groups) / count, 3)
            data[cohort] = summary
        result["observed"]["_".join(lane)] = data
    for base, observed in zip(lanes, lanes[1:]):
        pairs = [(r[base], r[observed]) for r in rounds]
        comparable = [pair for pair in pairs if all(on_schedule(p, record["scheduled_requests_per_second"],
                                                                  record["timed_per_proxy"]) for p in pair)]
        data = {}
        for key, subset in (("all", pairs), ("on_schedule", comparable)):
            effect = {"pairs": len(subset)}
            if subset:
                effect["median_exchange_p95_delta_ms"] = round(median(b["p95_ms"] - a["p95_ms"] for a, b in subset), 4)
                if base[1] != "off":
                    effect["median_post_receipt_p95_delta_us"] = median(
                        b["completion"]["post_receipt_p95_us"] - a["completion"]["post_receipt_p95_us"] for a, b in subset)
            data[key] = effect
        result["paired_effects"]["_".join(observed) + "_minus_" + "_".join(base)] = data
    return result


def worker_run_summary(runs, observed, rate, timed):
    data = {"runs": len(runs)}
    if not runs:
        return data
    data.update(on_schedule=sum(on_schedule(r, rate, timed) for r in runs),
                median_completed_rps=median(r["requests_per_second"] for r in runs),
                median_client_p95_ms=median(r["p95_ms"] for r in runs),
                late_starts=sum(r["schedule"]["late_by_slot"] for r in runs),
                throttled_runs=sum(r["cpu_throttling"]["nr_throttled"] > 0 for r in runs))
    for key in ("nr_periods", "nr_throttled", "throttled_usec"):
        data[key] = sum(r["cpu_throttling"][key] for r in runs)
    if observed:
        for cohort in ("all", "at_or_above_post_receipt_p95"):
            data[cohort] = release_source_means([r["completion"][cohort] for r in runs])
    return data


def summarize_queue_workers(record):
    rate, timed = record["scheduled_requests_per_second"], record["timed_per_proxy"]
    builds = {"retained": "off", "diagnostic": "joined"}
    expected = {(build, mode, n) for build, mode in builds.items() for n in (1, 2)}
    rounds = []
    for block in record["rounds"]:
        runs = {(r["build"], r["observation"], r["workers"]): r for r in block}
        if len(block) != len(expected) or runs.keys() != expected:
            raise ValueError("Incomplete or duplicate worker comparison")
        rounds.append(runs)
    if not rounds:
        raise ValueError("Empty worker comparison")

    result = {}
    for build, mode in builds.items():
        pairs = [(r[build, mode, 1], r[build, mode, 2]) for r in rounds]
        comparable = [pair for pair in pairs if all(on_schedule(p, rate, timed) for p in pair)]
        data = {}
        for label, subset in (("all_pairs", pairs), ("on_schedule_pairs", comparable)):
            stats = {"pairs": len(subset)}
            for index, name in enumerate(("one_worker", "two_workers")):
                stats[name] = worker_run_summary([p[index] for p in subset], mode == "joined", rate, timed)
            if subset:
                stats["median_client_p95_delta_ms_one_minus_two"] = round(median(
                    one["p95_ms"] - two["p95_ms"] for one, two in subset), 4)
            if mode == "joined":
                for cohort in ("all", "at_or_above_post_receipt_p95"):
                    deltas = []
                    for one, two in subset:
                        q1, q2 = (p["completion"][cohort]["by_source"]["queue"] for p in (one, two))
                        if q1["streams"] and q2["streams"]:
                            deltas.append(q1["delivery_us"] / q1["streams"] - q2["delivery_us"] / q2["streams"])
                    stats[cohort + "_queue_difference"] = {"pairs": len(deltas)}
                    if deltas:
                        stats[cohort + "_queue_difference"].update(
                            median_mean_delivery_delta_us_one_minus_two=round(median(deltas), 3),
                            lower_with_one_worker=sum(d < 0 for d in deltas))
            data[label] = stats
        result[build] = data
    return result


def sustained_rounds(record, lanes):
    rounds = []
    for block in record["rounds"]:
        runs = {run["profile"]: run for run in block}
        if len(block) != len(lanes) or runs.keys() != set(lanes):
            raise ValueError("Incomplete or duplicate sustained comparison")
        rounds.append(runs)
    if not rounds:
        raise ValueError("Empty sustained comparison")

    return rounds


def sustained_profile(runs):
    return {
        "median_client_p95_ms": median(r["p95_ms"] for r in runs),
        "median_requests_per_second": median(r["requests_per_second"] for r in runs),
        "median_worker_cpu_ms": median(r["workers_total_us"] for r in runs) / 1000,
        "nr_throttled": sum(r["cpu_throttling"]["nr_throttled"] for r in runs),
        "nr_periods": sum(r["cpu_throttling"]["nr_periods"] for r in runs),
    }


def summarize_repeatability(record):
    lanes = ("retained_a", "retained_b")
    pins = record["wasm_sha256"]
    if set(pins) != set(lanes) or pins[lanes[0]] != pins[lanes[1]]:
        raise ValueError("Both runs must use the same retained module")
    rounds = sustained_rounds(record, ("router", *lanes))
    orders = Counter(tuple(row) for row in rounds)
    if len(orders) != 6 or set(orders.values()) != {2}:
        raise ValueError("Expected two complete rotations through all six run orders")
    warmup, timed = record["warmup_per_proxy"], record["timed_per_proxy"]
    exchanges = warmup + timed
    full = {"warmup_full": warmup, "timed_full": timed, "warmup_resumed": 0, "timed_resumed": 0}
    p95_changes, cpu_changes = [], []
    verdicts = {"both_pass": 0, "split": 0, "both_miss": 0}
    added = {lane: [] for lane in lanes}
    target = record["target_added_p95_ms"]
    for row in rounds:
        for lane, run in row.items():
            n = 0 if lane == "router" else exchanges
            if run["success_events"] != {"request": n, "response": n} or run["handshakes"] != full:
                raise ValueError("Incomplete decision or handshake evidence")
            if any(run[key] != exchanges for key in ("upstream_connections", "upstream_requests",
                                                      "downstream_connections", "downstream_requests")):
                raise ValueError("Incomplete fresh connections or requests")
        for lane in lanes:
            added[lane].append(round(row[lane]["p95_ms"] - row["router"]["p95_ms"], 3))
        passes = sum(added[lane][-1] <= target for lane in lanes)
        verdicts[("both_miss", "split", "both_pass")[passes]] += 1
        a, b = (row[lane] for lane in lanes)
        p95_changes.append(round(b["p95_ms"] - a["p95_ms"], 3))
        cpu_changes.append((b["workers_total_us"] - a["workers_total_us"]) / 1000)

    def variation(changes):
        absolute = [abs(delta) for delta in changes]
        return {"b_minus_a_ms": changes, "median_signed_ms": round(median(changes), 4),
                "median_absolute_ms": round(median(absolute), 4), "max_absolute_ms": max(absolute)}

    return {"rounds": len(rounds), "target_added_p95_ms": target, "verdicts": verdicts,
            "added_p95_ms": added, "within_target": {lane: sum(v <= target for v in values)
                                                     for lane, values in added.items()},
            "client_p95": variation(p95_changes), "worker_cpu": variation(cpu_changes)}


def summarize_window_cpu(record, rounds, lanes, families=("router", "retained"), copies=("a", "b")):
    hz = record.get("runner", {}).get("clock_ticks_per_second")
    if type(hz) is not int or hz <= 0:
        raise ValueError("Missing Linux tick rate")
    components = record["format"] in ("veilguard.phase2.linux-component-cpu/1", "veilguard.phase2.client-placement/1",
                                      "veilguard.phase2.matched-placement/1", "veilguard.phase2.default-vs-shared/1")
    metrics = ["p95_ms", "workers_ms", "outside_workers_ms", "guest_busy_percent"]
    if components:
        metrics.extend(("client_ms", "fixture_ms", "remaining_busy_ms"))
    by_lane = {}
    for lane in lanes:
        windows = []
        for row in rounds:
            cpu = row[lane].get("window_cpu", {})
            busy, total, workers = (cpu.get(k) for k in ("guest_busy_ticks", "guest_total_ticks", "workers_runtime_ns"))
            if (any(type(n) is not int for n in (busy, total, workers)) or
                    not 0 <= busy <= total or total <= 0 or
                    not 0 < workers <= row[lane]["workers_total_us"] * 1000 + 500):
                raise ValueError("Incomplete scored-window CPU counters")
            guest_ms = busy * 1000 / hz
            worker_ms = workers / 1_000_000
            window = dict(p95_ms=row[lane]["p95_ms"], guest_busy_percent=round(100 * busy / total, 2),
                          guest_busy_ms=round(guest_ms, 3), workers_ms=round(worker_ms, 3),
                          outside_workers_ms=round(guest_ms - worker_ms, 3))
            if components:
                client_ns, fixture_us = (cpu.get(k) for k in ("client_process_ns", "fixture_usage_us"))
                if any(type(n) is not int or n <= 0 for n in (client_ns, fixture_us)):
                    raise ValueError("Incomplete client or fixture CPU counters")
                client_ms, fixture_ms = client_ns / 1_000_000, fixture_us / 1000
                window.update(client_ms=round(client_ms, 3), fixture_ms=round(fixture_ms, 3),
                              remaining_busy_ms=round(guest_ms - worker_ms - client_ms - fixture_ms, 3))
            windows.append(window)
        by_lane[lane] = windows
    pairs = {}
    for family in families:
        pairs[family] = [
            {key: round(b[key] - a[key], 3) for key in metrics}
            for a, b in zip(by_lane[f"{family}_{copies[0]}"], by_lane[f"{family}_{copies[1]}"])
        ]
    return {"by_lane": by_lane, f"{copies[1]}_minus_{copies[0]}_by_round": pairs}


def check_control_order(rounds, lanes):
    if len(rounds) != 8:
        raise ValueError("Expected eight release-control rounds")
    for rotation in (rounds[:4], rounds[4:]):
        orders = list(map(tuple, rotation))
        transitions = {(a, b) for order in orders for a, b in zip(order, order[1:])}
        if len(transitions) != 12 or any(set(pos) != set(lanes) for pos in zip(*orders)):
            raise ValueError("Unbalanced release-control order")


def summarize_client_placement(record):
    default_vs_shared = record["format"] == "veilguard.phase2.default-vs-shared/1"
    comparison = "default" if default_vs_shared else "other"
    families = ("shared", comparison)
    matched = default_vs_shared or record["format"] == "veilguard.phase2.matched-placement/1"
    copies = ("router", "retained") if matched else ("a", "b")
    lanes = [f"{family}_{copy}" for family in families for copy in copies]
    settings = dict(synthetic_only=True, proxy="plain_router", workers=2, clients=4, warmup_per_proxy=16,
                    timed_per_proxy=256, input_bytes=8192, memory_limit_mib=128, cpu_quota_us=100000,
                    cpu_period_us=100000, handshake_mode="full", mtls=True, tls_version="TLSv1.3",
                    protocol="HTTP/1.1", connection_mode="fresh", fixture_mode="per_connection", load="sustained",
                    round_idle_seconds=20, placement=dict(proxy="first", fixture="second", shared="first", other="second"))
    if default_vs_shared:
        settings["placement"] = dict(default=dict(proxy="both", fixture="both", client="both"),
                                     shared=dict(proxy="first", fixture="second", client="first"))
    if matched:
        reference = json.loads((Path(__file__).resolve().parents[1] / "tests/host/queue-workers-450.json").read_bytes())
        settings.update(proxy="retained_and_router", proxy_log_driver="json-file", target_added_p95_ms=2, envoy_image=reference["envoy_image"],
                        wasm_sha256=reference["wasm_sha256"]["retained"])
    runner = record["runner"]
    if (any(record.get(k) != v for k, v in settings.items()) or runner["os"] != "linux" or runner["arch"] != "arm64"
            or runner["logical_cpus"] != 2 or runner["kind"] not in ("vm", "physical")
            or len(runner["pre_round_idle_percent"]) != 8 or not all(0 <= v <= 100 for v in runner["pre_round_idle_percent"])):
        raise ValueError("Unexpected client placement profile")
    rounds = sustained_rounds(record, lanes)
    check_control_order(rounds, lanes)
    for row in rounds:
        for lane, run in row.items():
            if (run["handshakes"] != dict(warmup_full=16, timed_full=256, timed_resumed=0, warmup_resumed=0)
                    or any(run[k] != 272 for k in ("upstream_connections", "upstream_requests",
                                                     "downstream_connections", "downstream_requests"))
                    or any(not isfinite(run[k]) or run[k] <= 0 for k in ("p95_ms", "requests_per_second"))):
                raise ValueError("Incomplete placement batch")
            if matched:
                decisions = 272 if lane.endswith("_retained") else 0
                if run.get("success_events") != dict(request=decisions, response=decisions):
                    raise ValueError("Incomplete placement enforcement events")
    cpu = summarize_window_cpu(record, rounds, lanes, families, copies)
    by_placement = {}
    if matched:
        for family, pairs in cpu["retained_minus_router_by_round"].items():
            added = [row["p95_ms"] for row in pairs]
            by_placement[family] = dict(added_p95_ms=added, median_added_p95_ms=median(added),
                                        within_2_ms=sum(v <= 2 for v in added))
        differences = [round(a - b, 3) for a, b in zip(by_placement["shared"]["added_p95_ms"],
                                                       by_placement[comparison]["added_p95_ms"])]
        return {"by_placement": by_placement, f"shared_minus_{comparison}_added_p95_ms": differences,
                f"median_shared_minus_{comparison}_added_ms": median(differences), "scored_window_cpu": cpu}
    round_centers = {}
    for family in families:
        gaps = [abs(pair["p95_ms"]) for pair in cpu["b_minus_a_by_round"][family]]
        pairs = [(r[family + "_a"], r[family + "_b"]) for r in rounds]
        centers = [median(run["p95_ms"] for run in pair) for pair in pairs]
        round_centers[family] = centers
        by_placement[family] = dict(absolute_gap_ms=gaps, median_gap_ms=median(gaps), max_gap_ms=max(gaps),
                                    pairs_within_2_ms=sum(g <= 2 for g in gaps), median_round_p95_ms=median(centers),
                                    median_requests_per_second=median(run["requests_per_second"] for p in pairs for run in p))
    differences = [round(a - b, 4) for a, b in zip(round_centers["shared"], round_centers["other"])]
    return dict(by_placement=by_placement, shared_minus_other_round_p95_ms=differences,
                median_shared_minus_other_ms=median(differences), scored_window_cpu=cpu)


def ranked_worker_difference(filtered, router, key, *, per_connection=False):
    def ranked(workers):
        return sorted(w[key] / w["downstream_connections"] if per_connection else w[key]
                      for w in workers.values())

    return {rank: round((a - b) / 1_000_000, 6)
            for rank, a, b in zip(("lower", "higher"), ranked(filtered), ranked(router))}


def validate_workers(workers, *, connection_count=None):
    if not isinstance(workers, dict) or set(workers) != {"worker_0", "worker_1"}:
        raise ValueError("Expected both Envoy worker ordinals")
    fields = {"runtime_ns", "runqueue_ns"}
    if connection_count is not None:
        fields.add("downstream_connections")
    for worker in workers.values():
        if (not isinstance(worker, dict) or set(worker) != fields
                or any(type(n) is not int for n in worker.values())
                or worker["runtime_ns"] <= 0 or worker["runqueue_ns"] < 0):
            raise ValueError("Invalid individual worker counters")
    if connection_count is not None:
        counts = [w["downstream_connections"] for w in workers.values()]
        if min(counts) <= 0 or sum(counts) != connection_count:
            raise ValueError("Worker connections must be positive and account for all downstream connections")


def summarize_workers(rounds, scores, target, *, connections=False, scored=False):
    pairs = []
    field = "scored_workers" if scored else "batch_workers"
    for index, row in enumerate(rounds, 1):
        for run in row.values():
            workers = run[field]
            if scored:
                validate_workers(workers, connection_count=run["handshakes"]["timed_full"])
                for ordinal, worker in workers.items():
                    if any(value > run["batch_workers"][ordinal][key] for key, value in worker.items()):
                        raise ValueError("Scored worker exceeds its batch counters")
                if sum(w["runtime_ns"] for w in workers.values()) != run.get("window_cpu", {}).get("workers_runtime_ns"):
                    raise ValueError("Individual worker counters disagree with scored CPU total")
            else:
                validate_workers(workers, connection_count=run["downstream_connections"] if connections else None)
                for key, total in (("runtime_ns", "workers_total_us"), ("runqueue_ns", "workers_runqueue_us")):
                    if round(sum(w[key] for w in workers.values()) / 1000) != run[total]:
                        raise ValueError("Individual worker counters disagree with batch total")
        for copy in ("a", "b"):
            lane, baseline = "retained_" + copy, "router_" + copy
            passed = sum(values[index - 1] <= target for values in scores[lane].values())
            pair = dict(round=index, pair=copy, added_p95_ms=scores[lane][baseline][index - 1],
                        verdict_against_routers=("miss_both", "mixed", "pass_both")[passed])
            # Separate proxies receive different connections. Compare ranks within each
            # metric rather than assuming worker_0 played the same role in both runs.
            for key, name in (("runtime_ns", "cpu"), ("runqueue_ns", "runnable_wait")):
                pair[name + "_added_ms"] = ranked_worker_difference(row[lane][field], row[baseline][field], key)
                if connections:
                    pair[name + "_per_connection_added_ms"] = ranked_worker_difference(
                        row[lane][field], row[baseline][field], key, per_connection=True)
            pairs.append(pair)
    return pairs


def summarize_client_tail(rounds, timed, target, *, split_http=False):
    http_parts = ("request_write", "wait_for_headers", "read_and_close")
    phases = ("tcp", "tls", *http_parts) if split_http else ("tcp", "tls", "http")
    fields = {"exchanges", "p95_ns", "minimum_ns", "total_ns", *(phase + "_ns" for phase in phases)}
    if split_http:
        fields.add("http_ns")
    cohort = timed - int(timed * 0.95)
    by_round = []
    totals = {role: dict.fromkeys(phases, 0) for role in ("router", "retained")}
    for row in rounds:
        means, shifts = {}, {}
        for role in totals:
            ordinary, instrumented = row[role + "_a"], row[role + "_b"]
            tail = instrumented.get("slowest_phases")
            if (not isinstance(tail, dict) or set(tail) != fields
                    or any(type(n) is not int or n < 0 for n in tail.values()) or tail["exchanges"] != cohort
                    or round(tail["p95_ns"] / 1_000_000, 3) != instrumented["p95_ms"]
                    or not 0 < tail["p95_ns"] <= tail["minimum_ns"]
                    or tail["minimum_ns"] * cohort > tail["total_ns"]
                    or sum(tail[k + "_ns"] for k in phases) != tail["total_ns"]):
                raise ValueError("Incomplete or inconsistent client tail phase evidence")
            if split_http and sum(tail[k + "_ns"] for k in http_parts) != tail["http_ns"]:
                raise ValueError("HTTP phase durations disagree with the post-handshake total")
            means[role] = {k: round(tail[k + "_ns"] / cohort / 1_000_000, 6) for k in phases}
            for k in phases:
                totals[role][k] += tail[k + "_ns"]
            shifts[role] = round(instrumented["p95_ms"] - ordinary["p95_ms"], 3)
        ordinary_gap = round(row["retained_a"]["p95_ms"] - row["router_a"]["p95_ms"], 3)
        timed_gap = round(row["retained_b"]["p95_ms"] - row["router_b"]["p95_ms"], 3)
        by_round.append(dict(ordinary_added_p95_ms=ordinary_gap, instrumented_added_p95_ms=timed_gap,
                             change_in_added_p95_ms=round(timed_gap - ordinary_gap, 3),
                             instrumented_minus_ordinary_p95_ms=shifts, slowest_mean_ms=means))

    modes = {}
    for mode in ("ordinary", "instrumented"):
        gaps = [r[mode + "_added_p95_ms"] for r in by_round]
        modes[mode] = dict(within_target=sum(g <= target for g in gaps), median_added_p95_ms=round(median(gaps), 4))
    overhead = {}
    for role in totals:
        shifts = [r["instrumented_minus_ordinary_p95_ms"][role] for r in by_round]
        overhead[role] = dict(median_ms=round(median(shifts), 4), max_absolute_ms=max(map(abs, shifts)),
                              absolute_shift_above_margin=sum(abs(d) > target for d in shifts))
    changed = sum((r["ordinary_added_p95_ms"] <= target) != (r["instrumented_added_p95_ms"] <= target) for r in by_round)
    shares = {role: {k: round(100 * ns / sum(values.values()), 2) for k, ns in values.items()}
              for role, values in totals.items()}
    means = {role: {k: round(ns / (cohort * len(rounds)) / 1_000_000, 6) for k, ns in values.items()}
             for role, values in totals.items()}
    result = dict(by_round=by_round, matched=modes, timing_shift=overhead, verdict_changes=changed,
                  median_change_in_added_p95_ms=round(median(r["change_in_added_p95_ms"] for r in by_round), 4),
                  pooled_tail_mean_ms=means, pooled_tail_percent=shares)
    if split_http:
        samples = cohort * len(rounds)
        result["filter_minus_router_http_mean_ms"] = {
            k: round((totals["retained"][k] - totals["router"][k]) / samples / 1_000_000, 6) for k in http_parts
        }
    return result


def summarize_release_controls(record, *, windows=False):
    timed = 1024 if windows else 256
    exchanges = 16 + timed
    routers = ("router_a", "router_b")
    filters = ("retained_a", "retained_b")
    lanes = routers + filters
    expected_settings = {"workers": 2, "clients": 4, "protocol": "HTTP/1.1", "mtls": True,
                         "tls_version": "TLSv1.3", "handshake_mode": "full", "fixture_mode": "per_connection",
                         "connection_mode": "fresh", "load": "sustained", "cpu_quota_us": 100000,
                         "cpu_period_us": 100000, "memory_limit_mib": 128, "input_bytes": 8192,
                         "warmup_per_proxy": 16, "timed_per_proxy": timed, "target_added_p95_ms": 2}
    if windows:
        expected_settings.update(window_count=4, timed_per_window=256)
    if any(record.get(k) != v for k, v in expected_settings.items()):
        raise ValueError("Unexpected release profile")
    pins = record["wasm_sha256"]
    if set(pins) != set(filters) or pins[filters[0]] != pins[filters[1]]:
        raise ValueError("Expected duplicate retained modules")
    rounds = sustained_rounds(record, lanes)
    check_control_order(rounds, lanes)
    per_worker = record.get("per_worker_batch_counters", False)
    connections = record.get("per_worker_connection_counts", False)
    if type(per_worker) is not bool or type(connections) is not bool or (connections and not per_worker):
        raise ValueError("Invalid worker reporting mode")
    scored = record.get("per_worker_scored_counters", False)
    if type(scored) is not bool or scored and (not connections or record["format"] not in (
            "veilguard.phase2.linux-window-cpu/1", "veilguard.phase2.linux-component-cpu/1")):
        raise ValueError("Invalid scored worker reporting mode")
    upstream_connect = record["format"] == "veilguard.phase2.upstream-connect/1"
    request_receipt = upstream_connect or record["format"] == "veilguard.phase2.request-receipt/1"
    header_spans = request_receipt or record["format"] == "veilguard.phase2.client-header-spans/1"
    split_http = header_spans or record["format"] == "veilguard.phase2.client-http-tail-phases/1"
    tail_phases = split_http or record["format"] == "veilguard.phase2.client-tail-phases/1"
    for row in rounds:
        for lane, run in row.items():
            decisions = exchanges if lane in filters else 0
            if tail_phases and ("completion" in run) != (header_spans and lane.endswith("_b")):
                raise ValueError("Unexpected Envoy span reporting mode")
            if ("slowest_phases" in run) != (tail_phases and lane.endswith("_b")):
                raise ValueError("Unexpected client tail phase reporting mode")
            if ("batch_workers" in run) != per_worker or ("scored_workers" in run) != scored:
                raise ValueError("Incomplete individual worker reporting")
            if (run["success_events"] != dict(request=decisions, response=decisions)
                    or run["handshakes"] != dict(warmup_full=16, timed_full=timed, warmup_resumed=0, timed_resumed=0)
                    or any(run[k] != exchanges for k in ("upstream_connections", "upstream_requests",
                                                    "downstream_connections", "downstream_requests"))):
                raise ValueError("Incomplete release-control traffic evidence")
            if (not isfinite(run["p95_ms"]) or run["p95_ms"] <= 0
                    or any(type(run[k]) is not int or run[k] < low for k, low in
                           (("workers_total_us", 1), ("workers_runqueue_us", 0), ("worker_timeslices", 2)))):
                raise ValueError("Invalid latency or worker counters")

    runner_stats = {}
    if "runner" in record:
        runner = record["runner"]
        idle = runner["pre_round_idle_percent"]
        if (windows or runner["os"] != "linux" or runner["arch"] != "arm64"
                or runner["kind"] not in ("physical", "vm") or type(runner["logical_cpus"]) is not int
                or runner["logical_cpus"] < 1 or len(idle) != len(rounds)
                or any(type(p) not in (int, float) or not 0 <= p <= 100 for p in idle)):
            raise ValueError("Invalid arm64 Linux runner observations")
        runner_stats["runner_idle_percent"] = dict(minimum=min(idle), median=median(idle), maximum=max(idle))
    if tail_phases:
        if not runner_stats or per_worker:
            raise ValueError("Expected ordinary batch counters on a Linux runner")
        result = summarize_client_tail(rounds, timed, record["target_added_p95_ms"], split_http=split_http)
        if header_spans:
            result["joined_envoy_ms"] = summarize_joined_envoy(rounds, timed, request_receipt=request_receipt,
                                                            upstream_connect=upstream_connect)
        return {**runner_stats, **result}

    metrics = (("p95", "p95_ms", 1), ("worker_cpu", "workers_total_us", 1000),
               ("runqueue_wait", "workers_runqueue_us", 1000))
    medians = {lane: {name: median(r[lane][k] for r in rounds) / divisor for name, k, divisor in metrics}
               for lane in lanes}
    spreads = {}
    for family, (a, b) in (("router", routers), ("retained", filters)):
        spreads[family] = {}
        for name, k, divisor in metrics:
            gaps = [abs(r[b][k] - r[a][k]) / divisor for r in rounds]
            spreads[family][name] = {"median_ms": round(median(gaps), 4), "max_ms": round(max(gaps), 3)}
            if name == "p95":
                rounded = [round(gap, 3) for gap in gaps]
                spreads[family][name].update(per_round_ms=rounded,
                                            within_gate_margin=sum(gap <= record["target_added_p95_ms"] for gap in rounded))

    # Score the prespecified A/A and B/B pairs. Crossing the baselines
    # separately shows whether changing only the router changes a verdict.
    target = record["target_added_p95_ms"]
    scores = {f: {b: [round(r[f]["p95_ms"] - r[b]["p95_ms"], 3) for r in rounds] for b in routers} for f in filters}
    matched = {}
    for f, b in zip(filters, routers):
        values = scores[f][b]
        matched[f] = {"added_p95_ms": values, "median_added_p95_ms": median(values),
                      "within_target": sum(v <= target for v in values)}
    flips = sum((x <= target) != (y <= target) for f in filters for x, y in zip(*scores[f].values()))
    counts = [sum(v <= target for v in group) for group in zip(*(scores[f][b] for f in filters for b in routers))]
    result = {"by_lane_ms": medians, "duplicate_spread": spreads,
              "matched": matched, "filter_verdict_flips_on_router_swap": flips,
              "all_pairings_pass_rounds": counts.count(4), "all_pairings_miss_rounds": counts.count(0),
              "mixed_pairings_rounds": sum(0 < n < 4 for n in counts)}
    if per_worker:
        result["batch_worker_comparisons"] = summarize_workers(rounds, scores, target, connections=connections)
    if scored:
        result["scored_worker_comparisons"] = summarize_workers(rounds, scores, target, connections=True, scored=True)
    result.update(runner_stats)
    if record["format"] in ("veilguard.phase2.linux-window-cpu/1", "veilguard.phase2.linux-component-cpu/1"):
        result["scored_window_cpu"] = summarize_window_cpu(record, rounds, lanes)
    if windows:
        result["window_comparison"] = compare_release_windows(rounds, target)
    return result


def compare_release_windows(rounds, target):
    for row in rounds:
        for run in row.values():
            periods = run["windows"]
            if len(periods) != 4 or any(
                w["index"] != i or w["requests"] != 256 or type(w["p95_ms"]) not in (int, float)
                or not isfinite(w["p95_ms"]) or w["p95_ms"] <= 0 for i, w in enumerate(periods, 1)
            ) or periods[0]["p95_ms"] != run["p95_ms"]:
                raise ValueError("Invalid sequential window evidence")
    by_family = {}
    for family in ("router", "retained"):
        adjacent, ranges, fresh, last_minus_first = [], [], [], []
        for row in rounds:
            a, b = ([w["p95_ms"] for w in row[family + suffix]["windows"]] for suffix in ("_a", "_b"))
            for values in (a, b):
                adjacent.extend(abs(y - x) for x, y in zip(values, values[1:]))
                ranges.append(max(values) - min(values))
                last_minus_first.append(values[-1] - values[0])
            fresh.append(abs(a[0] - b[0]))
        by_family[family] = {"median_adjacent_gap_ms": round(median(adjacent), 4),
                             "median_four_window_range_ms": round(median(ranges), 4),
                             "median_fresh_first_gap_ms": round(median(fresh), 4),
                             "median_last_minus_first_ms": round(median(last_minus_first), 4),
                             "lower_in_last_window": sum(v < 0 for v in last_minus_first)}
    matched = {}
    for suffix in ("a", "b"):
        scores = [[round(f["p95_ms"] - b["p95_ms"], 3)
                   for f, b in zip(row["retained_" + suffix]["windows"], row["router_" + suffix]["windows"])]
                  for row in rounds]
        matched[suffix] = {"median_added_p95_ms_by_window": [round(median(col), 4) for col in zip(*scores)],
                           "passes_by_window": [sum(v <= target for v in col) for col in zip(*scores)],
                           "pairs_changing_verdict": sum(any((v <= target) != (r[0] <= target) for v in r[1:])
                                                         for r in scores)}
    return {"by_family": by_family, "matched": matched}


def summarize_sustained_trial(record):
    lanes = ("router", "retained", "source_control", "trial")
    rounds = sustained_rounds(record, lanes)
    exchanges = record["warmup_per_proxy"] + record["timed_per_proxy"]
    target = record["target_added_p95_ms"]
    result = {"rounds": len(rounds), "target_added_p95_ms": target, "profiles": {}}
    for lane in lanes:
        runs = [r[lane] for r in rounds]
        n = 0 if lane == "router" else exchanges
        if any(run["success_events"] != {"request": n, "response": n} for run in runs):
            raise ValueError("Incomplete event parity evidence")
        if record["format"] in ("veilguard.phase2.readback-words/1", "veilguard.phase2.rule-reuse/1", "veilguard.phase2.lto/1", "veilguard.phase2.opt-size/1",
                                "veilguard.phase2.scope-snapshot/1", "veilguard.phase2.single-pass/1"):
            full = {"warmup_full": record["warmup_per_proxy"], "warmup_resumed": 0,
                    "timed_full": record["timed_per_proxy"], "timed_resumed": 0}
            if any(run["handshakes"] != full for run in runs):
                raise ValueError("Incomplete full-handshake evidence")
        stats = sustained_profile(runs)
        stats["events_per_direction"] = n * len(runs)
        if lane != "router":
            added = [round(r[lane]["p95_ms"] - r["router"]["p95_ms"], 3) for r in rounds]
            stats.update(added_p95_ms=added, median_added_p95_ms=median(added), within_target=sum(d <= target for d in added))
        result["profiles"][lane] = stats
    for control in ("source_control", "retained"):
        latency = [round(r["trial"]["p95_ms"] - r[control]["p95_ms"], 3) for r in rounds]
        cpu = [r["trial"]["workers_total_us"] - r[control]["workers_total_us"] for r in rounds]
        result["trial_minus_" + control] = {
            "p95_delta_ms": latency, "median_p95_delta_ms": median(latency), "lower_p95_rounds": sum(d < 0 for d in latency),
            "cpu_delta_us": cpu, "median_cpu_delta_ms": median(cpu) / 1000, "lower_cpu_rounds": sum(d < 0 for d in cpu),
        }
    return result


def summarize_repeated_control_trial(record):
    pins = record["wasm_sha256"]
    lanes = ("retained", "source_control", "trial")
    if set(pins) != set(lanes) or pins["retained"] != pins["source_control"] or pins["retained"] == pins["trial"]:
        raise ValueError("Expected identical controls and a distinct trial module")
    is_lto = record["format"] == "veilguard.phase2.lto/1"
    if is_lto and record["lto"] != {"retained": "thin", "source_control": "thin", "trial": "fat"}:
        raise ValueError("Expected thin controls and a fat trial")
    if record["format"] == "veilguard.phase2.opt-size/1" and record["opt_level"] != {"retained": "3", "source_control": "3", "trial": "s"}:
        raise ValueError("Expected release controls and a size-optimized trial")
    labels = {"veilguard.phase2.readback-words/1": ("release", "word_readback"),
              "veilguard.phase2.opt-size/1": ("release", "size"),
              "veilguard.phase2.lto/1": ("thin", "fat"),
              "veilguard.phase2.scope-snapshot/1": ("control", "snapshot"),
              "veilguard.phase2.single-pass/1": ("two_pass", "single_pass")}
    control, candidate = labels[record["format"]]
    rounds = sustained_rounds(record, ("router", *lanes))
    orders = [tuple(row) for row in rounds]
    transitions = Counter(pair for order in orders for pair in zip(order, order[1:]))
    if (len(rounds) != 8 or any(len(set(column)) != 4 or set(Counter(column).values()) != {2}
                                for column in zip(*orders))
            or len(transitions) != 12 or set(transitions.values()) != {2}):
        raise ValueError("Expected eight rounds balanced by position and predecessor")
    exchanges = record["warmup_per_proxy"] + record["timed_per_proxy"]
    for row in rounds:
        for run in row.values():
            if any(run[key] != exchanges for key in ("upstream_connections", "upstream_requests",
                                                      "downstream_connections", "downstream_requests")):
                raise ValueError("Incomplete fresh connections or requests")

    result = summarize_sustained_trial(record)
    comparisons = {}
    for field, units_per_ms in (("p95_ms", 1), ("workers_total_us", 1000)):
        deltas, gaps = [], []
        lower = higher = 0
        for row in rounds:
            a, b, trial = (row[lane][field] for lane in ("retained", "source_control", "trial"))
            deltas.append(round((trial - (a + b) / 2) / units_per_ms, 4))
            gaps.append(round(abs(a - b) / units_per_ms, 4))
            lower += trial < min(a, b)
            higher += trial > max(a, b)
        difference = f"{candidate}_minus_{control}_mean_ms"
        comparisons[field] = {difference: deltas, f"median_{difference}": round(median(deltas), 5),
                              f"median_absolute_{control}_gap_ms": round(median(gaps), 5),
                              "below_both": lower, "above_both": higher, f"within_{control}_range": len(rounds) - lower - higher}
    result["paired_controls"] = comparisons
    if record["format"] == "veilguard.phase2.scope-snapshot/1":
        observations = record["diagnostic_reads"]
        if set(observations) != {"control", "trial"} or any(row["exchanges"] != exchanges
                or row["header_identity_reads"] <= 0 for row in observations.values()):
            raise ValueError("Incomplete header and identity read counts")
        result["reads_per_exchange"] = {lane: row["header_identity_reads"] / exchanges
                                        for lane, row in observations.items()}
    return result


def summarize_sustained_release(record):
    lanes = ("router", "retained", "reference_router", "diagnostic")
    rounds = sustained_rounds(record, lanes)

    def p95_deltas(lane):
        # The runner records client p95 to the nearest microsecond.
        return [round(r[lane]["p95_ms"] - r["router"]["p95_ms"], 3) for r in rounds]

    added = p95_deltas("retained")
    reference = p95_deltas("reference_router")
    target = record["target_added_p95_ms"]
    result = {"rounds": len(rounds), "target_added_p95_ms": target, "added_p95_ms": added,
              "median_added_p95_ms": median(added), "within_target": sum(d <= target for d in added),
              "reference_router_minus_router_p95_ms": reference,
              "max_absolute_router_difference_ms": max(map(abs, reference)), "profiles": {}}
    for lane in lanes:
        runs = [r[lane] for r in rounds]
        result["profiles"][lane] = sustained_profile(runs)
    for cohort in ("all", "at_or_above_post_receipt_p95"):
        result["profiles"]["diagnostic"][cohort] = release_source_means(
            [r["diagnostic"]["completion"][cohort] for r in rounds])
    return result


def client_queue_cohort(groups, count):
    for g in groups:
        if (g["exchanges"] != count or g["queue_releases"] + g["watchdog_releases"] != count
                or not 0 <= g["slow_queue_releases"] <= g["queue_releases"] <= count
                or min(g["tls_ns"], g["tcp_ns"], g["other_ns"], g["delivery_us"]) < 0
                or g["total_ns"] != g["tcp_ns"] + g["tls_ns"] + g["other_ns"] + 1000 * g["delivery_us"]):
            raise ValueError("Incomplete client and response timing cohort")
    sums = {field: sum(g[field] for g in groups) for field in groups[0]}
    n = sums["exchanges"]
    queue = sums["queue_releases"]
    return {
        "exchanges": n, "queue_releases": queue, "watchdog_releases": sums["watchdog_releases"],
        "slow_queue_releases": sums["slow_queue_releases"],
        "mean_us": {**{k: round(sums[k + "_ns"] / (1000 * n), 3) for k in ("total", "tcp", "tls", "other")},
                    "queue_delivery": round(sums["delivery_us"] / n, 3)},
        "mean_delivery_per_queue_release_us": round(sums["delivery_us"] / queue, 3) if queue else None,
    }


def client_profile_rounds(record, profiles, *, settings=(100000, 10000), setting_key="cpu_period_us"):
    expected = {(setting, profile) for setting in settings for profile in profiles}
    rounds = []
    for block in record["rounds"]:
        runs = {(run[setting_key], run["profile"]): run for run in block}
        if len(block) != len(expected) or runs.keys() != expected:
            raise ValueError("Incomplete client timing comparison")
        rounds.append(runs)
    if len(rounds) != 8:
        raise ValueError("Expected eight client timing rounds")
    return rounds


def summarize_client_queue(record):
    periods = (100000, 10000)
    rounds = client_profile_rounds(record, ("router", "retained", "diagnostic_control", "joined"))
    timed = record["timed_per_proxy"]
    split = timed * 95 // 100
    result = {}
    for period in periods:
        def deltas(left, right):
            return [round(r[period, left]["p95_ms"] - r[period, right]["p95_ms"], 3) for r in rounds]

        added = deltas("retained", "router")
        observers = [r[period, "joined"]["observation"] for r in rounds]
        # Compare rates among queue releases so watchdog frequency cannot create an overlap.
        eligible = [(o["slow_client"], o["other_clients"]) for o in observers
                    if o["slow_client"]["queue_releases"] and o["other_clients"]["queue_releases"]]
        more_overlap = sum(s["slow_queue_releases"] * rest["queue_releases"]
                           > rest["slow_queue_releases"] * s["queue_releases"] for s, rest in eligible)
        result[period] = {
            "added_p95_ms": added, "median_added_p95_ms": median(added),
            "within_target": sum(d <= record["target_added_p95_ms"] for d in added),
            "median_joined_minus_diagnostic_control_p95_ms": median(deltas("joined", "diagnostic_control")),
            "median_diagnostic_control_minus_retained_p95_ms": median(deltas("diagnostic_control", "retained")),
            "rounds_with_queue_in_both_groups": len(eligible), "rounds_with_more_slow_queue_overlap": more_overlap,
            "slow_client": client_queue_cohort([o["slow_client"] for o in observers], timed - split),
            "other_clients": client_queue_cohort([o["other_clients"] for o in observers], split),
        }
    return result


ENVOY_SPANS = ("before_forward", "upstream_first_byte", "response_forward", "to_downstream_first_byte",
               "upstream_receipt", "to_last_upstream", "forward_during_receipt", "forward_after_receipt")


def validate_client_spans(row, n):
    before, upstream, forward, total, receipt, last, during, after = (row[f + "_us"] for f in ENVOY_SPANS)
    if (row["exchanges"] != n or any(type(v) is not int or v < 0 for v in row.values())
            or not 0 <= total - (before + upstream + forward) <= 2 * n
            or not 0 <= last - (before + upstream + receipt) <= 2 * n
            or during + after != forward or during > receipt):
        raise ValueError("Envoy cohort durations or counts do not reconcile")


def paired_cohort_means(by_profile, field, n, units_per_ms):
    scale = n * units_per_ms
    pairs = zip(by_profile["router"], by_profile["retained"])
    diffs = [(b[field] - a[field]) / scale for a, b in pairs]
    stats = {profile + "_mean_ms": round(sum(row[field] for row in rows) / (len(rows) * scale), 4)
             for profile, rows in by_profile.items()}
    stats.update(median_paired_mean_delta_ms=round(median(diffs), 4), higher_on_retained=sum(d > 0 for d in diffs))
    return stats


REQUEST_RECEIPT_SPANS = ("request_receipt", "before_forward_during_receipt", "before_forward_after_receipt")
REQUEST_WRITE_ORDER = ("write_before_receipt_end", "write_at_receipt_end", "write_after_receipt_end")


def validate_request_receipt(row, n):
    receipt, during, after = (row[key + "_ns"] for key in REQUEST_RECEIPT_SPANS)
    early, equal, late = (row[key] for key in REQUEST_WRITE_ORDER)
    # before_forward_us truncates separately on each exchange.
    truncated = row["before_forward_us"] * 1000
    if (early + equal + late != n or not 0 <= during + after - truncated <= 999 * n
            or receipt - during < early or after < late
            or (early == 0 and during != receipt) or (late == 0 and after != 0)):
        raise ValueError("Request receipt durations or counts do not reconcile")


UPSTREAM_CONNECT_SPANS = ("upstream_connect", "post_receipt_before_connect", "post_receipt_connect_overlap",
                          "post_receipt_after_connect")


def validate_upstream_connect(row):
    setup, before, overlap, after = (row[key + "_ns"] for key in UPSTREAM_CONNECT_SPANS)
    count = row["connect_overlap_exchanges"]
    if (before + overlap + after != row["before_forward_after_receipt_ns"] or overlap > setup
            or count > row["write_after_receipt_end"] or count > overlap or bool(count) != bool(overlap)):
        raise ValueError("Upstream TCP overlap does not reconcile")


def summarize_joined_envoy(rounds, timed, *, request_receipt=False, upstream_connect=False):
    fast = timed * 95 // 100
    sizes = {"slow_client": timed - fast, "other_clients": fast}
    fields = {"exchanges", *(name + "_us" for name in ENVOY_SPANS)}
    if request_receipt:
        fields.update(key + "_ns" for key in REQUEST_RECEIPT_SPANS)
        fields.update(REQUEST_WRITE_ORDER)
    if upstream_connect:
        fields.update(key + "_ns" for key in UPSTREAM_CONNECT_SPANS)
        fields.add("connect_overlap_exchanges")
    result = {}
    for group, n in sizes.items():
        by_role = {"router": [], "retained": []}
        for row in rounds:
            for role, cohorts in by_role.items():
                run = row[role + "_b"]
                completion = run["completion"]
                if not isinstance(completion, dict) or completion.keys() != sizes.keys():
                    raise ValueError("Incomplete matched Envoy cohorts")
                values = completion[group]
                if not isinstance(values, dict) or set(values) != fields:
                    raise ValueError("Incomplete matched Envoy intervals")
                validate_client_spans(values, n)
                if request_receipt:
                    validate_request_receipt(values, n)
                if upstream_connect:
                    validate_upstream_connect(values)
                cohorts.append(values)
        result[group] = {key: paired_cohort_means(by_role, key + "_us", n, 1000) for key in ENVOY_SPANS}
        if request_receipt:
            result[group].update({key: paired_cohort_means(by_role, key + "_ns", n, 1_000_000)
                                  for key in REQUEST_RECEIPT_SPANS})
            result[group]["write_order_counts"] = {
                role: {key: sum(row[key] for row in cohorts) for key in REQUEST_WRITE_ORDER}
                for role, cohorts in by_role.items()
            }
        if upstream_connect:
            result[group].update({key: paired_cohort_means(by_role, key + "_ns", n, 1_000_000)
                                  for key in UPSTREAM_CONNECT_SPANS})
            result[group]["connect_overlap_exchanges"] = {
                role: sum(row["connect_overlap_exchanges"] for row in cohorts) for role, cohorts in by_role.items()
            }
    return result


def mean_slow_post_send_ms(run):
    cohort = run["completion"]["slow_client"]
    return cohort["after_upstream_send_us"] / (1000 * cohort["exchanges"])


def setting_differences(rounds, settings, suffix, metric):
    baseline, comparison = settings
    changes = {"router": [], "retained": [], "retained_minus_router": []}
    for block in rounds:
        for profile in ("router", "retained"):
            key = profile + suffix
            changes[profile].append(metric(block[comparison, key]) - metric(block[baseline, key]))
        changes["retained_minus_router"].append(changes["retained"][-1] - changes["router"][-1])
    return {name: {"delta_ms": [round(d, 4) for d in diffs], "median_delta_ms": round(median(diffs), 4),
                   "lower_rounds": sum(round(d, 9) < 0 for d in diffs)} for name, diffs in changes.items()}


def validate_handshake_study(record, rounds):
    if (record["release_handshake_mode"] != "full" or record["handshake_modes"] != ["full", "resumed"]
            or record["cpu_limit_cores"] != 1 or record["cpu_period_us"] != 100000 or record["workers"] != 2
            or record["clients"] != 4 or record["tls_version"] != "TLSv1.3" or not record["mtls"]
            or record["connection_mode"] != "fresh" or record["fixture_mode"] != "per_connection"):
        raise ValueError("Unexpected handshake study configuration")
    timed, warm, clients = record["timed_per_proxy"], record["warmup_per_proxy"], record["clients"]
    for block in rounds:
        for (mode, _), run in block.items():
            resumed = mode == "resumed"
            expected = {"warmup_full": clients if resumed else warm, "warmup_resumed": warm - clients if resumed else 0,
                        "timed_full": 0 if resumed else timed, "timed_resumed": timed if resumed else 0}
            if run["handshakes"] != expected or any(run[key] != timed + warm for key in
                    ("upstream_connections", "upstream_requests", "downstream_connections", "downstream_requests")):
                raise ValueError("Unexpected handshake or fresh-connection counts")


def summarize_post_tls(record):
    worker_trial = record["format"] == "veilguard.phase2.fixture-workers/1"
    cpu_trial = record["format"] == "veilguard.phase2.cpu-headroom/1"
    handshake_trial = record["format"] == "veilguard.phase2.handshakes/1"
    if handshake_trial:
        settings, setting_key = ("full", "resumed"), "handshake_mode"
    elif cpu_trial:
        settings, setting_key = (1, 2), "cpu_limit_cores"
        if (record["release_cpu_limit_cores"] != 1 or record["cpu_limits_cores"] != [1, 2]
                or record["workers"] != 2 or record["cpu_periods_us"] != [100000]
                or record["release_period_us"] != 100000 or record["fixture_mode"] != "per_connection"):
            raise ValueError("Unexpected CPU quota study configuration")
    elif worker_trial:
        settings, setting_key = ("per_connection", "prestarted"), "fixture_mode"
    else:
        settings, setting_key = (100000, 10000), "cpu_period_us"
    rounds = client_profile_rounds(record, ("router", "retained", "router_timed", "retained_timed"),
                                  settings=settings, setting_key=setting_key)
    if handshake_trial:
        validate_handshake_study(record, rounds)
    if (worker_trial or cpu_trial) and any(run["cpu_period_us"] != 100000 for block in rounds for run in block.values()):
        raise ValueError("Expected the release CPU quota period throughout the comparison")
    if cpu_trial and any(run["fixture_mode"] != "per_connection" for block in rounds for run in block.values()):
        raise ValueError("Expected one fixture thread per connection throughout the quota comparison")
    timed = record["timed_per_proxy"]
    split = timed * 95 // 100
    fields = ("tcp", "tls", "request_write", "wait_for_headers", "read_and_close")
    fixture_timed = worker_trial or cpu_trial or record["format"] == "veilguard.phase2.fixture-handling/1"
    span_fields = ENVOY_SPANS + (("upstream_send", "after_upstream_send") if fixture_timed else ())
    result = {}
    for setting in settings:
        def deltas(left, right):
            return [round(r[setting, left]["p95_ms"] - r[setting, right]["p95_ms"], 3) for r in rounds]

        added = deltas("retained", "router")
        stats = {"added_p95_ms": added, "median_added_p95_ms": median(added),
                 "within_target": sum(d <= record["target_added_p95_ms"] for d in added),
                 "median_probe_p95_delta_ms": {p: median(deltas(p + "_timed", p)) for p in ("router", "retained")}}
        for group, n in (("slow_client", timed - split), ("other_clients", split)):
            by_profile = {}
            for profile in ("router", "retained"):
                samples = [r[setting, profile + "_timed"]["observation"][group] for r in rounds]
                for row in samples:
                    values = [row[f + "_ns"] for f in fields]
                    if row["exchanges"] != n or min(values) < 0 or sum(values) != row["total_ns"]:
                        raise ValueError("Client phase durations or counts do not reconcile")
                by_profile[profile] = samples
            group_stats = {f: paired_cohort_means(by_profile, f + "_ns", n, 1e6) for f in (*fields, "total")}
            if fixture_timed or record["format"] == "veilguard.phase2.client-spans/1":
                spans = {}
                for profile in by_profile:
                    rows = [r[setting, profile + "_timed"]["completion"][group] for r in rounds]
                    for row in rows:
                        validate_client_spans(row, n)
                        if fixture_timed:
                            remainder = row["upstream_first_byte_us"] - row["upstream_send_us"] - row["after_upstream_send_us"]
                            if not 0 <= remainder <= n:
                                raise ValueError("Upstream cohort durations do not reconcile")
                    spans[profile] = rows
                group_stats.update({f: paired_cohort_means(spans, f + "_us", n, 1000) for f in span_fields})
                if fixture_timed:
                    group_stats["fixture_handling"] = paired_cohort_means(spans, "fixture_handling_ns", n, 1e6)
            stats[group] = group_stats
        if cpu_trial or handshake_trial:
            stats["ordinary_profiles"] = {}
            for profile in ("router", "retained"):
                runs = [r[setting, profile] for r in rounds]
                counters = [run["cpu_throttling"] for run in runs]
                if any(not 0 <= c["nr_throttled"] <= c["nr_periods"] or c["throttled_usec"] < 0 for c in counters):
                    raise ValueError("Invalid CPU throttling counters")
                stats["ordinary_profiles"][profile] = dict(
                    sustained_profile(runs),
                    throttled_batches=sum(c["nr_throttled"] > 0 for c in counters),
                    median_throttled_ms=median(c["throttled_usec"] for c in counters) / 1000,
                )
        result[setting] = stats
    if worker_trial or cpu_trial or handshake_trial:
        changes = {"ordinary_p95": setting_differences(rounds, settings, "", lambda run: run["p95_ms"])}
        if not handshake_trial:
            changes["slow_client_after_send"] = setting_differences(rounds, settings, "_timed", mean_slow_post_send_ms)
        if cpu_trial or handshake_trial:
            changes["ordinary_throttled_time"] = setting_differences(
                rounds, settings, "", lambda run: run["cpu_throttling"]["throttled_usec"] / 1000)
            if handshake_trial:
                def slow_tls(run):
                    group = run["observation"]["slow_client"]
                    return group["tls_ns"] / (1e6 * group["exchanges"])
                changes["slow_client_tls"] = setting_differences(rounds, settings, "_timed", slow_tls)
                return {"by_handshake": result, "resumed_minus_full": changes}
            return {"by_cpu_limit": result, "two_cpus_minus_one": changes}
        return {"by_fixture": result, "prestarted_minus_per_connection": changes}
    return result


def summarize_queue_quota(record):
    periods = (100000, 10000)
    profiles = ("router", "retained", "diagnostic")
    expected = {(period, profile) for period in periods for profile in profiles}
    exchanges = record["warmup_per_proxy"] + record["timed_per_proxy"]
    rounds = []
    for block in record["rounds"]:
        runs = {(run["cpu_period_us"], run["profile"]): run for run in block}
        if len(block) != len(expected) or runs.keys() != expected:
            raise ValueError("Incomplete quota-period comparison")
        for period in periods:
            sample = runs[period, "diagnostic"]["completion"]["all"]
            if sample["streams"] != exchanges or sum(sample["release_source"].values()) != exchanges:
                raise ValueError("Incomplete response release sample")
        rounds.append(runs)
    if len(rounds) != 6:
        raise ValueError("Expected six counterbalanced quota rounds")

    scores = {}
    delivery = {}
    cohorts = ("all", "at_or_above_post_receipt_p95")
    for period in periods:
        added = [round(r[period, "retained"]["p95_ms"] - r[period, "router"]["p95_ms"], 3) for r in rounds]
        scores[period] = {
            "added_p95_ms": added, "median_added_p95_ms": median(added),
            "within_target": sum(d <= record["target_added_p95_ms"] for d in added),
            "profiles": {p: sustained_profile([r[period, p] for r in rounds]) for p in profiles},
        }
        for cohort in cohorts:
            groups = [r[period, "diagnostic"]["completion"][cohort] for r in rounds]
            scores[period][cohort] = release_source_means(groups)
            queues = [g["by_source"]["queue"] for g in groups]
            delivery[period, cohort] = [q["delivery_us"] / q["streams"] if q["streams"] else None for q in queues]

    paired = {}
    for cohort in cohorts:
        differences = [short - long for long, short in zip(delivery[100000, cohort], delivery[10000, cohort])
                       if long is not None and short is not None]
        paired[cohort] = {
            "pairs_with_queue_releases": len(differences), "lower_at_10ms": sum(d < 0 for d in differences),
            "median_delivery_delta_us": round(median(differences), 3) if differences else None,
        }
    latency = [short - long for long, short in zip(scores[100000]["added_p95_ms"], scores[10000]["added_p95_ms"])]
    paired.update(median_added_p95_delta_ms=round(median(latency), 4), lower_added_p95_at_10ms=sum(d < 0 for d in latency))
    return {"periods_us": scores, "short_minus_long": paired}


def check_evaluation_timings(timings, count):
    if set(timings) != {"request", "response"}:
        raise ValueError("Incomplete evaluator directions")
    for obs in timings.values():
        if obs["samples"] != count or type(obs["above_clock"]) is not int or not 0 <= obs["above_clock"] <= count:
            raise ValueError("Incomplete evaluator observations")
        for key in ("clock_ns", "operation_ns", "corrected_ns"):
            times = obs[key]
            if (any(type(times[k]) not in (int, float) or not isfinite(times[k]) for k in ("median", "p95"))
                    or times["p95"] < times["median"] or (key != "corrected_ns" and times["median"] < 0)):
                raise ValueError("Invalid evaluator interval")


def summarize_fixed_evaluation(record):
    modes, sides = ("full", "fixed"), ("request", "response")
    if (len(record["rounds"]) != 8 or record["warmup_per_proxy"] != 16 or record["timed_per_proxy"] != 256
            or record["input_bytes"] != 8192 or record["handshake_mode"] != "full"):
        raise ValueError("Unexpected evaluator study dimensions")
    rounds = []
    for index, block in enumerate(record["rounds"]):
        if tuple(r["mode"] for r in block) != (modes[::-1] if index % 2 else modes):
            raise ValueError("Unexpected evaluator comparison order")
        for run in block:
            if (run["fixture_verified_requests"] != 272 or run["success_events"] != dict.fromkeys(sides, 272)
                    or run["handshakes"] != dict(warmup_full=16, timed_full=256, warmup_resumed=0, timed_resumed=0)):
                raise ValueError("Incomplete evaluator traffic")
            check_evaluation_timings(run["timings"], 272)
        rounds.append({r["mode"]: r["timings"] for r in block})
    result = {}
    for side in sides:
        result[side] = {}
        for mode in modes:
            observations = [r[mode][side] for r in rounds]
            result[side][mode] = {key: {q: median(obs[key][q] for obs in observations) for q in ("median", "p95")}
                                  for key in ("clock_ns", "operation_ns", "corrected_ns")}
            result[side][mode]["above_clock"] = sum(obs["above_clock"] for obs in observations)
        for q in ("median", "p95"):
            deltas = [r["full"][side]["corrected_ns"][q] - r["fixed"][side]["corrected_ns"][q] for r in rounds]
            result[side][q + "_full_minus_fixed_ns"] = median(deltas)
            result[side][q + "_higher_full_rounds"] = sum(d > 0 for d in deltas)
            result[side][q + "_delta_ns_by_first_mode"] = {
                mode: median(d for d, block in zip(deltas, record["rounds"]) if block[0]["mode"] == mode)
                for mode in modes
            }
    return result


def gaps_by_leader(rounds, deltas, profiles):
    # Compare both leaders on the same pair first, so process-to-process
    # variation does not enter the contrast as it would between groups.
    gaps = {mode: [] for mode in profiles}
    for pair, row in zip(rounds, deltas):
        leaders = [w["profile"] for w in pair["windows"][::2]]
        for mode in gaps:
            gaps[mode].append(median(d for d, lead in zip(row, leaders) if lead == mode))
    return gaps


def score_leader_switch(rounds, deltas):
    gaps = gaps_by_leader(rounds, deltas, ("full", "fixed"))
    contrasts = [fixed - full for fixed, full in zip(gaps["fixed"], gaps["full"])]
    return {"gap_ns_by_pair_leader": {mode: median(values) for mode, values in gaps.items()},
            "fixed_lead_minus_full_lead_ns_by_round": contrasts, "median_contrast_ns": median(contrasts),
            "positive_rounds": sum(v > 0 for v in contrasts), "tied_rounds": contrasts.count(0)}


def validate_leader_layout(rounds, modes):
    for start in (0, 4):
        layouts = {(p["setup_first"], p["first"]) for p in rounds[start:start+4]}
        if layouts != {(a, b) for a in modes for b in modes}:
            raise ValueError("Incomplete startup and traffic order crossover")


def summarize_warmed_evaluation(record, *, switch_leader=False):
    modes = ("full", "fixed")
    validate_paired_window_profile(record)
    rounds = record["rounds"]
    validate_leader_layout(rounds, modes)
    matched = []
    schedule = "switch-leader" if switch_leader else "alternating"
    for pair in rounds:
        if pair["schedule"] != schedule or set(pair["warmup_timings"]) != set(modes):
            raise ValueError("Missing warmed evaluator evidence")
        score_window_schedule(pair, modes)
        for timings in pair["warmup_timings"].values():
            check_evaluation_timings(timings, 16)
        by_mode = {mode: [] for mode in modes}
        for window in pair["windows"]:
            check_evaluation_timings(window["timings"], 256)
            by_mode[window["profile"]].append(window["timings"])
        matched.append(list(zip(by_mode["full"], by_mode["fixed"])))

    result = {}
    for side in ("request", "response"):
        result[side] = {}
        for quantile in ("median", "p95"):
            deltas = [[a[side]["corrected_ns"][quantile] - b[side]["corrected_ns"][quantile] for a, b in group]
                      for group in matched]
            per_round = [median(row) for row in deltas]
            stats = {"median_round_delta_ns": median(per_round),
                     "higher_rounds": sum(v > 0 for v in per_round),
                     "higher_windows": sum(v > 0 for row in deltas for v in row)}
            for field in ("setup_first", "first"):
                stats[field] = {m: median(v for v, pair in zip(per_round, rounds) if pair[field] == m) for m in modes}
            for lane, mode in enumerate(modes):
                stats[mode + "_ns"] = median(median(w[lane][side]["corrected_ns"][quantile] for w in group)
                                             for group in matched)
            if switch_leader:
                stats["within_pair"] = score_leader_switch(rounds, deltas)
            result[side][quantile] = stats
    return result


def summarize_decoder_timing(record):
    cases = ("sustained", "escaped_value", "escaped_keys")
    decoders = ("owned", "borrowed")
    sides = ("request", "response")
    expected = {(case, decoder) for case in cases for decoder in decoders}
    counts = dict.fromkeys(sides, record["warmup_per_proxy"] + record["timed_per_proxy"])
    rounds = []
    for block in record["rounds"]:
        runs = {(run["fixture"], run["decoder"]): run for run in block}
        if len(block) != len(expected) or runs.keys() != expected:
            raise ValueError("Incomplete decoder comparison")
        if any(run["success_events"] != counts for run in block):
            raise ValueError("Incomplete decision counts")
        rounds.append(runs)
    if len(rounds) != 6:
        raise ValueError("Expected six paired rounds")

    result = {}
    for case in cases:
        result[case] = {}
        for side in sides:
            stats = {}
            for field in ("median", "p95"):
                owned, borrowed = (
                    [r[case, decoder]["evaluation_us"][side][field] for r in rounds]
                    for decoder in decoders
                )
                deltas = [b - a for a, b in zip(owned, borrowed)]
                stats[field] = {
                    "owned_us": median(owned), "borrowed_us": median(borrowed),
                    "median_paired_delta_us": median(deltas),
                    "lower_rounds": sum(d < 0 for d in deltas), "tied_rounds": deltas.count(0),
                }
            result[case][side] = stats
    return result


def validate_header_operations(operations, expected):
    if set(operations) != set(expected):
        raise ValueError("Incomplete header operations")
    for op, calls in expected.items():
        sample = operations[op]
        elapsed = sample["elapsed_ns"]
        if (type(sample["calls"]) is not int or sample["calls"] != calls or type(elapsed) is not int or elapsed < 0
                or (calls == 0 and elapsed != 0)):
            raise ValueError("Invalid header operation counts or times")


def header_scan_sample(row, snapshots):
    operations = row["operations"]
    expected = ({"scope": snapshots, "representation": snapshots, "combined": 0}
                if row["build"] != "single_pass" else {"scope": 0, "representation": 0, "combined": snapshots})
    expected["clock_pair"] = sum(expected.values())
    validate_header_operations(operations, expected)
    blank = operations["clock_pair"]["elapsed_ns"]
    clock = blank / expected["clock_pair"]
    total = sum(operations[k]["elapsed_ns"] for k in ("scope", "representation", "combined"))
    return {"raw_ns": total / snapshots, "clock_pair_ns": clock, "adjusted_ns": (total - blank) / snapshots,
            **{op + "_ns": operations[op]["elapsed_ns"] / snapshots - clock
               for op in ("scope", "representation", "combined") if expected[op]}}


def checked_header_sample(row, observed, warmup, timed):
    exchanges = warmup + timed
    snapshots = 2 * exchanges
    if row["observed_fields"] != observed:
        raise ValueError("Inconsistent observed width")
    if (row["success_events"] != {"request": exchanges, "response": exchanges}
            or row["handshakes"] != {"warmup_full": warmup, "timed_full": timed,
                                     "warmup_resumed": 0, "timed_resumed": 0}):
        raise ValueError("Incomplete exchanges")
    sample = header_scan_sample(row, snapshots)
    if row["build"] == "request_map":
        ops = row["map_operations"]
        validate_header_operations(ops, {"clock_pair": snapshots, "map_read": snapshots})
        sample["map_raw_ns"] = ops["map_read"]["elapsed_ns"] / snapshots
        sample["map_clock_ns"] = ops["clock_pair"]["elapsed_ns"] / snapshots
        sample["map_adjusted_ns"] = (ops["map_read"]["elapsed_ns"] - ops["clock_pair"]["elapsed_ns"]) / snapshots
    return sample


def header_samples(record, builds, *, value_study=False):
    widths = [16, 128, 1024] if value_study else [0, 8, 32]
    dimension = "value_bytes" if value_study else "extra_fields"
    expected = {(n, build) for n in widths for build in builds}
    warmup, timed = record["warmup_per_proxy"], record["timed_per_proxy"]
    exchanges = warmup + timed
    snapshots = 2 * exchanges
    rounds = record["rounds"]
    if value_study and record.get("value_lengths_bytes") != widths:
        raise ValueError("Unexpected value lengths")
    if (record["extra_field_counts"] != ([8] if value_study else widths)
            or len(rounds) != 6 or (warmup, timed) != (16, 256)):
        raise ValueError("Unexpected field counts or run size")
    orders, samples = [], []
    for block in rounds:
        order = [(r[dimension], r["build"]) for r in block]
        if len(order) != len(expected) or set(order) != expected:
            raise ValueError("Incomplete header comparison")
        orders.append(order)
        base = block[order.index((widths[0], builds[0]))]["observed_fields"]
        if not (0 < base["min"] <= base["max"] and base["min"] * snapshots <= base["sum"] <= base["max"] * snapshots):
            raise ValueError("Invalid baseline width")
        sample = {}
        for key, row in zip(order, block):
            extra = row["extra_fields"]
            if value_study:
                if extra != 8 or row.get("fixture_verified_requests") != exchanges:
                    raise ValueError("Incomplete fixed-field fixture checks")
                observed = {"min": 16, "max": 17, "sum": 33 * exchanges}
            else:
                observed = {"min": base["min"] + extra, "max": base["max"] + extra,
                            "sum": base["sum"] + extra * snapshots}
            sample[key] = checked_header_sample(row, observed, warmup, timed)
        samples.append(sample)
    return orders, samples


def summarize_request_map(record, *, value_study=False):
    orders, samples = header_samples(record, ("request_map",), value_study=value_study)
    # Three distinct widths have exactly six permutations.
    if len(set(tuple(order) for order in orders)) != 6:
        raise ValueError("Repeated request-map run order")
    widths = record["value_lengths_bytes" if value_study else "extra_field_counts"]
    result = {}
    for n in widths:
        rows = [r[n, "request_map"] for r in samples]
        result[n] = {k: round(median(row[k] for row in rows), 2)
                     for k in ("map_raw_ns", "map_clock_ns", "map_adjusted_ns", "adjusted_ns")}
        gaps = [r["map_adjusted_ns"] - r["adjusted_ns"] for r in rows]
        result[n].update(paired_map_minus_scan_ns=round(median(gaps), 2), map_slower_rounds=sum(v > 0 for v in gaps))
    low, high = widths[0], widths[-1]
    growth = [r[high, "request_map"]["map_adjusted_ns"] - r[low, "request_map"]["map_adjusted_ns"] for r in samples]
    return {"by_value_bytes" if value_study else "by_extra_fields": result,
            f"paired_map_growth_{high}_vs_{low}_ns": round(median(growth), 2),
            "map_grew_rounds": sum(v > 0 for v in growth)}


def summarize_value_controls(record):
    lengths = {"short": 16, "control_a": 128, "long": 1024, "control_b": 128}
    if (len(record["rounds"]) != 8 or record["value_lengths_bytes"] != [16, 128, 1024]
            or record["extra_field_counts"] != [8] or record["warmup_per_proxy"] != 16
            or record["timed_per_proxy"] != 256 or record["workers"] != 2):
        raise ValueError("Unexpected control study dimensions")
    orders, rounds = [], []
    for block in record["rounds"]:
        order = [row["lane"] for row in block]
        if len(order) != 4 or set(order) != set(lengths):
            raise ValueError("Incomplete control round")
        orders.append(order)
        sample = {}
        for lane, row in zip(order, block):
            if (row["build"] != "request_map" or row["value_bytes"] != lengths[lane]
                    or row["extra_fields"] != 8 or row["fixture_verified_requests"] != 272):
                raise ValueError("Inconsistent control case")
            times = checked_header_sample(row, {"min": 16, "max": 17, "sum": 8976}, 16, 256)
            for field in ("workers_total_us", "workers_runqueue_us", "worker_timeslices"):
                if type(row[field]) is not int or row[field] < (0 if field == "workers_runqueue_us" else 1):
                    raise ValueError("Invalid worker scheduler counter")
            sample[lane] = {"map_us": times["map_adjusted_ns"] / 1000, "scans_us": times["adjusted_ns"] / 1000,
                            "cpu_ms": row["workers_total_us"] / 1000, "wait_ms": row["workers_runqueue_us"] / 1000}
        rounds.append(sample)
    for block in (orders[:4], orders[4:]):
        transitions = {(a, b) for order in block for a, b in zip(order, order[1:])}
        if len(transitions) != 12 or any(set(position) != set(lengths) for position in zip(*block)):
            raise ValueError("Unbalanced control order")

    lanes = {lane: {k: round(median(r[lane][k] for r in rounds), 3) for k in rounds[0][lane]} for lane in lengths}
    differences = {k: [r["control_b"][k] - r["control_a"][k] for r in rounds] for k in rounds[0]["control_a"]}
    absolute = {k: round(median(abs(x) for x in values), 3) for k, values in differences.items()}
    both_higher = sum(min(r["control_a"]["map_us"], r["control_b"]["map_us"]) >
                      max(r["short"]["map_us"], r["long"]["map_us"]) for r in rounds)
    # Strictly concordant signs. Count ties separately so they cannot imply agreement.
    directions = {}
    for k in ("cpu_ms", "wait_ms"):
        products = [a * b for a, b in zip(differences["map_us"], differences[k])]
        directions[k] = {"same": sum(v > 0 for v in products), "ties": products.count(0)}
    return {"by_lane": lanes, "median_absolute_control_gap": absolute,
            "largest_absolute_control_map_gap_us": round(max(map(abs, differences["map_us"])), 3),
            "both_controls_above_both_endpoints_rounds": both_higher, "paired_control_directions": directions}


def summarize_header_timing(record):
    widths = record["extra_field_counts"]
    builds = ("two_pass", "single_pass")
    expected = {(n, build) for n in widths for build in builds}
    orders, samples = header_samples(record, builds)
    transitions = Counter(pair for order in orders for pair in zip(order, order[1:]))
    if (any(set(position) != expected for position in zip(*orders)) or len(transitions) != 30
            or max(transitions.values()) != 1):
        raise ValueError("Unbalanced run order")

    result = {}
    deltas = {}
    for n in widths:
        deltas[n] = [r[n, "single_pass"]["adjusted_ns"] - r[n, "two_pass"]["adjusted_ns"] for r in samples]
        result[n] = {build: {k: round(median(r[n, build][k] for r in samples), 2)
                             for k in samples[0][n, build]} for build in builds}
        result[n].update(paired_delta_ns=round(median(deltas[n]), 2), lower_rounds=sum(v < 0 for v in deltas[n]))
    growth = [wide - small for wide, small in zip(deltas[32], deltas[0])]
    return {"by_extra_fields": result, "paired_change_in_delta_32_vs_0_ns": round(median(growth), 2),
            "wider_single_pass_advantage_rounds": sum(g < 0 for g in growth)}


def score_window_schedule(pair, profiles=("router", "retained")):
    schedule, first, setup = pair["schedule"], pair["first"], pair["setup_first"]
    if schedule not in ("grouped", "alternating", "switch-leader") or first not in profiles or setup not in profiles:
        raise ValueError("Invalid window schedule or leader")
    if set(pair["counters"]) != set(profiles):
        raise ValueError("Missing proxy evidence")
    for profile, run in pair["counters"].items():
        n = 1040 if profile in ("retained", "fixed", "full", "full_a", "full_b") else 0
        if (run["success_events"] != dict(request=n, response=n)
                or any(run.get(k) != 1040 for k in ("full_handshakes", "upstream_requests", "downstream_requests",
                                                     "upstream_connections", "downstream_connections"))
                or any(type(run.get(k)) is not int or run[k] < low for k, low in
                       (("workers_total_us", 1), ("workers_runqueue_us", 0), ("worker_timeslices", 2)))):
            raise ValueError("Incomplete paired traffic or worker evidence")

    order = profiles if first == profiles[0] else profiles[::-1]
    if schedule == "switch-leader":
        a, b = order
        expected = (a, b, b, a, b, a, a, b)
    elif schedule == "alternating":
        expected = order * 4
    else:
        expected = tuple(p for p in order for _ in range(4))
    if tuple(w["profile"] for w in pair["windows"]) != expected:
        raise ValueError("Missing or out-of-order windows")
    series = {p: [] for p in profiles}
    previous_end = 0
    for w in pair["windows"]:
        start, end = w["start_offset_ns"], w["end_offset_ns"]
        if (type(start) is not int or type(end) is not int or not previous_end <= start < end
                or w["requests"] != 256 or type(w["p95_ms"]) not in (int, float)
                or not isfinite(w["p95_ms"]) or w["p95_ms"] <= 0):
            raise ValueError("Invalid or overlapping measurement window")
        series[w["profile"]].append((w["p95_ms"], (start + end) / 2))
        previous_end = end
    return [(round(f - r, 3), abs(ft - rt) / 1e9) for (r, rt), (f, ft) in zip(series[profiles[0]], series[profiles[1]])]


def validate_paired_window_profile(record):
    expected = {"workers": 2, "clients": 4, "cpu_quota_us": 100000, "cpu_period_us": 100000, "memory_limit_mib": 128,
                "load": "sustained", "protocol": "HTTP/1.1", "tls_version": "TLSv1.3", "mtls": True,
                "handshake_mode": "full", "connection_mode": "fresh", "fixture_mode": "per_connection",
                "input_bytes": 8192, "window_count": 4, "timed_per_window": 256, "timed_per_proxy": 1024,
                "warmup_per_proxy": 16, "target_added_p95_ms": 2}
    if any(record.get(k) != v for k, v in expected.items()) or len(record["rounds"]) != 8:
        raise ValueError("Unexpected paired measurement profile")


def summarize_switch_leader_client(record, *, router_control=False):
    profiles = ("router_a", "router_b") if router_control else ("router", "retained")
    validate_paired_window_profile(record)
    rounds = record["rounds"]
    validate_leader_layout(rounds, profiles)
    deltas = []
    for pair in rounds:
        if pair["schedule"] != "switch-leader":
            raise ValueError("Expected the within-pair leader switch")
        deltas.append([d for d, _ in score_window_schedule(pair, profiles)])
    gaps = gaps_by_leader(rounds, deltas, profiles)
    first, second = profiles
    contrasts = [round(a - b, 4) for a, b in zip(gaps[first], gaps[second])]
    target = record["target_added_p95_ms"]
    if router_control:
        values = [gap for row in deltas for gap in row]
        return {"median_round_b_minus_a_ms": round(median(map(median, deltas)), 5),
                "median_absolute_window_gap_ms": round(median(abs(v) for v in values), 4),
                "median_gap_ms_by_pair_leader": {p: round(median(v), 5) for p, v in gaps.items()},
                "a_led_minus_b_led_ms_by_round": contrasts, "median_leader_contrast_ms": round(median(contrasts), 5),
                "median_absolute_leader_contrast_ms": round(median(abs(v) for v in contrasts), 5),
                "positive_contrast_rounds": sum(c > 0 for c in contrasts), "tied_rounds": contrasts.count(0),
                "above_plus_2": sum(v > target for v in values), "below_minus_2": sum(v < -target for v in values)}
    within = {p: 0 for p in profiles}
    for pair, row in zip(rounds, deltas):
        for window, gap in zip(pair["windows"][::2], row):
            within[window["profile"]] += gap <= target
    return {"median_round_added_p95_ms": round(median(map(median, deltas)), 5),
            "median_added_ms_by_pair_leader": {p: round(median(v), 5) for p, v in gaps.items()},
            "router_led_minus_retained_led_ms_by_round": contrasts,
            "median_leader_contrast_ms": round(median(contrasts), 5),
            "positive_contrast_rounds": sum(c > 0 for c in contrasts), "tied_rounds": contrasts.count(0),
            "within_target_by_pair_leader": within, "within_target_by_position":
            [sum(gap <= target for gap in col) for col in zip(*deltas)]}


def summarize_alternating_windows(record):
    schedules = ("grouped", "alternating")
    profiles = ("router", "retained")
    validate_paired_window_profile(record)
    blocks = {}
    for pair_runs in record["rounds"]:
        if len(pair_runs) != 2 or {p["schedule"] for p in pair_runs} != set(schedules):
            raise ValueError("Incomplete schedule comparison")
        a, b = pair_runs
        key = (a["schedule"], a["first"], a["setup_first"])
        if key in blocks or (a["first"], a["setup_first"]) != (b["first"], b["setup_first"]):
            raise ValueError("Unbalanced paired window orders")
        blocks[key] = {p["schedule"]: score_window_schedule(p) for p in pair_runs}
    out = {}
    for name in schedules:
        rows = [r[name] for r in blocks.values()]
        scores = [[v for v, _ in row] for row in rows]
        by_leader = {p: [median(v for v, _ in block[name]) for (_, first, _), block in blocks.items() if first == p]
                     for p in profiles}
        contrasts = []
        for schedule_first in schedules:
            for setup in profiles:
                r, f = (blocks[schedule_first, lead, setup][name] for lead in profiles)
                contrasts.append(median(v for v, _ in f) - median(v for v, _ in r))
        out[name] = {
            "median_added_ms_by_window": [round(median(col), 4) for col in zip(*scores)],
            "within_target_by_window": [sum(v <= 2 for v in col) for col in zip(*scores)],
            "median_midpoint_separation_s": round(median(g for row in rows for _, g in row), 3),
            "median_round_score_ms_by_first": {p: round(median(vs), 4) for p, vs in by_leader.items()},
            "matched_retained_first_minus_router_first_ms": round(median(contrasts), 4),
        }
    differences = [[a[0] - g[0] for a, g in zip(b["alternating"], b["grouped"])] for b in blocks.values()]
    return {"by_schedule": out, "median_round_alternating_minus_grouped_ms": round(median(map(median, differences)), 4),
            "rounds_lower_when_alternating": sum(median(row) < 0 for row in differences)}


def alternating_comparison_scores(record, profiles, schedule="alternating"):
    validate_paired_window_profile(record)
    rows = {name: [] for name in profiles}
    layouts = set()
    for block in record["rounds"]:
        if len(block) != 2 or {p["comparison"] for p in block} != set(profiles):
            raise ValueError("Incomplete alternating comparison")
        leaders = []
        for pair in block:
            name = pair["comparison"]
            lanes = profiles[name]
            if pair["schedule"] != schedule:
                raise ValueError("Unexpected comparison schedule")
            rows[name].append(score_window_schedule(pair, lanes))
            leaders.append((lanes.index(pair["first"]), lanes.index(pair["setup_first"])))
        layout = (block[0]["comparison"], *leaders[0])
        if leaders[0] != leaders[1] or layout in layouts:
            raise ValueError("Unbalanced alternating comparison")
        layouts.add(layout)

    out = {}
    for name, rounds in rows.items():
        deltas = [v for row in rounds for v, _ in row]
        out[name] = {
            "median_signed_ms": round(median(deltas), 4),
            "median_absolute_ms": round(median(abs(v) for v in deltas), 4),
            "max_absolute_ms": max(abs(v) for v in deltas),
            "above_plus_2": sum(v > 2 for v in deltas), "below_minus_2": sum(v < -2 for v in deltas),
            "median_signed_ms_by_window": [round(median(v for v, _ in col), 4) for col in zip(*rounds)],
            "above_plus_2_by_window": [sum(v > 2 for v, _ in col) for col in zip(*rounds)],
            "median_midpoint_separation_s": round(median(g for row in rounds for _, g in row), 3),
        }
    return rows, out


def add_worker_scores(record, profiles, rows, out):
    cpu = {name: [] for name in profiles}
    exchanges = record["warmup_per_proxy"] + record["timed_per_proxy"]
    for block in record["rounds"]:
        for pair in block:
            name = pair["comparison"]
            left, right = profiles[name]
            counters = pair["counters"]
            cpu[name].append(counters[right]["workers_total_us"] - counters[left]["workers_total_us"])
    for name, samples in cpu.items():
        round_scores = [median(v for v, _ in row) for row in rows[name]]
        out[name].update(median_round_p95_delta_ms=round(median(round_scores), 4),
                         rounds_higher_p95=sum(v > 0 for v in round_scores),
                         median_paired_worker_cpu_ms=round(median(samples) / 1000, 4),
                         median_worker_cpu_us_per_exchange=round(median(samples) / exchanges, 3),
                         rounds_higher_worker_cpu=sum(v > 0 for v in samples))
    return cpu


def summarize_alternating_fixed_body(record):
    profiles = {"duplicate": ("full_a", "full_b"), "evaluation": ("fixed", "full")}
    rows, out = alternating_comparison_scores(record, profiles)
    pins = record["wasm_sha256"]
    if set(pins) != {"retained", "control", "fault"} or len(set(pins.values())) != 3:
        raise ValueError("Expected distinct control, fault and retained artifacts")
    cpu = add_worker_scores(record, profiles, rows, out)
    for name, samples in cpu.items():
        out[name]["median_absolute_worker_cpu_ms"] = round(median(abs(v) for v in samples) / 1000, 4)
    return {"by_comparison": out, "rounds_full_cpu_increase_above_duplicate_spread":
            sum(e > abs(d) for e, d in zip(cpu["evaluation"], cpu["duplicate"]))}


def summarize_alternating_dispatch(record):
    profiles = {"callbacks": ("router", "dispatch"), "enforcement": ("dispatch", "retained")}
    rows, out = alternating_comparison_scores(record, profiles)
    pins = record["probe_sha256"]
    if set(pins) != {"dispatch", "counted"} or len({record["wasm_sha256"], *pins.values()}) != 3:
        raise ValueError("Expected distinct scored and counted modules")
    counts = record["diagnostic_callback_counts"]
    if len(counts) != 12 or any(type(value) is not int for value in counts.values()):
        raise ValueError("Incomplete callback preflight")
    for role in ("front", "back"):
        for direction in ("request", "response"):
            prefix = f"{role}_{direction}_"
            if counts.get(prefix + "headers") != 272 or counts.get(prefix + "end") != 272 or counts.get(prefix + "body", 0) < 272:
                raise ValueError("Invalid callback preflight")
    for block in record["rounds"]:
        for pair in block:
            ready = pair["counters"]["dispatch"].get("ready", {})
            if set(ready) != {"front", "back"} or any(type(v) is not int or v < 1 for v in ready.values()):
                raise ValueError("Missing scored filter activation")
    add_worker_scores(record, profiles, rows, out)
    return {"by_comparison": out}


def summarize_alternating_router_control(record):
    profiles = {"routers": ("router_a", "router_b"), "enforcing": ("router", "retained")}
    rows, out = alternating_comparison_scores(record, profiles)
    differences = [median(e[0] - c[0] for e, c in zip(enforcing, control))
                   for enforcing, control in zip(rows["enforcing"], rows["routers"])]
    return {"by_comparison": out, "median_round_enforcing_minus_control_ms": round(median(differences), 4),
            "rounds_enforcing_above_control": sum(v > 0 for v in differences)}


def window_scheduler_counters(pair):
    """Validate the observation brackets and group each proxy's four windows in traffic order."""
    series = {lane: [] for lane in pair["counters"]}
    previous_end = 0
    for window in pair["windows"]:
        sample = window.get("scheduler", {})
        minima = {"workers_total_us": 1, "workers_runqueue_us": 0, "worker_timeslices": 2,
                  "nr_periods": 0, "nr_throttled": 0, "throttled_usec": 0,
                  "start_offset_ns": 0, "end_offset_ns": 0}
        if any(type(sample.get(k)) is not int or sample[k] < low for k, low in minima.items()):
            raise ValueError("Missing or invalid per-window scheduler counter")
        if (sample["nr_throttled"] > sample["nr_periods"] or
                not previous_end <= sample["start_offset_ns"] <= window["start_offset_ns"] or
                window["end_offset_ns"] > sample["end_offset_ns"]):
            raise ValueError("Invalid quota delta or scheduler observation bracket")
        previous_end = sample["end_offset_ns"]
        series[window["profile"]].append(sample)
    for lane, samples in series.items():
        # Four independently rounded microsecond deltas can add up to two extra microseconds.
        for field in ("workers_runqueue_us", "workers_total_us", "worker_timeslices"):
            slack = 0 if field == "worker_timeslices" else 2
            if sum(s[field] for s in samples) > pair["counters"][lane][field] + slack:
                raise ValueError("Window counter sum exceeds whole-proxy measurement")
    return series


def summarize_window_scheduler(blocks, p95_residuals):
    rounds = []
    boundary_ms = []
    for block in blocks:
        lanes = {}
        for pair in block:
            lanes.update(window_scheduler_counters(pair))
            for w in pair["windows"]:
                sample = w["scheduler"]
                boundary_ms.append((w["start_offset_ns"] - sample["start_offset_ns"] +
                                    sample["end_offset_ns"] - w["end_offset_ns"]) / 1e6)
        rounds.append(lanes)

    metrics = {}
    for field in ("workers_runqueue_us", "throttled_usec", "workers_total_us"):
        round_medians = []
        ordering = []
        for lanes, latencies in zip(rounds, p95_residuals):
            differences = [(v[field] - r[field]) - (b[field] - a[field])
                           for v, r, b, a in zip(lanes["retained"], lanes["router"], lanes["router_b"], lanes["router_a"])]
            round_medians.append(median(differences))
            products = [(latencies[j] - latencies[i]) * (differences[j] - differences[i])
                        for i, j in combinations(range(4), 2)]
            ordering.append({"same": sum(p > 0 for p in products), "opposite": sum(p < 0 for p in products),
                             "tied": products.count(0)})
        metrics[field] = {"median_matched_us": median(round_medians), "matched_us_by_round": round_medians,
                          "ordering_by_round": ordering,
                          "ordering": {k: sum(row[k] for row in ordering) for k in ("same", "opposite", "tied")}}
    return {"metrics": metrics, "median_snapshot_wall_ms": round(median(boundary_ms), 3),
            "windows_with_throttled_periods": {
                lane: sum(s["nr_throttled"] > 0 for r in rounds for s in r[lane]) for lane in rounds[0]}}


def summarize_switch_leader_matched(record, *, window_scheduler=False):
    profiles = {"routers": ("router_a", "router_b"), "enforcing": ("router", "retained")}
    rows, _ = alternating_comparison_scores(record, profiles, schedule="switch-leader")
    blocks = record["rounds"]
    if any(left[0]["comparison"] == right[0]["comparison"] for left, right in zip(blocks, blocks[1:])):
        raise ValueError("Pair order must alternate between rounds")

    result = {}
    deltas = {}
    pairs = {}
    for name, lanes in profiles.items():
        pairs[name] = [next(p for p in block if p["comparison"] == name) for block in blocks]
        validate_leader_layout(pairs[name], lanes)
        deltas[name] = [[gap for gap, _ in row] for row in rows[name]]
        gaps = gaps_by_leader(pairs[name], deltas[name], lanes)
        contrasts = [round(a - b, 4) for a, b in zip(gaps[lanes[0]], gaps[lanes[1]])]
        result[name] = {"median_round_gap_ms": round(median(map(median, deltas[name])), 5),
                        "median_order_contrast_ms": round(median(contrasts), 5),
                        "positive_order_contrast_rounds": sum(c > 0 for c in contrasts)}

    residuals = [[round(e - c, 3) for e, c in zip(enforcing, control)]
                 for enforcing, control in zip(deltas["enforcing"], deltas["routers"])]
    per_round = [median(row) for row in residuals]
    by_leader = gaps_by_leader(pairs["enforcing"], residuals, profiles["enforcing"])
    order_effects = [round(a - b, 4) for a, b in zip(by_leader["router"], by_leader["retained"])]
    target = record["target_added_p95_ms"]
    summary = {"by_pair": result, "matched_gap_ms_by_round": [round(v, 4) for v in per_round],
            "median_matched_gap_ms": round(median(per_round), 5),
            "positive_matched_gap_rounds": sum(v > 0 for v in per_round),
            "median_matched_gap_ms_by_first_pair": {
                name: round(median(v for v, block in zip(per_round, blocks) if block[0]["comparison"] == name), 5)
                for name in profiles},
            "matched_order_contrast_ms_by_round": order_effects,
            "median_matched_order_contrast_ms": round(median(order_effects), 5),
            "positive_matched_order_rounds": sum(v > 0 for v in order_effects),
            "tied_matched_order_rounds": order_effects.count(0),
            "enforcing_within_target_by_position": [sum(v <= target for v in col) for col in zip(*deltas["enforcing"])]}
    if window_scheduler:
        summary["scheduler"] = summarize_window_scheduler(blocks, residuals)
    return summary


def summarize_worker_profile(record):
    validate_paired_window_profile(record)
    if (record.get("frequency_hz") != 199 or record.get("event") != "cpu-clock:u"
            or record.get("synthetic_only") is not True):
        raise ValueError("Unexpected CPU sampling profile")
    components = ("tls_or_crypto", "http_or_router", "allocator", "wasm_runtime_or_host", "other_envoy",
                  "unresolved_envoy", "unresolved_mapping", "shared_library", "network_buffer_or_event", "logging")
    samples = {lane: [] for lane in ("router", "retained")}
    overhead = {lane: [] for lane in samples}
    gaps = {"on": [], "off": []}
    passes = Counter()
    for i, row in enumerate(record["rounds"]):
        k = i if i < 4 else 7-i
        if [r["lane"] for r in row] != (["router", "retained"] if k < 2 else ["retained", "router"]):
            raise ValueError("Unexpected proxy order")
        modes = ["on", "off", "off", "on"] if k % 2 else ["off", "on", "on", "off"]
        timings = {}
        for r in row:
            lane = r["lane"]
            counters = r["counters"]
            n = 1040 if lane == "retained" else 0
            if (r["full_handshakes"] != 1040 or counters["success_events"] != dict(request=n, response=n)
                    or any(counters[k] != 1040 for k in ("upstream_requests", "downstream_requests",
                                                         "upstream_connections", "downstream_connections"))):
                raise ValueError("Incomplete traffic or enforcement evidence")
            ws = r["windows"]
            if ([w["mode"] for w in ws] != modes or any(w["exchanges"] != 256 or
                    type(w["workers_total_us"]) is not int or w["workers_total_us"] <= 0 or
                    not isfinite(w["p95_ms"]) or w["p95_ms"] <= 0 for w in ws)):
                raise ValueError("Unexpected sampling window")
            ticks = r["profile"]["by_component"]
            workers = r["profile"]["worker_samples"]
            if (not set(ticks) <= set(components) or len(workers) != 2 or
                    any(type(v) is not int or v <= 0 for v in [*workers, *ticks.values()]) or
                    sum(workers) != sum(ticks.values()) or not (ticks.get("http_or_router") or ticks.get("tls_or_crypto"))):
                raise ValueError("Invalid worker sample counts")
            samples[lane].append(ticks)
            timings[lane] = {m: [w["p95_ms"] for w in ws if w["mode"] == m] for m in gaps}
            cpu = {m: median(w["workers_total_us"] for w in ws if w["mode"] == m) for m in gaps}
            overhead[lane].append((round(median(timings[lane]["on"])-median(timings[lane]["off"]), 5),
                                   (cpu["on"]-cpu["off"])/256))
        for mode in gaps:
            paired = [round(v-r, 3) for v, r in zip(timings["retained"][mode], timings["router"][mode])]
            passes[mode] += sum(x <= 2 for x in paired)
            gaps[mode].append(median(paired))
    counts = {lane: {c: sum(r.get(c, 0) for r in rows) for c in components} for lane, rows in samples.items()}
    paired_samples = {}
    for c in components:
        diffs = [v.get(c, 0)-r.get(c, 0) for v, r in zip(samples["retained"], samples["router"])]
        paired_samples[c] = dict(median_extra_samples=median(diffs), rounds_higher=sum(d > 0 for d in diffs))
    return {"samples": counts, "paired_samples": paired_samples,
            "sampling_on_minus_off": {lane: dict(median_p95_ms=round(median(x[0] for x in rows), 5),
                                                  median_worker_cpu_us_per_exchange=round(median(x[1] for x in rows), 3))
                                      for lane, rows in overhead.items()},
            "enforcement": {m: dict(median_p95_gap_ms=round(median(rows), 5), within_target=passes[m],
                                    positions=16) for m, rows in gaps.items()}}


def summarize_worker_callers(record):
    summary = summarize_worker_profile(record)
    libraries = {"libc.so.6", "libm.so.6", "ld-linux-aarch64.so.1", "libpthread.so.0", "libdl.so.2", "librt.so.1",
                 "perf_map", "memfd", "vdso", "anonymous_mapping", "other_mapping"}
    # Keep the leaf tied to its mapping and caller when calculating paired differences.
    fields = ("library", "function", "caller", "envoy_frame")
    lanes = {"router": [], "retained": []}
    for row in record["rounds"]:
        for run in row:
            counts = Counter()
            profile = run["profile"]
            for item in profile["library_paths"]:
                if set(item) != {*fields, "samples"} or item["library"] not in libraries:
                    raise ValueError("Invalid call-chain classification")
                key = tuple(item[k] for k in fields)
                if (any(not isinstance(v, str) or len(v) > 180 or not re.fullmatch(
                        r"[a-zA-Z_~][a-zA-Z_0-9~]*(?:::[a-zA-Z_~][a-zA-Z_0-9~]*)*", v) for v in key[1:])
                        or type(item["samples"]) is not int or item["samples"] <= 0 or key in counts):
                    raise ValueError("Invalid or duplicate call-chain count")
                counts[key] = item["samples"]
            if sum(counts.values()) != profile["by_component"].get("shared_library", 0):
                raise ValueError("Call-chain counts do not cover the leaf samples")
            lanes[run["lane"]].append(counts)

    def totals(indices):
        grouped = {lane: [] for lane in lanes}
        keys = set()
        for lane, rounds in lanes.items():
            for counts in rounds:
                by_key = Counter()
                for path, n in counts.items():
                    key = tuple(path[i] for i in indices)
                    by_key[key] += n
                    keys.add(key)
                grouped[lane].append(by_key)
        out = []
        for key in sorted(keys):
            router = [r[key] for r in grouped["router"]]
            retained = [r[key] for r in grouped["retained"]]
            diffs = [v-r for v, r in zip(retained, router)]
            out.append({**dict(zip((fields[i] for i in indices), key)), "router": sum(router),
                        "retained": sum(retained), "median_extra_samples": median(diffs),
                        "rounds_higher": sum(v > 0 for v in diffs)})
        return sorted(out, key=lambda x: -x["retained"])

    summary["mappings"] = totals((0,))
    summary["functions"] = totals((0, 1))
    summary["envoy_callers"] = totals((0, 3))
    summary["paths"] = totals((0, 1, 2, 3))
    return summary


def guest_run_counts(run, index, window_exchanges, names):
    windows = run["windows"]
    modes = ["on", "off", "off", "on"] if index % 2 else ["off", "on", "on", "off"]
    if ([w["mode"] for w in windows] != modes or
            any(w["exchanges"] != window_exchanges or not isfinite(w["p95_ms"]) or w["p95_ms"] <= 0 or
                w["workers_total_us"] <= 0 for w in windows)):
        raise ValueError("Incomplete pilot windows")
    exchanges = 16 + 4 * window_exchanges
    counters = run["counters"]
    traffic_counters = ("upstream_connections", "upstream_requests", "downstream_connections", "downstream_requests")
    if (run["full_handshakes"] != exchanges or
            counters["success_events"] != {"request": exchanges, "response": exchanges} or
            any(counters[k] != exchanges for k in traffic_counters)):
        raise ValueError("Incomplete pilot traffic")
    profile = run["profile"]
    workers, coverage, counts = profile["worker_samples"], profile["coverage"], profile["function_samples"]
    allowed = {"outside_perf_map", "resolved", "changed", "ambiguous", "unmapped", "other_v8_code"}
    if (len(workers) != 2 or not counts or not counts.keys() <= names.keys() or
            not coverage.keys() <= allowed or any(type(n) != int or n <= 0
            for n in [*workers, *counts.values(), *coverage.values()]) or
            sum(coverage.values()) != sum(workers) or sum(counts.values()) != coverage.get("resolved")):
        raise ValueError("Inconsistent guest sample totals")
    return counts, dict(worker_samples=sum(workers), perf_map=sum(workers) - coverage.get("outside_perf_map", 0),
                        resolved=coverage["resolved"])


def summarize_extended_guest(record):
    reference = json.loads((Path(__file__).resolve().parents[1] / "tests/host/guest-symbols-repeat.json").read_bytes())
    if (record["synthetic_only"] is not True or record["frequency_hz"] != 199 or record["v8_inlining"] != "default"
            or record["envoy_image"] != reference["envoy_image"] or record["wasm_sha256"] != reference["wasm_sha256"]["retained"]
            or not re.fullmatch(r"sha256:[a-f0-9]{64}", record["profiler_image"])
            or len(record["runs"]) != 6 or any(r["lane"] != "retained" for r in record["runs"])):
        raise ValueError("Unexpected extended guest experiment")
    entries = record["symbols"]
    names = {str(entry["index"]): entry["name"] for entry in entries}
    first, count = record["first_defined_index"], record["definition_count"]
    if (len(entries) != len(names) or first != reference["first_defined_index"]["retained"]
            or count != reference["definition_counts"]["retained"]
            or any(not first <= e["index"] < first + count for e in entries)):
        raise ValueError("Mismatched retained guest definitions")
    totals, wins = Counter(), Counter()
    rows, counts_by_run = [], []
    for i, run in enumerate(record["runs"]):
        discarded = run["discarded_tls_eof_runs"]
        if type(discarded) != int or discarded not in (0, 1):
            raise ValueError("Invalid count of interrupted runs")
        counts, row = guest_run_counts(run, i, 2048, names)
        counts_by_run.append(counts)
        totals.update(counts)
        max_count = max(counts.values())
        leaders = sorted(int(idx) for idx, n in counts.items() if n == max_count)
        if len(leaders) == 1:
            wins[leaders[0]] += 1
        rows.append(dict(**row, leaders=leaders, discarded_tls_eof_runs=discarded))
    if totals.keys() != names.keys():
        raise ValueError("Unexpected unsampled symbol")
    ranked = [dict(index=int(idx), name=names[idx], samples=n, outright_leads=wins[int(idx)],
                   per_run=[counts.get(idx, 0) for counts in counts_by_run])
              for idx, n in sorted(totals.items(), key=lambda item: (-item[1], int(item[0])))]
    return dict(runs=rows, selected_index=next((idx for idx, n in wins.items() if n >= 4), None),
                retained_functions=ranked)


def summarize_guest_symbols(record):
    roles = [("control", "disabled"), ("control", "default"), ("retained", "default"), ("retained", "default")]
    runs = record["runs"]
    if (record["synthetic_only"] is not True or record["frequency_hz"] != 199 or
            [(r["lane"], r["v8_inlining"]) for r in runs] != roles):
        raise ValueError("Unexpected guest pilot design")
    reference = json.loads((Path(__file__).resolve().parents[1] / "tests/host/worker-profile.json").read_bytes())
    if (record["wasm_sha256"]["retained"] != reference["wasm_sha256"] or
            record["envoy_image"] != reference["envoy_image"] or
            record["wasm_sha256"]["control"] == record["wasm_sha256"]["retained"]):
        raise ValueError("Mismatched guest pilot artifacts")

    names = {}
    seen = {"control": set(), "retained": set()}
    for lane in seen:
        entries = record["symbols"][lane]
        names[lane] = {str(entry["index"]): entry["name"] for entry in entries}
        first = record["first_defined_index"][lane]
        end = first + record["definition_counts"][lane]
        if len(entries) != len(names[lane]) or any(not first <= e["index"] < end for e in entries):
            raise ValueError("Invalid sampled symbol table")
    known = str(record["known_control_index"])
    if names["control"].get(known) != "veilguard_policy::body::symbol_pilot_spin":
        raise ValueError("Invalid calibration symbol")

    rows = []
    retained = []
    for i, run in enumerate(runs):
        lane = run["lane"]
        counts, row = guest_run_counts(run, i, 256, names[lane])
        if i == 0 and (counts.get(known, 0) < 10 or 2 * counts[known] <= row["resolved"]):
            raise ValueError("Failed known-function calibration")
        seen[lane].update(counts)
        rows.append(dict(lane=lane, inlining=run["v8_inlining"], **row))
        if lane == "retained":
            retained.append(counts)

    if any(seen[lane] != names[lane].keys() for lane in seen):
        raise ValueError("Unexpected unsampled symbol")
    totals = Counter(retained[0]) + Counter(retained[1])
    ranked = [dict(index=int(idx), name=names["retained"][idx], samples=n,
                   per_run=[counts.get(idx, 0) for counts in retained])
              for idx, n in sorted(totals.items(), key=lambda item: (-item[1], int(item[0])))]
    return dict(runs=rows, retained_functions=ranked)


def summarize(record):
    if record["format"] in ("veilguard.phase2.client-placement/1", "veilguard.phase2.matched-placement/1",
                            "veilguard.phase2.default-vs-shared/1"):
        return summarize_client_placement(record)
    if record["format"] == "veilguard.phase2.extended-guest-profile/1":
        return summarize_extended_guest(record)
    if record["format"] == "veilguard.phase2.guest-symbols/1":
        return summarize_guest_symbols(record)
    if record["format"] == "veilguard.phase2.worker-callers/1":
        return summarize_worker_callers(record)
    if record["format"] == "veilguard.phase2.worker-profile/1":
        return summarize_worker_profile(record)
    if record["format"] == "veilguard.phase2.matched-window-scheduler/1":
        return summarize_switch_leader_matched(record, window_scheduler=True)
    if record["format"] == "veilguard.phase2.switch-leader-matched/1":
        return summarize_switch_leader_matched(record)
    if record["format"] == "veilguard.phase2.switch-leader-routers/1":
        return summarize_switch_leader_client(record, router_control=True)
    if record["format"] == "veilguard.phase2.switch-leader-client/1":
        return summarize_switch_leader_client(record)
    if record["format"] == "veilguard.phase2.switch-leader-evaluation/1":
        return summarize_warmed_evaluation(record, switch_leader=True)
    if record["format"] == "veilguard.phase2.warmed-evaluation/1":
        return summarize_warmed_evaluation(record)
    if record["format"] == "veilguard.phase2.fixed-evaluation/1":
        return summarize_fixed_evaluation(record)
    if record["format"] == "veilguard.phase2.alternating-fixed-body/1":
        return summarize_alternating_fixed_body(record)
    if record["format"] == "veilguard.phase2.alternating-dispatch/1":
        return summarize_alternating_dispatch(record)
    if record["format"] == "veilguard.phase2.alternating-router-control/1":
        return summarize_alternating_router_control(record)
    if record["format"] == "veilguard.phase2.alternating-windows/1":
        return summarize_alternating_windows(record)
    if record["format"] == "veilguard.phase2.release-windows/1":
        return summarize_release_controls(record, windows=True)
    if record["format"] in ("veilguard.phase2.upstream-connect/1", "veilguard.phase2.request-receipt/1", "veilguard.phase2.client-header-spans/1",
                            "veilguard.phase2.client-http-tail-phases/1",
                            "veilguard.phase2.client-tail-phases/1",
                            "veilguard.phase2.release-controls/1", "veilguard.phase2.linux-window-cpu/1",
                            "veilguard.phase2.linux-component-cpu/1"):
        return summarize_release_controls(record)
    if record["format"] == "veilguard.phase2.request-value-controls/1":
        return summarize_value_controls(record)
    if record["format"] == "veilguard.phase2.request-value-timing/1":
        return summarize_request_map(record, value_study=True)
    if record["format"] == "veilguard.phase2.request-map-timing/1":
        return summarize_request_map(record)
    if record["format"] == "veilguard.phase2.header-timing/1":
        return summarize_header_timing(record)
    if record["format"] in ("veilguard.phase2.post-tls/1", "veilguard.phase2.client-spans/1",
                            "veilguard.phase2.fixture-handling/1", "veilguard.phase2.fixture-workers/1",
                            "veilguard.phase2.cpu-headroom/1", "veilguard.phase2.handshakes/1"):
        return summarize_post_tls(record)
    if record["format"] == "veilguard.phase2.client-queue/1":
        return summarize_client_queue(record)
    if record["format"] == "veilguard.phase2.queue-quota/1":
        return summarize_queue_quota(record)
    if record["format"] == "veilguard.phase2.decoder-timing/1":
        return summarize_decoder_timing(record)
    if record["format"] in ("veilguard.phase2.success-events/1", "veilguard.phase2.borrowed-strings/1",
                            "veilguard.phase2.rule-reuse/1"):
        return summarize_sustained_trial(record)
    if record["format"] in ("veilguard.phase2.readback-words/1", "veilguard.phase2.opt-size/1", "veilguard.phase2.lto/1", "veilguard.phase2.scope-snapshot/1", "veilguard.phase2.single-pass/1"):
        return summarize_repeated_control_trial(record)
    if record["format"] == "veilguard.phase2.repeatability/1":
        return summarize_repeatability(record)
    if record["format"] == "veilguard.phase2.sustained-release/1":
        return summarize_sustained_release(record)
    if record["format"] == "veilguard.phase2.queue-workers/1":
        return summarize_queue_workers(record)
    if record["format"] in ("veilguard.phase2.response-release/1", "veilguard.phase2.queue-callback/1"):
        return summarize_response_release(record)
    if record["format"] == "veilguard.phase2.body-end/1":
        return summarize_delay_phases(record, "body_end_log", (), lane_field="observation")
    if record["format"] == "veilguard.phase2.stream-completion/1":
        return summarize_delay_phases(record, "completion_log", (), lane_field="observation")
    if record["format"] == "veilguard.phase2.delay-phases/1":
        return summarize_delay_phases(record, "phase_timed", ("tcp", "tls", "http"))
    if record["format"] == "veilguard.phase2.envoy-phases/1":
        return summarize_delay_phases(record, "envoy_timed", ("setup_and_write", "wait_for_headers", "read_and_close"))
    if record["format"] == "veilguard.phase2.http-phases/1":
        return summarize_delay_phases(record, "http_timed", ("setup_and_write", "wait_for_headers", "read_and_close"))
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
