"""Verify the opt-in timer preserves fixture responses and isolates successive batches."""
import http.client
import json
from threading import Thread
import unittest

from fixture import Server, TimedBenchmarkHandler, benchmark_messages


class FixtureHandling(unittest.TestCase):
    def test_only_tagged_benchmark_requests_supply_bounded_samples(self):
        with Server(("127.0.0.1", 0), TimedBenchmarkHandler) as server:
            server.handling_ns = [None] * 256
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
            thread.start()
            original, edited = benchmark_messages(8192)

            def post(path, body=b"", slot=None):
                connection = http.client.HTTPConnection(*server.server_address, timeout=2)
                try:
                    headers = {} if slot is None else {"x-veilguard-lab-slot": slot}
                    connection.request("POST", path, body=body, headers=headers)
                    response = connection.getresponse()
                    self.assertIsNone(response.getheader("x-veilguard-lab-slot"))
                    return response.status, response.read()
                finally:
                    connection.close()

            def drain():
                status, body = post("/bench-take-handling")
                self.assertEqual(status, 200)
                return json.loads(body)

            try:
                self.assertEqual(post("/bench-plain?8192", original), (200, original))
                self.assertEqual(drain(), [None] * 256)
                for slot in ("7", "255", "7"):
                    self.assertEqual(post("/bench-edited?8192", edited, slot), (200, original))
                samples = drain()
                self.assertEqual(len(samples), 256)
                self.assertEqual(samples.count(None), 254)
                self.assertEqual(samples[7], -1)
                self.assertGreaterEqual(samples[255], 0)
                for slot in ("01", "256", "-1"):
                    self.assertEqual(post("/bench-edited?8192", edited, slot)[0], 400)
                self.assertEqual(drain(), [None] * 256)
            finally:
                server.shutdown()
                thread.join()
