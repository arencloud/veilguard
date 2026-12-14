"""Tail phases must describe the same scored exchanges as the ordinary p95."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import Mock, patch

from client_phase_timing import slowest_phases, timed_phase_batch


class ClientPhaseTiming(unittest.TestCase):
    def test_times_the_verified_handshake_on_the_ordinary_batch(self):
        client = Mock()
        observations = {client: []}

        def ordinary_batch(port, context, path, payload, expected, count, *, intervals, verify_handshake):
            self.assertTrue(verify_handshake)
            sock = context.wrap_socket("raw", server_hostname="localhost")
            self.assertIs(sock, client.wrap_socket.return_value)
            context.finish()
            intervals.append((10, 70))
            return [0.00006]

        with patch("client_phase_timing.perf_counter_ns", side_effect=[20, 45]):
            result = timed_phase_batch(0, client, "/", b"", b"", 1, batch=ordinary_batch, observations=observations)
        self.assertEqual(result, [0.00006])
        self.assertEqual(observations[client], [(10, 25, 25)])
        client.wrap_socket.assert_called_once_with("raw", server_hostname="localhost")
        client.finish.assert_called_once_with()

    def test_rank_by_total_across_all_clients_before_summing_phases(self):
        rows = {"first": [(100, 0, 0)] * 128, "second": [(1, 0, 0)] * 115 + [(0, 50, 100)] * 13}
        self.assertEqual(slowest_phases(rows, 256, 0.0),
                         dict(exchanges=13, p95_ns=100, minimum_ns=150, tcp_ns=0, tls_ns=650,
                              http_ns=1300, total_ns=1950))
        with self.assertRaisesRegex(ValueError, "every timed exchange"):
            slowest_phases(rows, 255, 0.0)
        with self.assertRaisesRegex(ValueError, "scored p95"):
            slowest_phases(rows, 256, 1.0)

    def test_http_boundaries_partition_only_the_post_handshake_interval(self):
        client = Mock()
        observations = {client: []}

        def ordinary_batch(port, context, path, payload, expected, count, *, http_boundaries, verify_handshake):
            self.assertTrue(verify_handshake)
            context.wrap_socket("raw", server_hostname="localhost")
            context.finish()
            http_boundaries.append((10, 48, 65, 70))
            return [0.00006]

        with patch("client_phase_timing.perf_counter_ns", side_effect=[20, 45]):
            values = timed_phase_batch(0, client, "/", b"", b"", 1, batch=ordinary_batch,
                                       observations=observations, split_http=True)
        self.assertEqual(values, [0.00006])
        self.assertEqual(observations[client], [(10, 25, 3, 17, 5)])
        with patch("client_phase_timing.perf_counter_ns", side_effect=[20, 55]), self.assertRaisesRegex(ValueError, "order"):
            timed_phase_batch(0, client, "/", b"", b"", 1, batch=ordinary_batch, observations=observations, split_http=True)

    def test_http_parts_use_the_end_to_end_tail_across_clients(self):
        rows = {"first": [(1, 0, 0, 80, 19)] * 243, "second": [(90, 40, 10, 5, 5)] * 13}
        self.assertEqual(slowest_phases(rows, 256, 0.0, split_http=True),
                         dict(exchanges=13, p95_ns=100, minimum_ns=150, tcp_ns=1170, tls_ns=520,
                              request_write_ns=130, wait_for_headers_ns=65, read_and_close_ns=65,
                              http_ns=260, total_ns=1950))

    def test_join_tracks_transmitted_slots_across_clients_and_log_order(self):
        root = Path(__file__).resolve().parents[2]
        bench = runpy.run_path(str(root / "scripts/benchmark-host.py"))
        join = runpy.run_path(str(root / "scripts/benchmark-connection-reuse.py"))["join_client_spans"]
        clients = [Mock() for _ in range(4)]
        rows = {c: [] for c in clients}
        first_slots = {c: 64 * i for i, c in enumerate(clients)}
        seen = []

        def exchange(_port, _path, *, body, headers, tls_context, http_marks, after_response, **_):
            slot = int(headers["x-veilguard-lab-slot"])
            seen.append(slot)
            tls_context.wrap_socket("raw", server_hostname="localhost")
            http_marks.extend((40, 50))
            after_response()
            return 200, {}, body

        with patch.object(bench["host"], "request", side_effect=exchange):
            for client in reversed(clients):
                first = first_slots[client]
                # The longest exchanges use the lowest slots. TCP/TLS and header wait are tied.
                clock = [value for slot in range(first, first + 64) for value in (0, 1000 * (256 - slot))]
                with patch("client_phase_timing.perf_counter_ns", side_effect=[10, 20] * 64), \
                        patch("time.perf_counter_ns", side_effect=clock):
                    timed_phase_batch(0, client, "/", b"", b"", 64, batch=bench["request_batch"],
                                      observations=rows, first_slots=first_slots, split_http=True)
        self.assertEqual(seen, [slot for first in (192, 128, 64, 0) for slot in range(first, first + 64)])
        groups = {}
        tail = slowest_phases(rows, 256, .243, split_http=True, span_groups=groups)
        self.assertEqual(tail["wait_for_headers_ns"], 13 * 10)
        self.assertEqual(set(groups["slow_client"]), set(range(13)))
        lines = [b"- 5000 0 0 5000 0 5000"] * 16
        lines += [f"{i} {i} 0 0 {i} 0 {i}".encode() for i in reversed(range(256))]
        self.assertEqual(join(b"\n".join(lines), 272, groups)["slow_client"]["before_forward_us"], sum(range(13)))
        groups["other_clients"][0] = groups["slow_client"][0]
        with self.assertRaisesRegex(ValueError, "Incomplete client sample"):
            join(b"\n".join(lines), 272, groups)

    def test_span_summary_requires_both_reconciled_cohorts_and_ordinary_controls(self):
        root = Path(__file__).resolve().parents[2]
        summarize = runpy.run_path(str(root / "scripts/summarize-rate-sweep.py"))["summarize"]
        record = json.loads((root / "tests/host/vmware-http-tail-phases.json").read_bytes())
        baseline = summarize(record)
        record["format"] = "veilguard.phase2.client-header-spans/1"
        with self.assertRaisesRegex(ValueError, "Envoy span reporting"):
            summarize(record)
        for block in record["rounds"]:
            for run in block:
                if not run["profile"].endswith("_b"):
                    continue
                groups = run["completion"] = {}
                for group, n in (("slow_client", 13), ("other_clients", 243)):
                    before = n * (4 if run["profile"] == "retained_b" else 2)
                    groups[group] = dict(exchanges=n, before_forward_us=before, upstream_first_byte_us=8*n,
                                         response_forward_us=3*n, to_downstream_first_byte_us=before+11*n,
                                         upstream_receipt_us=n, to_last_upstream_us=before+9*n,
                                         forward_during_receipt_us=n, forward_after_receipt_us=2*n)
        summary = summarize(record)
        self.assertEqual(summary["matched"], baseline["matched"])
        self.assertEqual(summary["joined_envoy_ms"]["slow_client"]["before_forward"],
                         dict(router_mean_ms=.002, retained_mean_ms=.004, median_paired_mean_delta_ms=.002, higher_on_retained=8))
        with patch.dict(groups["other_clients"], exchanges=13), self.assertRaisesRegex(ValueError, "reconcile"):
            summarize(record)
        with patch.dict(groups["slow_client"], to_downstream_first_byte_us=0), self.assertRaisesRegex(ValueError, "reconcile"):
            summarize(record)
        with patch.dict(record, format="veilguard.phase2.client-http-tail-phases/1"), self.assertRaisesRegex(ValueError, "Envoy span reporting"):
            summarize(record)

    def test_summary_checks_the_cohort_and_scores_against_the_same_timing_mode(self):
        root = Path(__file__).resolve().parents[2]
        summarize = runpy.run_path(str(root / "scripts/summarize-rate-sweep.py"))["summarize"]
        record = json.loads((root / "tests/host/vmware-release-confirmation.json").read_bytes())
        record["format"] = "veilguard.phase2.client-tail-phases/1"
        for block in record["rounds"]:
            for run in block:
                observed = run["profile"].endswith("_b")
                filtered = run["profile"].startswith("retained")
                run["p95_ms"] = 10 + int(filtered) + int(observed) * (3 + 2 * int(filtered))
                if observed:
                    p95 = run["p95_ms"] * 1_000_000
                    run["slowest_phases"] = dict(exchanges=13, p95_ns=p95, minimum_ns=p95,
                                                 total_ns=13 * p95, tcp_ns=p95, tls_ns=5 * p95, http_ns=7 * p95)
        summary = summarize(record)
        self.assertEqual(summary["matched"]["ordinary"]["within_target"], 8)
        self.assertEqual(summary["matched"]["instrumented"]["within_target"], 0)
        self.assertEqual(summary["verdict_changes"], 8)
        self.assertEqual(summary["median_change_in_added_p95_ms"], 2)
        self.assertEqual(summary["timing_shift"]["retained"]["median_ms"], 5)
        with patch.dict(record, format="veilguard.phase2.release-controls/1"), self.assertRaisesRegex(ValueError, "reporting mode"):
            summarize(record)
        tail = next(run for run in record["rounds"][0] if "slowest_phases" in run)["slowest_phases"]
        for override in (dict(exchanges=14), dict(tcp_ns=-1), dict(p95_ns=1), dict(minimum_ns=0), dict(total_ns=42)):
            with self.subTest(override=override), patch.dict(tail, override), self.assertRaisesRegex(ValueError, "tail phase"):
                summarize(record)

    def test_summary_requires_all_three_http_parts_to_reconcile(self):
        root = Path(__file__).resolve().parents[2]
        summarize = runpy.run_path(str(root / "scripts/summarize-rate-sweep.py"))["summarize"]
        record = json.loads((root / "tests/host/vmware-client-tail-phases.json").read_bytes())
        old = summarize(record)
        record["format"] = "veilguard.phase2.client-http-tail-phases/1"
        with self.assertRaisesRegex(ValueError, "tail phase evidence"):
            summarize(record)
        for block in record["rounds"]:
            for run in block:
                if "slowest_phases" in run:
                    phases = run["slowest_phases"]
                    phases.update(request_write_ns=0, wait_for_headers_ns=phases["http_ns"], read_and_close_ns=0)
        new = summarize(record)
        self.assertEqual(new["matched"], old["matched"])
        for role in ("router", "retained"):
            self.assertEqual(new["pooled_tail_mean_ms"][role]["wait_for_headers"], old["pooled_tail_mean_ms"][role]["http"])
        with patch.dict(phases, http_ns=phases["http_ns"] + 1), self.assertRaisesRegex(ValueError, "post-handshake total"):
            summarize(record)
