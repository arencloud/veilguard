"""Negative control: reset must not erase protected HTTP/2 response evidence."""
import socket
import threading
import unittest
import importlib.util

if importlib.util.find_spec("h2") is not None:
    import h2_probe
    from h2.config import H2Configuration
    from h2.connection import H2Connection
    from h2.events import RequestReceived
else:
    h2_probe = None


@unittest.skipIf(h2_probe is None, "HTTP/2 dependencies are installed in the host-test job")
class ResponseResetEvidence(unittest.TestCase):
    def test_protected_header_and_partial_body_survive_reset(self):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        server.settimeout(4)
        finished = threading.Event()
        failures = []

        def serve():
            try:
                with server.accept()[0] as wire:
                    wire.settimeout(4)
                    connection = H2Connection(config=H2Configuration(client_side=False))
                    connection.initiate_connection()
                    wire.sendall(connection.data_to_send())
                    while True:
                        data = wire.recv(65536)
                        if not data:
                            raise AssertionError("Control client disconnected")
                        if any(isinstance(event, RequestReceived) for event in connection.receive_data(data)):
                            break
                    connection.send_headers(1, [(":status", "200"), ("x-lab-protected", "synthetic")])
                    connection.send_data(1, h2_probe.FIXTURE[:5])
                    connection.reset_stream(1, error_code=8)
                    wire.sendall(connection.data_to_send())
                    finished.wait(4)
            except Exception:
                failures.append(True)

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        client = h2_probe.Client("127.0.0.1", server.getsockname()[1])
        try:
            client.start(1)
            client.receive([1])
            self.assertFalse(client.denied(1))
            self.assertTrue(client.records[1]["protected"])
            self.assertEqual(len(client.records[1]["body"]), 5)
        finally:
            client.close()
            finished.set()
            worker.join(5)
            server.close()
        self.assertFalse(worker.is_alive() or failures)


if __name__ == "__main__":
    unittest.main()
