"""Verify the opt-in timer preserves fixture responses and isolates successive batches."""
import http.client
import json
from queue import Queue
import socket
from threading import Thread, current_thread, enumerate as active_threads
import unittest

from fixture import Handler, PrestartedServer, Server, TimedBenchmarkHandler, benchmark_messages


class FixtureHandling(unittest.TestCase):
    def test_pool_is_ready_and_reuses_all_four_workers_across_connections(self):
        arrivals = Queue()

        class RecordingServer(PrestartedServer):
            def process_request_thread(self, request, address):
                arrivals.put(current_thread())
                super().process_request_thread(request, address)

        before = set(active_threads())
        with RecordingServer(("127.0.0.1", 0), Handler) as server:
            workers = set(active_threads()) - before
            self.assertEqual(len(workers), 4)
            listener = Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
            listener.start()
            try:
                for _ in range(2):
                    sockets = []
                    try:
                        for _ in range(4):
                            sockets.append(socket.create_connection(server.server_address, timeout=2))
                        self.assertEqual({arrivals.get(timeout=2) for _ in sockets}, workers)
                    finally:
                        for connection in sockets:
                            connection.close()
            finally:
                server.shutdown()
                listener.join()
        self.assertTrue(all(not worker.is_alive() for worker in workers))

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
