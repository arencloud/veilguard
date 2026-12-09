"""Both timing modes must use the ordinary HTTPS call sequence and include close."""

import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location("bench", Path(__file__).resolve().parents[2] / "scripts/benchmark-host.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


class HttpPhaseClient(unittest.TestCase):
    def test_only_the_two_internal_timestamps_differ(self):
        for timed in (False, True):
            with self.subTest(timed=timed):
                events = []
                clock_events = []

                def stamp():
                    clock_events.append(tuple(events))
                    return len(clock_events)

                response = Mock(status=200)
                response.getheaders.return_value = []
                response.read.side_effect = lambda: events.append("body") or b"edited"
                conn = Mock()
                conn.request.side_effect = lambda *a, **k: events.append("write")
                conn.getresponse.side_effect = lambda: events.append("headers") or response
                conn.close.side_effect = lambda: events.append("close")
                bounds = [] if timed else None
                intervals = []
                context = object()
                with patch.object(bench.host.http.client, "HTTPSConnection", return_value=conn) as make_conn, \
                     patch.object(bench.time, "perf_counter_ns", side_effect=stamp):
                    bench.request_batch(123, context, "/fixture", b"fixture", b"edited", 1,
                                        intervals=intervals, http_boundaries=bounds)
                make_conn.assert_called_once_with("127.0.0.1", 123, timeout=4, context=context)
                self.assertEqual(events, ["write", "headers", "body", "close"])
                expected = [(), ("write",), ("write", "headers"), tuple(events)] if timed else [(), tuple(events)]
                self.assertEqual(clock_events, expected)
                self.assertEqual(intervals, [(1, len(expected))])
                if timed:
                    self.assertEqual(bounds, [(1, 2, 3, 4)])
