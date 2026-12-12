"""Protect run order and the higher-rate comparison's eligibility rules."""

import importlib.util
import json
from email.message import Message
from itertools import permutations
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch


def script(name):
    source = Path(__file__).resolve().parents[2] / "scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bench = script("benchmark-connection-reuse")
report = script("summarize-rate-sweep")


class RateSweep(unittest.TestCase):
    def test_worker_profile_pairs_modes_on_each_proxy_and_requires_complete_samples(self):
        bench = script("benchmark-worker-profile")
        previous = json.loads(Path(__file__).with_name("switch-leader-matched.json").read_bytes())
        record = dict(previous, format="veilguard.phase2.worker-profile/1", frequency_hz=199,
                      event="cpu-clock:u", rounds=[])
        for i in range(8):
            lanes, modes = bench.round_order(i)
            row = []
            for lane in lanes:
                filter_on = lane == "retained"
                counters = next(p for p in previous["rounds"][i] if p["comparison"] == "enforcing")["counters"][lane]
                ws = [dict(mode=m, exchanges=256, p95_ms=10+i+filter_on*2+(m == "on")*(1+3*filter_on),
                           workers_total_us=256*(10+(m == "on"))) for m in modes]
                ticks = {"http_or_router": 10, "tls_or_crypto": 8+2*filter_on}
                row.append(dict(lane=lane, counters=counters, full_handshakes=1040, windows=ws,
                                profile=dict(by_component=ticks, worker_samples=[8, 10+2*filter_on])))
            record["rounds"].append(row)
        summary = report.summarize(record)
        self.assertEqual(summary["paired_samples"]["tls_or_crypto"], dict(median_extra_samples=2, rounds_higher=8))
        self.assertEqual(summary["enforcement"]["off"], dict(median_p95_gap_ms=2, within_target=16, positions=16))
        self.assertEqual(summary["enforcement"]["on"]["within_target"], 0)
        self.assertEqual(summary["sampling_on_minus_off"]["retained"], dict(median_p95_ms=4, median_worker_cpu_us_per_exchange=1))
        sample = record["rounds"][1][0]["profile"]
        sample["worker_samples"][0] += 1
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_orders_rotate_before_repeating(self):
        orders = [bench.sweep_rates(i) for i in range(8)]
        self.assertEqual(set(orders[:6]), set(permutations((300, 450, 600))))
        for position in range(3):
            column = [order[position] for order in orders]
            for rate in bench.SWEEP_RATES:
                self.assertIn(column.count(rate), (2, 3))

    def test_one_slot_limit_uses_exact_count_and_both_rates(self):
        run = {"requests_per_second": 600, "schedule": {"late_by_slot": 13, "starts_per_second": 600}}
        self.assertTrue(report.on_schedule(run, 600, 256))
        run["schedule"]["late_by_slot"] = 14
        self.assertFalse(report.on_schedule(run, 600, 256))
        run["schedule"]["late_by_slot"] = 0
        run["schedule"]["starts_per_second"] = 569
        self.assertFalse(report.on_schedule(run, 600, 256))
        run["schedule"]["starts_per_second"] = 600
        run["requests_per_second"] = 569
        self.assertFalse(report.on_schedule(run, 600, 256))

    def test_empty_subset_has_no_latency_estimate(self):
        self.assertEqual(report.paired_stats([]), {"pairs": 0})

    def test_completion_tail_keeps_whole_streams_and_threshold_ties(self):
        data = (b"3 4 2 10\n" * 17 + b"31 2 1 34\n" + b"1 2 30 34\n" + b"1 2 50 53\n")
        result = bench.completion_stats(data, 20)
        self.assertEqual(result["total_p95_us"], 34)
        tail = result["at_or_above_total_p95"]
        self.assertEqual(tail["streams"], 3)
        self.assertEqual(tail["response_forward"]["sum_us"], 81)
        self.assertEqual(tail["before_forward"]["sum_us"], 33)
        self.assertEqual(result["all"]["response_forward"]["p95_us"], 30)

    def test_completion_parser_rejects_missing_extra_and_inconsistent_fields(self):
        for data in (b"", b"1 2 - 3", b"1 2 3 6 extra", b"1 2 3 5", b"1 2 3 9", b"1 2 3 6\n1 2 3 6"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                bench.completion_stats(data, 1)

    def test_body_end_keeps_both_orders_and_unresolved_ties(self):
        data = b"2 3 6 11 20 25\n2 3 9 14 2 7\n2 3 5 10 5 10"
        result = bench.completion_stats(data, 3, body_end=True)
        all_rows = result["all"]
        for field in ("downstream_first", "same_microsecond", "upstream_complete_first"):
            self.assertEqual(all_rows[field], 1)
        self.assertEqual(all_rows["upstream_receipt"]["sum_us"], 27)
        self.assertEqual(all_rows["forward_during_receipt"]["sum_us"], 13)
        self.assertEqual(all_rows["forward_after_receipt"]["sum_us"], 7)
        self.assertEqual(all_rows["signed_gap"]["sum_us"], -7)
        self.assertEqual(result["at_or_above_total_p95"]["streams"], 2)
        with self.assertRaises(ValueError):
            bench.completion_stats(b"2 3 6 11 20 19", 1, body_end=True)


class ResponseRelease(unittest.TestCase):
    def setUp(self):
        self.release = script("benchmark-response-release")

    def test_tail_ranks_post_receipt_and_keeps_guest_fields_on_the_same_stream(self):
        low = b"100 2 6 108 4 106 9 2 tick\n"
        high = b"1 2 15 18 2 5 1 11 queue\n"
        result = self.release.stream_stats(low * 18 + high * 2, 20, joined=True)
        self.assertEqual(result["post_receipt_p95_us"], 13)
        tail = result["at_or_above_post_receipt_p95"]
        self.assertEqual(tail["release_source"], {"queue": 2, "tick": 0})
        self.assertEqual(tail["response_evaluate"]["sum_us"], 2)
        self.assertEqual(tail["approval_wait"]["sum_us"], 22)

    def test_incomplete_or_unexpected_sample_fails_closed(self):
        spans = b"100 2 6 108 4 106"
        for suffix in (b"", b" 1 2 -", b" 1 -2 queue", b" 1 2 queue extra", b" 123456789 2 tick"):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                self.release.stream_stats(spans + suffix, 1, joined=True)
        for data, expected, joined in ((spans + b" 1 2 queue", 1, False), (spans, 2, False),
                                      (b"100 2 6 90 4 106 1 2 queue", 1, True)):
            with self.assertRaises(ValueError):
                self.release.stream_stats(data, expected, joined=joined)

    def test_summary_handles_no_qualifying_pairs(self):
        lanes = []
        for build, mode in self.release.LANES:
            lane = {"build": build, "observation": mode, "p95_ms": 3, "requests_per_second": 550,
                    "schedule": {"late_by_slot": 14, "starts_per_second": 550}}
            if mode != "off":
                data = b"100 2 6 108 4 106" + (b" 1 2 queue" if mode == "joined" else b"")
                lane["completion"] = self.release.stream_stats(data, 1, joined=mode == "joined")
            lanes.append(lane)
        record = {"format": "veilguard.phase2.response-release/1", "rounds": [lanes],
                  "scheduled_requests_per_second": 550, "timed_per_proxy": 256}
        result = report.summarize(record)
        self.assertEqual(result["observed"]["diagnostic_joined"]["all"]["approval_wait_mean_us"], 2)
        for effect in result["paired_effects"].values():
            self.assertEqual(effect["on_schedule"], {"pairs": 0})
        lanes[-1] = lanes[0]
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_queue_phases_reconcile_and_watchdogs_have_separate_denominators(self):
        queue = b"1 2 15 18 2 5 1 11 queue 1 8 2\n"
        tick = b"2 1 8 11 2 5 2 5 tick\n"
        result = self.release.stream_stats(queue * 2 + tick * 18, 20, joined=True, queue_timing=True)
        all_sources = result["all"]["by_source"]
        self.assertEqual(all_sources["queue"], {"streams": 2, "approval_wait_us": 22, "post_receipt_us": 26,
                                               "through_enqueue_us": 2, "delivery_us": 16, "callback_us": 4})
        self.assertEqual(all_sources["tick"], {"streams": 18, "approval_wait_us": 90, "post_receipt_us": 108})
        tail = result["at_or_above_post_receipt_p95"]["by_source"]
        self.assertEqual(tail["tick"]["streams"], 0)
        self.assertEqual(tail["queue"], all_sources["queue"])

    def test_queue_sample_requires_three_bounded_durations_only_for_queue_releases(self):
        for sample in (b"1 3 queue", b"1 3 queue 1 2 3", b"1 3 queue - 2 1", b"1 3 queue 0 3 0 extra",
                       b"1 3 tick 1 2 0", b"1 3 other 1 2 0", b"1 3 queue 123456789 2 0"):
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                self.release.release_sample(sample, True)

    def test_only_diagnostic_builds_accept_one_closed_timing_record_per_redaction(self):
        wire = script("test-policy-host")
        event = wire.expected_event("response", "fields_removed")
        prefix = b"wasm log fixture: "
        decision = prefix + json.dumps(event, separators=(",", ":")).encode() + b"\n"
        timing = prefix + b"vg_bench response 10 5 queue\n"
        wire.validate_events(decision, [event], timing_events=False)
        wire.validate_events(decision + timing, [event], timing_events=True)
        with self.assertRaises(AssertionError):
            wire.validate_events(decision.replace(b'":"', b'": "'), [event], timing_events=False)
        for enabled, extra in ((False, timing), (True, b""), (True, timing * 2),
                               (True, timing.replace(b"response", b"request")),
                               (True, timing.replace(b"queue", b"queue extra"))):
            with self.assertRaises(AssertionError):
                wire.validate_events(decision + extra, [event], timing_events=enabled)

    def test_worker_count_pairs_match_within_round_and_exclude_missing_queue_releases(self):
        def batch(n, build, delay, *, late=0, tick=False):
            run = {"build": build, "workers": n, "observation": "off" if build == "retained" else "joined",
                   "requests_per_second": 550, "p95_ms": 3 + n, "schedule": {"late_by_slot": late, "starts_per_second": 550},
                   "cpu_throttling": {"nr_throttled": n - 1, "nr_periods": 5, "throttled_usec": (n - 1) * 100}}
            if build == "diagnostic":
                sample = b"1 5 tick" if tick else f"1 {delay + 2} queue 1 {delay} 1".encode()
                run["completion"] = self.release.stream_stats(b"1 2 15 18 2 5 " + sample, 1, joined=True, queue_timing=True)
            return run

        def block(late=0, tick=False):
            return [batch(2, "diagnostic", 20), batch(1, "retained", 0), batch(2, "retained", 0),
                    batch(1, "diagnostic", 5, late=late, tick=tick)]

        record = {"format": "veilguard.phase2.queue-workers/1", "rounds": [block(), block(late=14, tick=True)],
                  "scheduled_requests_per_second": 550, "timed_per_proxy": 256}
        stats = report.summarize(record)["diagnostic"]
        all_pairs, qualified = stats["all_pairs"], stats["on_schedule_pairs"]
        self.assertEqual((all_pairs["pairs"], qualified["pairs"]), (2, 1))
        self.assertEqual(all_pairs["one_worker"]["on_schedule"], 1)
        self.assertEqual(all_pairs["two_workers"]["nr_throttled"], 2)
        self.assertEqual(all_pairs["one_worker"]["all"]["tick"]["streams"], 1)
        self.assertEqual(qualified["median_client_p95_delta_ms_one_minus_two"], -1)
        self.assertEqual(all_pairs["all_queue_difference"], {"pairs": 1, "lower_with_one_worker": 1,
                                                             "median_mean_delivery_delta_us_one_minus_two": -15})
        record["rounds"] = [block(late=14, tick=True)]
        empty = report.summarize(record)["diagnostic"]["on_schedule_pairs"]
        self.assertEqual(empty["pairs"], 0)
        self.assertNotIn("median_client_p95_delta_ms_one_minus_two", empty)
        record["rounds"][0][-1] = record["rounds"][0][0]
        with self.assertRaises(ValueError):
            report.summarize(record)


class SustainedRelease(unittest.TestCase):
    def test_client_spans_join_by_slot_and_keep_warmups_out_of_client_groups(self):
        bench = script("benchmark-client-queue")
        probe = bench.ClientSpanProbe()
        probe.marks = {s: (0, 1000, 2000, 3000, 4000 + s * 1000, 5000 + s * 1000) for s in range(256)}
        observed = probe.summarize({"latency_ms": {"p95": .247}}, 0)

        def line(slot, before):
            return f"{slot} {before} 1 4 {before + 5} 2 {before + 3}".encode()

        lines = [line("-", 10000)] * 16 + [line(s, s) for s in reversed(range(256))]
        def join(rows):
            return probe.join(b"\n".join(rows), 272)

        joined = join(lines)
        slow = joined["slow_client"]
        self.assertEqual(slow["before_forward_us"], sum(range(243, 256)))
        self.assertEqual(joined["other_clients"]["before_forward_us"], sum(range(243)))
        self.assertEqual(slow["forward_after_receipt_us"], 13 * 2)
        for invalid in [lines[:-1], lines[1:], [*lines, lines[0]], [*lines[:-1], lines[-2]],
                        [*lines[:-1], line(256, 1)], [*lines[:-1], line("00", 1)],
                        [*lines[:-1], b"0 1 1 4 200 2 4"]]:
            with self.assertRaises(ValueError):
                join(invalid)

        profiles = ("router", "retained", "router_timed", "retained_timed")
        p95 = dict(zip(profiles, (2, 5, 6, 4)))
        blocks = [[dict(profile=k, cpu_period_us=p, p95_ms=p95[k], observation=observed, completion=joined)
                   for p, k in bench.round_order(i, profiles)] for i in range(8)]
        record = {"format": "veilguard.phase2.client-spans/1", "rounds": blocks,
                  "target_added_p95_ms": 2, "timed_per_proxy": 256}
        stats = report.summarize(record)[100000]
        self.assertEqual(stats["within_target"], 0)
        self.assertEqual(stats["median_probe_p95_delta_ms"], {"router": 4, "retained": -1})
        self.assertEqual(stats["slow_client"]["before_forward"]["retained_mean_ms"], .249)
        slow["forward_after_receipt_us"] += 1
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_fixture_worker_comparison_pairs_independent_release_controls_within_round(self):
        bench = script("benchmark-fixture-workers")
        # Carry over valid measured cohort partitions and give the ordinary controls
        # asymmetric round effects so subtracting medians gives the wrong answer.
        previous = json.loads(Path(__file__).with_name("fixture-handling.json").read_bytes())
        blocks = []
        old_scores = [1] * 5 + [10] * 3
        new_scores = [3] * 3 + [12] * 5
        for i, block in enumerate(previous["rounds"]):
            sources = {(x["cpu_period_us"], x["profile"]): x for x in block}
            runs = []
            for mode, profile in bench.bench.round_order(i, bench.PROFILES, bench.MODES):
                source = sources[100000 if mode == "per_connection" else 10000, profile]
                run = dict(source, fixture_mode=mode, cpu_period_us=100000)
                baseline = 10 if mode == "per_connection" else 9
                if profile == "router":
                    run["p95_ms"] = baseline
                elif profile == "retained":
                    run["p95_ms"] = baseline + (old_scores if mode == "per_connection" else new_scores)[i]
                runs.append(run)
            blocks.append(runs)
        record = dict(previous, format="veilguard.phase2.fixture-workers/1", rounds=blocks)
        result = report.summarize(record)
        by_fixture = result["by_fixture"]
        self.assertEqual(by_fixture["per_connection"]["within_target"], 5)
        self.assertEqual(by_fixture["prestarted"]["within_target"], 0)
        effect = result["prestarted_minus_per_connection"]["ordinary_p95"]
        self.assertEqual(effect["router"]["median_delta_ms"], -1)
        self.assertEqual(effect["retained_minus_router"]["delta_ms"], [2, 2, 2, 11, 11, 2, 2, 2])
        self.assertEqual(effect["retained_minus_router"]["median_delta_ms"], 2)
        self.assertEqual(effect["retained_minus_router"]["lower_rounds"], 0)
        blocks[0][0]["cpu_period_us"] = 10000
        with self.assertRaises(ValueError):
            report.summarize(record)
        blocks[0][0] = blocks[0][1]
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_handshake_study_rejects_mixed_sessions_and_scores_the_full_handshake_control(self):
        previous = json.loads(Path(__file__).with_name("cpu-headroom.json").read_bytes())
        record = dict(previous, format="veilguard.phase2.handshakes/1", cpu_period_us=100000, cpu_limit_cores=1,
                      handshake_modes=["full", "resumed"], release_handshake_mode="full", tls_version="TLSv1.3")
        for block in record["rounds"]:
            for row in block:
                resumed = row["cpu_limit_cores"] == 2
                row["handshake_mode"] = "resumed" if resumed else "full"
                row["handshakes"] = dict(warmup_full=4 if resumed else 16, warmup_resumed=12 if resumed else 0,
                                         timed_full=0 if resumed else 256, timed_resumed=256 if resumed else 0)
                row["p95_ms"] = 5 if row["profile"] == "router" else 6 if resumed else 9
        summary = report.summarize(record)
        self.assertEqual(summary["by_handshake"]["full"]["within_target"], 0)
        self.assertEqual(summary["by_handshake"]["resumed"]["within_target"], 8)
        self.assertEqual(summary["resumed_minus_full"]["ordinary_p95"]["retained_minus_router"]["median_delta_ms"], -3)
        row = next(r for r in record["rounds"][0] if r["handshake_mode"] == "resumed")
        row["handshakes"].update(timed_full=1, timed_resumed=255)
        with self.assertRaises(ValueError):
            report.summarize(record)
        row["handshakes"].update(timed_full=0, timed_resumed=256)
        row["downstream_connections"] -= 1
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_cpu_quota_study_scores_release_and_throttling_against_each_quota_router(self):
        previous = json.loads(Path(__file__).with_name("fixture-workers.json").read_bytes())
        record = dict(previous, format="veilguard.phase2.cpu-headroom/1", cpu_limits_cores=[1, 2],
                      release_cpu_limit_cores=1, fixture_mode="per_connection")
        for block in record["rounds"]:
            for row in block:
                cores = 1 if row["fixture_mode"] == "per_connection" else 2
                row.update(cpu_limit_cores=cores, fixture_mode="per_connection")
                if row["profile"].endswith("_timed"):
                    continue
                plain = row["profile"] == "router"
                row["p95_ms"] = (4 if plain else 9) if cores == 1 else (3 if plain else 4)
                throttle_us = (3000 if plain else 9000) if cores == 1 else (1000 if plain else 0)
                row["cpu_throttling"] = dict(nr_periods=5, nr_throttled=int(throttle_us > 0),
                                             throttled_usec=throttle_us)
        result = report.summarize(record)
        one, two = (result["by_cpu_limit"][n] for n in (1, 2))
        self.assertEqual((one["within_target"], two["within_target"]), (0, 8))
        self.assertEqual((one["median_added_p95_ms"], two["median_added_p95_ms"]), (5, 1))
        self.assertEqual(two["ordinary_profiles"]["retained"]["throttled_batches"], 0)
        self.assertEqual(one["ordinary_profiles"]["retained"]["median_throttled_ms"], 9)
        effects = result["two_cpus_minus_one"]
        self.assertEqual(effects["ordinary_p95"]["retained_minus_router"]["delta_ms"], [-4] * 8)
        self.assertEqual(effects["ordinary_throttled_time"]["retained_minus_router"]["median_delta_ms"], -7)
        row = record["rounds"][0][0]
        for field, value in (("fixture_mode", "prestarted"), ("cpu_period_us", 10000), ("cpu_limit_cores", 3)):
            original = row[field]
            row[field] = value
            with self.assertRaises(ValueError):
                report.summarize(record)
            row[field] = original
        record["release_cpu_limit_cores"] = 2
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_fixture_handling_matches_slots_and_splits_the_upstream_span(self):
        bench = script("benchmark-client-queue")
        probe = bench.ClientSpanProbe()
        probe.marks = {s: (0, 1000, 2000, 3000, 4000, 5000 + s * 1000) for s in range(256)}
        observed = probe.summarize({"latency_ms": {"p95": .247}}, 0)

        def line(slot, send):
            return f"{slot} 0 300 1 301 1 301 {send} {299 - send}".encode()

        lines = [line("-", 1)] * 16 + [line(s, s) for s in reversed(range(256))]
        data = b"\n".join(lines)
        durations = [1000 * s for s in range(256)]
        joined = probe.join(data, 272, fixture_ns=durations)
        slow = joined["slow_client"]
        self.assertEqual(slow["fixture_handling_ns"], 1000 * sum(range(243, 256)))
        self.assertEqual(slow["upstream_send_us"], sum(range(243, 256)))
        self.assertEqual(slow["after_upstream_send_us"], sum(299 - i for i in range(243, 256)))
        for invalid in [durations[:-1], [None, *durations[1:]], [-1, *durations[1:]], [False, *durations[1:]]]:
            with self.assertRaises(ValueError):
                probe.join(data, 272, fixture_ns=invalid)
        for ending in [b"- 299", b"1 301", b"0 298", b"1"]:
            with self.assertRaises(ValueError):
                probe.join(data.rsplit(b" ", 2)[0] + b" " + ending, 272, fixture_ns=durations)

        profiles = ("router", "retained", "router_timed", "retained_timed")
        p95 = dict(zip(profiles, (3, 6, 8, 2)))
        rounds = [[dict(profile=k, cpu_period_us=p, p95_ms=p95[k], observation=observed, completion=joined)
                   for p, k in bench.round_order(i, profiles)] for i in range(8)]
        record = {"format": "veilguard.phase2.fixture-handling/1", "rounds": rounds,
                  "timed_per_proxy": 256, "target_added_p95_ms": 2}
        stats = report.summarize(record)[100000]
        self.assertEqual(stats["within_target"], 0)
        self.assertEqual(stats["slow_client"]["fixture_handling"]["retained_mean_ms"], .249)
        self.assertEqual(stats["slow_client"]["upstream_send"]["router_mean_ms"], .249)
        slow["after_upstream_send_us"] -= 1
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_post_tls_phases_partition_whole_client_cohorts(self):
        bench = script("benchmark-client-queue")
        probe = bench.PostTlsProbe()
        for i in reversed(range(256)):
            # The slowest exchanges have long TLS and a *shorter* header wait.
            secured = 100000 if i < 243 else 200000
            written = secured + 1000
            headers = written + (3000 if i < 243 else 2000)
            probe.rows.append((0, 1000, secured, written, headers, headers + 1000))
        observed = probe.summarize({"latency_ms": {"p95": 0.105}}, 0)
        self.assertEqual(observed["slow_client"]["wait_for_headers_ns"], 13 * 2000)
        self.assertEqual(observed["other_clients"]["tls_ns"], 243 * 99000)
        profiles = ("router", "retained", "router_timed", "retained_timed")
        p95 = dict(zip(profiles, (3, 5, 6, 11)))
        blocks = [[dict(profile=k, cpu_period_us=p, p95_ms=p95[k], observation=observed)
                   for p, k in bench.round_order(i, profiles)] for i in range(8)]
        record = {"format": "veilguard.phase2.post-tls/1", "rounds": blocks,
                  "target_added_p95_ms": 2, "timed_per_proxy": 256}
        summary = report.summarize(record)[100000]
        self.assertEqual(summary["within_target"], 8)
        self.assertEqual(summary["median_probe_p95_delta_ms"], {"router": 3, "retained": 6})
        self.assertEqual(summary["slow_client"]["wait_for_headers"]["router_mean_ms"], .002)
        observed["slow_client"]["request_write_ns"] += 1
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_client_queue_header_requires_one_reconciled_sample(self):
        bench = script("benchmark-client-queue")
        for fields, expected in [(["8 15 queue 2 10 3"], 10), (["8 20 tick"], None)]:
            headers = Message()
            headers["x-veilguard-lab-response"] = fields[0]
            self.assertEqual(bench.delivery_time(headers), expected)
        for fields in ([], ["8 15 queue 2 11 3"], ["8 20 tick", "8 20 tick"]):
            headers = Message()
            for value in fields:
                headers["x-veilguard-lab-response"] = value
            with self.assertRaises(ValueError):
                bench.delivery_time(headers)

    def test_client_queue_ranks_clients_before_selecting_queue_releases(self):
        bench = script("benchmark-client-queue")
        probe = bench.ClientQueueProbe()
        for i in reversed(range(256)):
            delivery = 1
            if i < 10 or i >= 253:
                delivery = 100
            elif i == 10:
                delivery = 2
            elif i == 252:
                delivery = None
            probe.rows.append(bench.Exchange(1000000 + i * 1000, 100000, 300000, delivery))
        observed = probe.summarize({"latency_ms": {"p95": 1.242}}, 0)
        self.assertEqual(observed["queue_p95_us"], 2)
        slow = observed["slow_client"]
        self.assertEqual((slow["exchanges"], slow["watchdog_releases"], slow["slow_queue_releases"]), (13, 1, 3))
        self.assertEqual(observed["other_clients"]["slow_queue_releases"], 11)
        orders = [bench.round_order(i) for i in range(8)]
        for column in zip(*orders):
            self.assertEqual(len(set(column)), 8)
        self.assertEqual({pair for order in orders for pair in zip(order, order[1:])}, set(permutations(orders[0], 2)))
        blocks = [[dict(cpu_period_us=p, profile=k, p95_ms=(3 if k == "retained" else 1),
                        observation=observed) for p, k in order] for order in orders]
        result = report.summarize({"format": "veilguard.phase2.client-queue/1", "rounds": blocks,
                                   "target_added_p95_ms": 2, "timed_per_proxy": 256})
        self.assertEqual(result[100000]["within_target"], 8)
        self.assertEqual(result[10000]["slow_client"]["slow_queue_releases"], 24)
        with self.assertRaises(ValueError):
            report.client_queue_cohort([dict(slow, other_ns=slow["other_ns"] + 1)], 13)

    def test_quota_score_uses_same_period_router_and_paired_queue_means(self):
        bench = script("benchmark-sustained-release")
        orders = [bench.quota_order(i) for i in range(6)]
        for column in zip(*orders):
            self.assertEqual(len(set(column)), 6)
        neighbors = [pair for order in orders for pair in zip(order, order[1:])]
        self.assertEqual(set(neighbors), set(permutations(orders[0], 2)))
        blocks = []
        for index, order in enumerate(orders):
            block = []
            for profile, period in order:
                short = period == 10000
                p95 = 7 if short else 10
                if profile == "retained":
                    p95 += 1 if short else 4
                run = dict(profile=profile, cpu_period_us=period, p95_ms=p95, workers_total_us=400,
                           requests_per_second=600, cpu_throttling={"nr_throttled": 1, "nr_periods": 5})
                if profile == "diagnostic":
                    sources = {"queue": 2, "tick": 0}
                    all_rows = {"streams": 2, "release_source": sources, "by_source": {
                        "queue": {"streams": 2, "delivery_us": 10 if short else 20}, "tick": {"streams": 0}}}
                    tail = {"by_source": {"queue": {"streams": 0, "delivery_us": 0}, "tick": {"streams": 1}}}
                    run["completion"] = {"all": all_rows, "at_or_above_post_receipt_p95": tail if short and index == 0 else all_rows}
                block.append(run)
            blocks.append(block)
        record = {"format": "veilguard.phase2.queue-quota/1", "rounds": blocks, "warmup_per_proxy": 0,
                  "timed_per_proxy": 2, "target_added_p95_ms": 2}
        summary = report.summarize(record)
        self.assertEqual(summary["periods_us"][100000]["within_target"], 0)
        self.assertEqual(summary["periods_us"][10000]["within_target"], 6)
        self.assertEqual(summary["short_minus_long"]["median_added_p95_delta_ms"], -3)
        self.assertEqual(summary["short_minus_long"]["at_or_above_post_receipt_p95"],
                         {"pairs_with_queue_releases": 5, "lower_at_10ms": 5, "median_delivery_delta_us": -5})
        blocks[0][0] = blocks[0][1]
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_decoder_timing_pairs_fixture_direction_and_round(self):
        bench = script("benchmark-decoder-timing")
        blocks = []
        positions = {}
        for index in range(6):
            block = []
            for position, (case, decoder) in enumerate(bench.round_order(index)):
                positions.setdefault((case, decoder), []).append(position)
                # The difference of the two marginal medians disagrees with the paired median.
                value = 10 + index * 10
                if decoder == "borrowed":
                    value += (-2, -2, 25, 25, -2, -2)[index]
                block.append(dict(fixture=case, decoder=decoder, success_events={"request": 272, "response": 272},
                                  evaluation_us={"request": {"median": value, "p95": value + 5},
                                                 "response": {"median": 7, "p95": 9}}))
            blocks.append(block)
        for slots in positions.values():
            self.assertEqual(sorted(slots), list(range(6)))
        record = {"format": "veilguard.phase2.decoder-timing/1", "warmup_per_proxy": 16,
                  "timed_per_proxy": 256, "rounds": blocks}
        summary = report.summarize(record)
        for case in bench.CASES:
            self.assertEqual(summary[case]["request"]["p95"]["median_paired_delta_us"], -2)
            self.assertEqual(summary[case]["request"]["p95"]["lower_rounds"], 4)
            self.assertEqual(summary[case]["response"]["median"]["tied_rounds"], 6)
        blocks[0].pop()
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_scored_pair_stays_adjacent_and_order_is_balanced(self):
        bench = script("benchmark-sustained-release")
        orders = [bench.round_order(i) for i in range(8)]
        self.assertEqual(len(set(orders)), 8)
        for order in orders:
            self.assertEqual(abs(order.index("retained") - order.index("router")), 1)
        for i in range(4):
            self.assertEqual(sum(row[i] == "retained" for row in orders), 2)

    def test_only_ordinary_pairs_score_and_exact_target_passes(self):
        base = {"requests_per_second": 550, "workers_total_us": 450000,
                "cpu_throttling": {"nr_throttled": 2, "nr_periods": 5}}
        sources = {"by_source": {"queue": {"streams": 1, "delivery_us": 7}, "tick": {"streams": 0}}}
        def block(guest):
            return [dict(base, profile="diagnostic", p95_ms=70,
                         completion={"all": sources, "at_or_above_post_receipt_p95": sources}),
                    dict(base, profile="reference_router", p95_ms=30),
                    dict(base, profile="retained", p95_ms=guest), dict(base, profile="router", p95_ms=8.001)]
        record = {"format": "veilguard.phase2.sustained-release/1", "target_added_p95_ms": 2,
                  "rounds": [block(10.001), block(10.002)]}
        result = report.summarize(record)
        self.assertEqual(result["added_p95_ms"], [2, 2.001])
        self.assertEqual(result["within_target"], 1)
        self.assertEqual(result["profiles"]["diagnostic"]["all"]["queue"]["delivery_mean_us"], 7)
        record["rounds"][0][0] = record["rounds"][0][1]
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_event_trial_uses_ordinary_router_and_checks_each_direction(self):
        bench = script("benchmark-sustained-release")
        orders = [bench.trial_order(i) for i in range(8)]
        for position in range(4):
            self.assertEqual(sorted(row[position] for row in orders), sorted(orders[0] * 2))
        block = []
        for lane, p95, cpu in (("router", 8, 400), ("retained", 14, 460), ("source_control", 12, 470), ("trial", 10, 455)):
            count = 0 if lane == "router" else 272
            block.append(dict(profile=lane, p95_ms=p95, workers_total_us=cpu * 1000, requests_per_second=600,
                              cpu_throttling={"nr_throttled": 1, "nr_periods": 5},
                              success_events={"request": count, "response": count}))
        record = {"format": "veilguard.phase2.success-events/1", "rounds": [block], "warmup_per_proxy": 16,
                  "timed_per_proxy": 256, "target_added_p95_ms": 2}
        stats = report.summarize(record)
        record["format"] = "veilguard.phase2.borrowed-strings/1"
        self.assertEqual(report.summarize(record), stats)
        self.assertEqual(stats["profiles"]["trial"]["within_target"], 1)
        self.assertEqual(stats["trial_minus_source_control"]["median_p95_delta_ms"], -2)
        self.assertEqual(stats["trial_minus_source_control"]["median_cpu_delta_ms"], -15)
        record["format"] = "veilguard.phase2.rule-reuse/1"
        for run in block:
            run["handshakes"] = {"warmup_full": 16, "warmup_resumed": 0, "timed_full": 256, "timed_resumed": 0}
        self.assertEqual(report.summarize(record), stats)
        block[-1]["handshakes"].update(timed_full=255, timed_resumed=1)
        with self.assertRaises(ValueError):
            report.summarize(record)
        block[-1]["handshakes"].update(timed_full=256, timed_resumed=0)
        block[-1]["success_events"] = {"request": 273, "response": 271}
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_alternating_windows_check_lead_order_timing_and_matched_scores(self):
        runner = script("benchmark-alternating-windows")
        source = json.loads(Path(__file__).with_name("release-windows.json").read_bytes())
        runs = {r["profile"]: r for r in source["rounds"][0]}
        record = dict(source, format="veilguard.phase2.alternating-windows/1", rounds=[])
        for index in range(8):
            schedules, first, setup = runner.layout(index)
            block = []
            for schedule in schedules:
                windows, counters = [], {}
                for p in ("router", "retained"):
                    r = runs[p + "_a"]
                    counters[p] = {k: r[k] for k in ("success_events", "upstream_requests", "downstream_requests",
                                   "upstream_connections", "downstream_connections", "workers_total_us",
                                   "workers_runqueue_us", "worker_timeslices")}
                    counters[p]["full_handshakes"] = 1040
                for pos, p in enumerate(runner.order(schedule, first)):
                    added = (1 if schedule == "alternating" else 3) + (first == "retained")
                    windows.append(dict(profile=p, requests=256, p95_ms=10 + (added if p == "retained" else 0),
                                        start_offset_ns=pos * 10**9, end_offset_ns=(pos + 1) * 10**9))
                block.append(dict(schedule=schedule, first=first, setup_first=setup, windows=windows, counters=counters))
            record["rounds"].append(block)
        result = report.summarize(record)
        a, g = (result["by_schedule"][s] for s in ("alternating", "grouped"))
        self.assertEqual((a["median_midpoint_separation_s"], g["median_midpoint_separation_s"]), (1, 4))
        self.assertEqual(a["within_target_by_window"], [8] * 4)
        self.assertEqual(a["matched_retained_first_minus_router_first_ms"], 1)
        self.assertEqual(result["median_round_alternating_minus_grouped_ms"], -2)
        pair = record["rounds"][0][0]
        for obj, key, wrong in ((pair["windows"][1], "start_offset_ns", 1),
                                (pair["windows"][1], "profile", "retained"),
                                (pair["counters"]["router"], "full_handshakes", 1039),
                                (pair, "setup_first", "retained")):
            old = obj[key]
            obj[key] = wrong
            with self.subTest(field=key), self.assertRaises(ValueError):
                report.summarize(record)
            obj[key] = old

    def test_plain_router_control_keeps_signed_order_and_strict_thresholds(self):
        runner = script("benchmark-alternating-windows")
        source = json.loads(Path(__file__).with_name("alternating-windows.json").read_bytes())
        templates = source["rounds"][0][0]["counters"]
        record = dict(source, format="veilguard.phase2.alternating-router-control/1", rounds=[])
        for index in range(8):
            starts, lead, setup = runner.layout(index)
            block = []
            for name in starts:
                control = name == "grouped"
                profiles = runner.ROUTERS if control else runner.PROFILES
                first = profiles[runner.PROFILES.index(lead)]
                counters = {p: templates["retained" if p == "retained" else "router"] for p in profiles}
                windows = []
                for pos, p in enumerate(runner.order("alternating", first, profiles)):
                    delta = (-3, -2, 2, 3)[pos // 2] if control else 5
                    windows.append(dict(profile=p, requests=256, p95_ms=10 + (delta if p == profiles[1] else 0),
                                        start_offset_ns=pos * 100, end_offset_ns=(pos + 1) * 100))
                block.append(dict(comparison="routers" if control else "enforcing", schedule="alternating", first=first,
                                  setup_first=profiles[runner.PROFILES.index(setup)], counters=counters, windows=windows))
            record["rounds"].append(block)
        result = report.summarize(record)
        baseline = result["by_comparison"]["routers"]
        self.assertEqual((baseline["median_signed_ms"], baseline["median_absolute_ms"]), (0, 2.5))
        self.assertEqual((baseline["above_plus_2"], baseline["below_minus_2"]), (8, 8))
        self.assertEqual(result["median_round_enforcing_minus_control_ms"], 5)
        self.assertEqual(result["rounds_enforcing_above_control"], 8)
        pair = record["rounds"][0][0]
        for obj, key, wrong in ((pair, "setup_first", "router_b"), (pair, "schedule", "grouped"),
                                (pair["counters"]["router_b"], "success_events", {"request": 1040, "response": 1040})):
            original = obj[key]
            obj[key] = wrong
            with self.subTest(field=key), self.assertRaises(ValueError):
                report.summarize(record)
            obj[key] = original

    def test_alternating_dispatch_compares_workers_and_checks_callback_evidence(self):
        record = json.loads(Path(__file__).with_name("alternating-router-control.json").read_bytes())
        probe = json.loads(Path(__file__).with_name("dispatch.json").read_bytes())
        record.update(format="veilguard.phase2.alternating-dispatch/1",
                      probe_sha256={k: probe["wasm_sha256"][k] for k in ("dispatch", "counted")},
                      diagnostic_callback_counts=probe["diagnostic_callback_counts"])
        cpu = {"router": 300_000, "dispatch": 289_600, "retained": 497_600}
        latency = {"router": 10, "dispatch": 12, "retained": 16}
        for block in record["rounds"]:
            for pair in block:
                if pair["comparison"] == "routers":
                    pair["comparison"] = "callbacks"
                    names = {"router_a": "router", "router_b": "dispatch"}
                else:
                    pair["comparison"] = "enforcement"
                    names = {"router": "dispatch", "retained": "retained"}
                pair["first"] = names[pair["first"]]
                pair["setup_first"] = names[pair["setup_first"]]
                pair["counters"] = {names[p]: dict(c, workers_total_us=cpu[names[p]])
                                    for p, c in pair["counters"].items()}
                pair["counters"]["dispatch"]["ready"] = {"front": 2, "back": 2}
                for w in pair["windows"]:
                    w["profile"] = names[w["profile"]]
                    w["p95_ms"] = latency[w["profile"]]

        result = report.summarize(record)["by_comparison"]
        for name, delta, above, ms, us, higher in (("callbacks", 2, 0, -10.4, -10, 0),
                                                   ("enforcement", 4, 32, 208, 200, 8)):
            row = result[name]
            self.assertEqual((row["median_round_p95_delta_ms"], row["above_plus_2"]), (delta, above))
            self.assertEqual((row["median_paired_worker_cpu_ms"], row["median_worker_cpu_us_per_exchange"],
                              row["rounds_higher_worker_cpu"]), (ms, us, higher))

        dispatch = record["rounds"][0][0]["counters"]["dispatch"]
        for obj, key, wrong in ((dispatch, "ready", {"front": 1}),
                                (dispatch["ready"], "back", 0),
                                (record["diagnostic_callback_counts"], "front_request_end", 271),
                                (record["probe_sha256"], "counted", record["probe_sha256"]["dispatch"])):
            original = obj[key]
            obj[key] = wrong
            with self.subTest(field=key), self.assertRaises(ValueError):
                report.summarize(record)
            obj[key] = original

    def test_fixed_evaluation_clock_pairs_and_mode_order(self):
        runner = script("benchmark-fixed-evaluation")
        row = b"wasm log guest: vg_eval fixed request 1 800 1 710 0"
        kept = b"wasm log guest: {}"
        samples, ordinary = runner.parse(row + b"\n" + kept, "fixed")
        self.assertEqual(samples, {"request": [(800, 710)], "response": []})
        self.assertEqual(ordinary, kept)
        for invalid in (row.replace(b"fixed", b"full"), row[:-1] + b"1", row + b" extra", row.replace(b"1 800", b"2 800")):
            with self.assertRaises(ValueError):
                runner.parse(invalid, "fixed")
        self.assertEqual(runner.durations(list(range(-136, 136))), {"median": -0.5, "p95": 121})
        record = dict(format="veilguard.phase2.fixed-evaluation/1", warmup_per_proxy=16, timed_per_proxy=256,
                      handshake_mode="full", input_bytes=8192, rounds=[])
        for i in range(8):
            block = []
            for mode in (("fixed", "full") if i % 2 else ("full", "fixed")):
                elapsed = 130 if mode == "full" else 60
                timing = dict(samples=272, above_clock=272 if mode == "full" else 0,
                              clock_ns=dict(median=70, p95=80), operation_ns=dict(median=elapsed, p95=elapsed+10),
                              corrected_ns=dict(median=elapsed-70, p95=elapsed-60))
                block.append(dict(mode=mode, timings=dict.fromkeys(runner.DIRECTIONS, timing),
                                  handshakes=dict(warmup_full=16, timed_full=256, warmup_resumed=0, timed_resumed=0),
                                  success_events=dict.fromkeys(runner.DIRECTIONS, 272), fixture_verified_requests=272))
            record["rounds"].append(block)
        result = report.summarize(record)["response"]
        self.assertEqual(result["median_full_minus_fixed_ns"], 70)
        self.assertEqual(result["p95_higher_full_rounds"], 8)
        self.assertEqual(result["fixed"]["corrected_ns"]["median"], -10)
        record["rounds"][0].reverse()
        with self.assertRaises(ValueError):
            report.summarize(record)
        record["rounds"][0].reverse()
        record["rounds"][0][0]["timings"]["request"]["samples"] -= 1
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_evaluator_boundaries_keep_only_new_callbacks(self):
        runner = script("benchmark-fixed-evaluation")

        def logs(costs):
            lines = []
            for cost in costs:
                for side in runner.DIRECTIONS:
                    prefix = b"wasm log guest: "
                    lines.append(prefix + f"vg_eval full {side} 1 10 1 {cost} 0".encode())
                    lines.append(prefix + runner.wire.event_bytes(runner.wire.expected_event(side, "fields_removed")))
            return b"\n".join(lines)

        lab = SimpleNamespace(proxy_names={1: "proxy"})
        read = runner.batch_reader()
        with patch.object(runner.subprocess, "run") as docker:
            docker.return_value = SimpleNamespace(stdout=logs([100, 100]), stderr=b"")
            read(lab, 1, "full", 2)
            docker.return_value.stdout = logs([100, 100, 7, 9])
            batch = read(lab, 1, "full", 2)
            self.assertEqual(batch["success_events"], {"request": 4, "response": 4})
            self.assertEqual(batch["timings"]["response"]["corrected_ns"]["median"], -2)
            docker.return_value.stdout = logs([98, 102, 7, 9, 6, 8])
            with self.assertRaisesRegex(ValueError, "prefix"):
                read(lab, 1, "full", 2)

    def test_warmed_evaluator_crosses_orders_and_excludes_warmup(self):
        runner = script("benchmark-fixed-evaluation")
        source = json.loads(Path(__file__).with_name("alternating-fixed-body.json").read_bytes())
        counters = next(p["counters"] for p in source["rounds"][0] if p["comparison"] == "evaluation")
        modes = ("full", "fixed")

        def timings(count, value):
            interval = {"median": value, "p95": value + 1}
            obs = dict(samples=count, above_clock=count, clock_ns=dict(median=0, p95=1),
                       operation_ns=interval, corrected_ns=interval)
            return dict.fromkeys(runner.DIRECTIONS, obs)

        record = dict(source, format="veilguard.phase2.warmed-evaluation/1", rounds=[])
        for i in range(8):
            setup, first = runner.warmed_order(i)
            delta = -1 + 4 * (setup == "full") + 8 * (first == "fixed")
            windows = []
            for pos, mode in enumerate(runner.windows.order("alternating", first, modes)):
                windows.append(dict(profile=mode, requests=256, p95_ms=1, start_offset_ns=pos*10, end_offset_ns=pos*10+8,
                                    timings=timings(256, 20 + (delta if mode == "full" else 0))))
            record["rounds"].append(dict(schedule="alternating", setup_first=setup, first=first, counters=counters,
                                         warmup_timings={p: timings(16, 99999) for p in modes}, windows=windows))
        result = report.summarize(record)["request"]["median"]
        self.assertEqual((result["median_round_delta_ns"], result["higher_windows"], result["higher_rounds"]), (5, 24, 6))
        self.assertEqual(result["first"], {"full": 1, "fixed": 9})
        self.assertEqual(result["setup_first"], {"full": 7, "fixed": 3})
        self.assertEqual(result["fixed_ns"], 20)
        pair = record["rounds"][0]
        for obj, key, wrong in ((pair, "setup_first", "fixed"), (pair["windows"][1], "profile", pair["first"]),
                                (pair["warmup_timings"]["full"]["request"], "samples", 256)):
            original = obj[key]
            obj[key] = wrong
            with self.subTest(field=key), self.assertRaises(ValueError):
                report.summarize(record)
            obj[key] = original

    def test_client_switch_uses_signed_p95_gaps_and_inclusive_target(self):
        runner = script("benchmark-alternating-windows")
        source = json.loads(Path(__file__).with_name("alternating-windows.json").read_bytes())
        counters = source["rounds"][0][0]["counters"]
        record = dict(source, format="veilguard.phase2.switch-leader-client/1", rounds=[])
        # These within-round differences have median +1, even though subtracting
        # the two leader groups' overall medians gives a different answer.
        for i, effect in enumerate((1, 1, 1, -1, -1, 1, 1, 1)):
            setup, first = runner.warmed_order(i, runner.PROFILES)
            windows = []
            seq = runner.order("switch-leader", first)
            for pos, mode in enumerate(seq):
                lead = seq[2 * (pos // 2)]
                gap = i + (effect if lead == "router" else 0)
                windows.append(dict(profile=mode, requests=256, p95_ms=10 + (gap if mode == "retained" else 0),
                                    start_offset_ns=pos*10, end_offset_ns=pos*10+8))
            record["rounds"].append(dict(schedule="switch-leader", setup_first=setup, first=first,
                                         counters=counters, windows=windows))
        result = report.summarize(record)
        self.assertEqual(result["median_leader_contrast_ms"], 1)
        self.assertEqual(result["positive_contrast_rounds"], 6)
        self.assertEqual(result["median_added_ms_by_pair_leader"], {"router": 3, "retained": 3.5})
        self.assertEqual(result["within_target_by_pair_leader"], {"router": 6, "retained": 6})
        self.assertEqual(sum(result["within_target_by_position"]), 12)
        pair = record["rounds"][0]
        for obj, key, wrong in ((pair, "schedule", "alternating"), (pair, "setup_first", "retained"),
                                (pair["windows"][2], "profile", "router"),
                                (counters["router"], "success_events", {"request": 1040, "response": 1040})):
            original = obj[key]
            obj[key] = wrong
            with self.subTest(field=key), self.assertRaises(ValueError):
                report.summarize(record)
            obj[key] = original

    def test_switching_identical_routers_preserves_sign_and_absolute_spread(self):
        runner = script("benchmark-alternating-windows")
        source = json.loads(Path(__file__).with_name("switch-leader-client.json").read_bytes())
        modes = runner.ROUTERS
        record = dict(source, format="veilguard.phase2.switch-leader-routers/1", rounds=[])
        for i, original in enumerate(source["rounds"]):
            setup, first = runner.warmed_order(i, modes)
            seq = runner.order("switch-leader", first, modes)
            seen = dict.fromkeys(modes, 0)
            windows = []
            for pos in range(0, len(seq), 2):
                lead = seq[pos]
                sign = (1 if lead == "router_a" else -1) * (1 if i < 4 else -1)
                gap = sign * (2, 6)[seen[lead]]
                seen[lead] += 1
                for j in (pos, pos+1):
                    mode = seq[j]
                    windows.append(dict(original["windows"][j], profile=mode, p95_ms=10 + (gap if mode == "router_b" else 0)))
            counters = {p: dict(original["counters"]["router"]) for p in modes}
            record["rounds"].append(dict(original, setup_first=setup, first=first, windows=windows, counters=counters))
        result = report.summarize(record)
        self.assertEqual(result["a_led_minus_b_led_ms_by_round"], [8]*4 + [-8]*4)
        self.assertEqual((result["median_leader_contrast_ms"], result["median_absolute_leader_contrast_ms"]), (0, 8))
        self.assertEqual((result["median_round_b_minus_a_ms"], result["median_absolute_window_gap_ms"]), (0, 4))
        self.assertEqual((result["above_plus_2"], result["below_minus_2"]), (8, 8))
        record["rounds"][0]["counters"]["router_b"]["success_events"] = {"request": 1040, "response": 1040}
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_matched_switch_subtracts_at_each_position_and_checks_pair_order(self):
        def read(name):
            return json.loads(Path(__file__).with_name(name).read_bytes())

        control = read("switch-leader-routers.json")
        enforcing = read("switch-leader-client.json")
        record = dict(enforcing, format="veilguard.phase2.switch-leader-matched/1", rounds=[])
        for i, (plain, filtered) in enumerate(zip(control["rounds"], enforcing["rounds"])):
            for pair, name, baseline in ((plain, "routers", "router_a"), (filtered, "enforcing", "router")):
                pair["comparison"] = name
                for pos in range(4):
                    left, right = pair["windows"][2*pos:2*pos+2]
                    gap = 10*pos
                    if name == "enforcing":
                        gap += (10, 0, 1, -1)[pos] + (4 if left["profile"] == baseline else -2)
                    for w in (left, right):
                        w["p95_ms"] = 20 + (gap if w["profile"] != baseline else 0)
            record["rounds"].append([filtered, plain] if i % 2 else [plain, filtered])

        report_data = report.summarize(record)
        self.assertEqual(report_data["median_matched_gap_ms"], 2.75)
        self.assertEqual(report_data["median_matched_order_contrast_ms"], 6)
        self.assertEqual(report_data["positive_matched_order_rounds"], 8)
        self.assertEqual(report_data["by_pair"]["routers"]["median_order_contrast_ms"], 0)
        record["rounds"][0].reverse()
        with self.assertRaises(ValueError):
            report.summarize(record)
        record["rounds"][0].reverse()
        plain = record["rounds"][0][0]
        plain["setup_first"] = "router_b"
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_window_scheduler_matches_signed_positions_and_checks_observer_evidence(self):
        record = json.loads(Path(__file__).with_name("switch-leader-matched.json").read_bytes())
        record["format"] = "veilguard.phase2.matched-window-scheduler/1"
        for block in record["rounds"]:
            for pair in block:
                for i, w in enumerate(pair["windows"]):
                    pos, lane = i // 2, w["profile"]
                    # The plain B and retained lanes share large decreasing differences.
                    drift = 5 * (3 - pos) if lane in ("retained", "router_b") else 0
                    signal = pos if lane == "retained" else 0
                    w.update(start_offset_ns=i*100+10, end_offset_ns=i*100+70, p95_ms=10+drift+signal)
                    w["scheduler"] = dict(start_offset_ns=i*100, end_offset_ns=i*100+80,
                                          workers_runqueue_us=20+drift+signal, workers_total_us=10+drift,
                                          worker_timeslices=10, nr_periods=5, nr_throttled=1,
                                          throttled_usec=20+drift-signal)
        scheduler = report.summarize(record)["scheduler"]
        metrics = scheduler["metrics"]
        self.assertEqual(metrics["workers_runqueue_us"]["ordering"], {"same": 48, "opposite": 0, "tied": 0})
        self.assertEqual(metrics["throttled_usec"]["ordering"]["opposite"], 48)
        self.assertEqual(metrics["workers_total_us"]["ordering"]["tied"], 48)
        self.assertEqual(metrics["workers_runqueue_us"]["median_matched_us"], 1.5)
        pair = record["rounds"][0][0]
        sample = pair["windows"][0]["scheduler"]
        for field, invalid in (("workers_runqueue_us", -1), ("start_offset_ns", 11), ("end_offset_ns", 101),
                               ("nr_throttled", 6), ("workers_total_us", 10**12)):
            with self.subTest(field=field), patch.dict(sample, {field: invalid}), self.assertRaises(ValueError):
                report.summarize(record)

    def test_leader_switch_matches_before_comparing_and_checks_sequence(self):
        runner = script("benchmark-fixed-evaluation")
        record = json.loads(Path(__file__).with_name("warmed-evaluation.json").read_bytes())
        record["format"] = "veilguard.phase2.switch-leader-evaluation/1"
        effects = (6, 6, 6, -6, -6, 6, 6, 6)
        for i, pair in enumerate(record["rounds"]):
            first = pair["first"]
            other = "fixed" if first == "full" else "full"
            leaders = (first, other, other, first)
            expected = tuple(mode for lead in leaders for mode in (lead, "full" if lead == "fixed" else "fixed"))
            self.assertEqual(runner.windows.order("switch-leader", first, ("full", "fixed")), expected)
            pair["schedule"] = "switch-leader"
            for pos, (w, mode) in enumerate(zip(pair["windows"], expected)):
                w["profile"] = mode
                # Linear position drift cancels for the two outer and two inner pairs.
                gap = 20 * i + pos // 2 + (effects[i] if leaders[pos // 2] == "fixed" else 0)
                for side in w["timings"].values():
                    value = 100 + (gap if mode == "full" else 0)
                    side["corrected_ns"] = dict(median=value, p95=value+10)
        result = report.summarize(record)["request"]["median"]["within_pair"]
        self.assertEqual(result["fixed_lead_minus_full_lead_ns_by_round"], list(effects))
        self.assertEqual((result["positive_rounds"], result["tied_rounds"], result["median_contrast_ns"]), (6, 0, 6))
        levels = result["gap_ns_by_pair_leader"]
        self.assertNotEqual(levels["fixed"] - levels["full"], result["median_contrast_ns"])
        row = record["rounds"][0]
        row["windows"][2]["profile"], row["windows"][3]["profile"] = row["windows"][3]["profile"], row["windows"][2]["profile"]
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_alternating_fixed_body_scores_full_minus_fixed_and_duplicate_spread(self):
        runner = script("benchmark-alternating-fixed-body")
        source = json.loads(Path(__file__).with_name("alternating-dispatch.json").read_bytes())
        baseline = next(p for p in source["rounds"][0] if p["comparison"] == "enforcement")["counters"]["retained"]
        record = dict(runner.windows.window_settings(source), format="veilguard.phase2.alternating-fixed-body/1",
                      rounds=[], wasm_sha256={"control": "1" * 64, "fault": "2" * 64, "retained": "3" * 64})
        for i in range(8):
            # Keep the direction of subtraction constant when the leading proxy changes.
            cpu = dict(fixed=200000, full=200000 + (10400 if i < 6 else -5200),
                       full_a=200000, full_b=200000 + (5200 if i % 2 else -5200))
            p95 = dict(fixed=10, full=13, full_a=12, full_b=10)
            block = []
            for name in (("evaluation", "duplicate") if i % 2 else ("duplicate", "evaluation")):
                lanes = runner.PAIRS[name]
                first, setup = lanes[(i >> 1) & 1], lanes[(i >> 2) & 1]
                windows = [dict(profile=p, requests=256, p95_ms=p95[p], start_offset_ns=pos*10, end_offset_ns=pos*10+8)
                           for pos, p in enumerate(runner.windows.order("alternating", first, lanes))]
                counters = {p: dict(baseline, workers_total_us=cpu[p]) for p in lanes}
                block.append(dict(comparison=name, schedule="alternating", first=first, setup_first=setup,
                                  counters=counters, windows=windows))
            record["rounds"].append(block)
        result = report.summarize(record)
        evaluation, duplicate = (result["by_comparison"][k] for k in ("evaluation", "duplicate"))
        self.assertEqual((duplicate["median_signed_ms"], duplicate["below_minus_2"]), (-2, 0))
        self.assertEqual((duplicate["median_paired_worker_cpu_ms"], duplicate["median_absolute_worker_cpu_ms"]), (0, 5.2))
        self.assertEqual((evaluation["median_signed_ms"], evaluation["above_plus_2"]), (3, 32))
        self.assertEqual(evaluation["median_worker_cpu_us_per_exchange"], 10)
        self.assertEqual(result["rounds_full_cpu_increase_above_duplicate_spread"], 6)
        pair = record["rounds"][0][1]
        for obj, key, wrong in ((pair["counters"]["fixed"], "success_events", {"request": 1040, "response": 0}),
                                (pair, "setup_first", "full"), (record["wasm_sha256"], "control", "2" * 64)):
            original = obj[key]
            obj[key] = wrong
            with self.subTest(field=key), self.assertRaises(ValueError):
                report.summarize(record)
            obj[key] = original

    def test_successive_windows_warm_once_and_compute_each_percentile(self):
        runner = script("benchmark-host")
        clients = [{"warmup": 0, "window": 0} for _ in range(4)]

        def warm(port, client, path, body, expected, count):
            self.assertEqual(count, 4)
            client["warmup"] += 1
            return [1000] * count

        def timed(port, client, path, body, expected, count):
            self.assertEqual((count, client["warmup"]), (64, 1))
            client["window"] += 1
            return [100 * client["window"] + i for i in range(1, count + 1)]

        samples = runner.measure_windows(1, clients, "/", b"", b"", windows=4, batch_fn=warm, timed_batch_fn=timed)
        self.assertEqual([r["successful_requests"] for r in samples], [256] * 4)
        self.assertEqual([r["latency_ms"]["p95"] for r in samples], [161, 261, 361, 461])
        self.assertTrue(all(c == {"warmup": 1, "window": 4} for c in clients))

    def test_release_windows_reserve_first_verdict_and_check_contiguous_counts(self):
        record = json.loads(Path(__file__).with_name("release-controls.json").read_bytes())
        record.update(format="veilguard.phase2.release-windows/1", timed_per_proxy=1024, timed_per_window=256,
                      window_count=4)
        for block in record["rounds"]:
            for run in block:
                retained = run["profile"].startswith("retained")
                times = [12, 14, 11, 12] if retained else [10] * 4
                run.update(p95_ms=times[0], windows=[dict(index=i, requests=256, p95_ms=t)
                                                     for i, t in enumerate(times, 1)])
                for count in ("upstream_connections", "upstream_requests", "downstream_connections", "downstream_requests"):
                    run[count] = 1040
                run["handshakes"]["timed_full"] = 1024
                run["success_events"] = dict.fromkeys(("request", "response"), 1040 if retained else 0)
        result = report.summarize(record)
        self.assertEqual(result["matched"]["retained_a"]["within_target"], 8)
        comparison = result["window_comparison"]
        self.assertEqual(comparison["by_family"]["retained"]["median_adjacent_gap_ms"], 2)
        self.assertEqual(comparison["by_family"]["retained"]["lower_in_last_window"], 0)
        self.assertEqual(comparison["matched"]["a"]["passes_by_window"], [8, 0, 8, 8])
        self.assertEqual(comparison["matched"]["b"]["pairs_changing_verdict"], 8)
        run = record["rounds"][0][0]
        for field, value in (("index", 2), ("requests", 255), ("p95_ms", 99), ("p95_ms", float("nan"))):
            original = run["windows"][0][field]
            run["windows"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                report.summarize(record)
            run["windows"][0][field] = original

    def test_linux_control_idle_and_duplicate_gap_use_all_rounds(self):
        record = json.loads(Path(__file__).with_name("release-controls.json").read_bytes())
        idle = [91, 95, 96, 97, 98, 99, 99, 100]
        record["runner"] = dict(os="linux", arch="arm64", kind="vm", logical_cpus=4, pre_round_idle_percent=idle)
        offsets = [0, 1, 1.999, 2, 2.001, 3, 4, 5]
        for offset, block in zip(offsets, record["rounds"]):
            routers = {r["profile"]: r for r in block}
            routers["router_b"]["p95_ms"] = routers["router_a"]["p95_ms"] + offset
        result = report.summarize(record)
        self.assertEqual(result["runner_idle_percent"], dict(minimum=91, median=97.5, maximum=100))
        self.assertEqual(result["duplicate_spread"]["router"]["p95"]["within_gate_margin"], 4)
        self.assertEqual(result["duplicate_spread"]["router"]["p95"]["per_round_ms"], offsets)
        for invalid in (idle[:-1], [float("nan")] * 8, [-1] * 8):
            record["runner"]["pre_round_idle_percent"] = invalid
            with self.assertRaises(ValueError):
                report.summarize(record)

    def test_double_controls_isolate_router_swaps_and_include_exact_gate(self):
        runner = script("benchmark-sustained-release")
        record = json.loads(Path(__file__).with_name("repeatability.json").read_bytes())
        sources = {r["profile"]: r for r in record["rounds"][0]}
        record.update(format="veilguard.phase2.release-controls/1", rounds=[])
        p95 = {"router_a": 10, "router_b": 9.999, "retained_a": 12, "retained_b": 12.001}
        for index in range(8):
            block = []
            for lane in runner.double_control_order(index):
                src = sources["router" if lane.startswith("router") else lane]
                block.append(dict(src, profile=lane, p95_ms=p95[lane], worker_timeslices=2,
                                  workers_runqueue_us=1000 if lane.endswith("_a") else 1400))
            record["rounds"].append(block)
        result = report.summarize(record)
        self.assertEqual(result["matched"]["retained_a"]["within_target"], 8)
        self.assertEqual(result["matched"]["retained_b"]["within_target"], 0)
        self.assertEqual(result["filter_verdict_flips_on_router_swap"], 8)
        self.assertEqual(result["mixed_pairings_rounds"], 8)
        self.assertEqual(result["duplicate_spread"]["router"]["p95"]["median_ms"], 0.001)
        self.assertEqual(result["duplicate_spread"]["retained"]["runqueue_wait"]["median_ms"], 0.4)
        row = record["rounds"][0][0]
        for field, invalid in (("workers_runqueue_us", -1), ("worker_timeslices", 0), ("p95_ms", float("nan")),
                               ("upstream_connections", 271), ("success_events", {"request": 1, "response": 1})):
            original = row[field]
            row[field] = invalid
            with self.subTest(field=field), self.assertRaises(ValueError):
                report.summarize(record)
            row[field] = original
        record["rounds"][1] = record["rounds"][0]
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_repeatability_checks_identical_modules_and_scores_the_shared_router(self):
        runner = script("benchmark-sustained-release")
        a, b = "retained_a", "retained_b"
        orders = [runner.repeat_order(i) for i in range(12)]
        self.assertCountEqual(orders, list(permutations(("router", a, b))) * 2)
        record = {"format": "veilguard.phase2.repeatability/1", "rounds": [],
                  "wasm_sha256": {a: "a" * 64, b: "a" * 64},
                  "warmup_per_proxy": 16, "timed_per_proxy": 256, "target_added_p95_ms": 2}
        for index, order in enumerate(orders):
            group = []
            for lane in order:
                n = 0 if lane == "router" else 272
                delta = {"router": 0, a: 2, b: (2.001, 1.999)[index % 2]}[lane]
                group.append(dict(profile=lane, p95_ms=10 + index + delta,
                                  workers_total_us=300000 + (500 if lane == b else 0),
                                  success_events={"request": n, "response": n},
                                  handshakes=dict(warmup_full=16, timed_full=256, warmup_resumed=0, timed_resumed=0),
                                  upstream_connections=272, upstream_requests=272,
                                  downstream_connections=272, downstream_requests=272))
            record["rounds"].append(group)
        result = report.summarize(record)
        self.assertEqual(result["verdicts"], {"both_pass": 6, "split": 6, "both_miss": 0})
        self.assertEqual(result["client_p95"]["median_signed_ms"], 0)
        self.assertEqual(result["client_p95"]["median_absolute_ms"], 0.001)
        self.assertEqual(result["worker_cpu"]["median_absolute_ms"], 0.5)
        record["wasm_sha256"][b] = "b" * 64
        with self.assertRaises(ValueError):
            report.summarize(record)
        record["wasm_sha256"][b] = record["wasm_sha256"][a]
        record["rounds"][0][0]["handshakes"]["timed_resumed"] = 1
        with self.assertRaises(ValueError):
            report.summarize(record)

    def test_lto_trial_uses_both_thin_controls_and_one_router_per_round(self):
        runner = script("benchmark-sustained-release")
        modes = {"retained": "thin", "source_control": "thin", "trial": "fat"}
        thin, fat = "a" * 64, "b" * 64
        record = {"format": "veilguard.phase2.lto/1", "rounds": [], "lto": modes,
                  "wasm_sha256": {"retained": thin, "source_control": thin, "trial": fat},
                  "warmup_per_proxy": 16, "timed_per_proxy": 256, "target_added_p95_ms": 2}
        for index in range(8):
            group = []
            for lane in runner.trial_order(index):
                count = 0 if lane == "router" else 272
                delta = {"router": 0, "retained": 1, "source_control": 3, "trial": (0, 3)[index % 2]}[lane]
                group.append(dict(profile=lane, p95_ms=10 + index + delta, workers_total_us=300000 + 2000 * delta,
                                  requests_per_second=600, cpu_throttling={"nr_throttled": 1, "nr_periods": 5},
                                  success_events={"request": count, "response": count},
                                  handshakes=dict(warmup_full=16, timed_full=256, warmup_resumed=0, timed_resumed=0),
                                  upstream_connections=272, upstream_requests=272,
                                  downstream_connections=272, downstream_requests=272))
            record["rounds"].append(group)
        result = report.summarize(record)
        self.assertEqual(result["profiles"]["trial"]["within_target"], 4)
        latency = result["paired_controls"]["p95_ms"]
        self.assertEqual(latency["fat_minus_thin_mean_ms"], [-2, 1] * 4)
        self.assertEqual(latency["median_absolute_thin_gap_ms"], 2)
        self.assertEqual((latency["below_both"], latency["within_thin_range"], latency["above_both"]), (4, 4, 0))
        self.assertEqual(result["paired_controls"]["workers_total_us"]["median_fat_minus_thin_mean_ms"], -1)
        single = dict(record, format="veilguard.phase2.single-pass/1")
        comparison = report.summarize(single)["paired_controls"]["workers_total_us"]
        self.assertEqual(comparison["median_single_pass_minus_two_pass_mean_ms"], -1)
        self.assertEqual(comparison["median_absolute_two_pass_gap_ms"], 4)
        snapshot = dict(record, format="veilguard.phase2.scope-snapshot/1",
                        diagnostic_reads={"control": {"header_identity_reads": 3264, "exchanges": 272},
                                          "trial": {"header_identity_reads": 2176, "exchanges": 272}})
        stats = report.summarize(snapshot)
        self.assertEqual(stats["reads_per_exchange"], {"control": 12, "trial": 8})
        self.assertEqual(stats["paired_controls"]["p95_ms"]["snapshot_minus_control_mean_ms"], [-2, 1] * 4)
        snapshot["diagnostic_reads"]["control"]["exchanges"] -= 1
        with self.assertRaises(ValueError):
            report.summarize(snapshot)
        for lane, invalid in (("source_control", fat), ("trial", thin)):
            original = record["wasm_sha256"][lane]
            record["wasm_sha256"][lane] = invalid
            with self.assertRaises(ValueError):
                report.summarize(record)
            record["wasm_sha256"][lane] = original
        record["rounds"][0] = record["rounds"][1]
        with self.assertRaises(ValueError):
            report.summarize(record)
