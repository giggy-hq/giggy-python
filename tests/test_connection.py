import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from giggy import Giggy


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.drop_post = False
        self.close_health = False
        self.primary_health_missing = False
        self.split_audio = False
        self.send_tail = threading.Event()
        self.tail_written = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                owner.requests.append(("GET", self.path, self.client_address[1], dict(self.headers)))
                self.send_response(404 if owner.primary_health_missing and self.path == '/__ingress/health' else 200)
                self.send_header("Content-Length", "2")
                if owner.close_health:
                    self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(b"ok")

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                owner.requests.append(("POST", self.path, self.client_address[1], dict(self.headers)))
                if owner.drop_post:
                    self.close_connection = True
                    return
                self.send_response(200)
                self.send_header("Content-Length", "4")
                self.end_headers()
                if owner.split_audio:
                    self.wfile.write(b"pc")
                    self.wfile.flush()
                    owner.send_tail.wait(1)
                    owner.tail_written.set()
                    self.wfile.write(b"m!")
                else:
                    self.wfile.write(b"pcm!")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.client = Giggy(api_key="test-only-key", base_url=f"http://127.0.0.1:{self.server.server_port}/v1")

    def tearDown(self):
        if callable(getattr(self.client, "close", None)):
            self.client.close()
        self.server.shutdown()
        self.server.server_close()

    def test_connect_is_an_explicit_lifecycle(self):
        self.assertTrue(callable(getattr(self.client, "connect", None)), "SDK needs a preconnect lifecycle")
        self.assertEqual(self.requests, [], "construction must not start network work")
        self.assertIs(self.client.connect(), self.client)
        self.assertEqual(self.requests[0][:2], ("GET", "/__ingress/health"))
        self.assertNotIn("xi-api-key", {k.lower(): v for k, v in self.requests[0][3].items()})

    def test_idle_heartbeat_reuses_connection_and_stops(self):
        with patch("giggy._connection.HEARTBEAT_SECONDS", 0.04):
            self.client.connect()
            deadline = time.monotonic() + 2
            while self.client._connection.warm_checks < 3 and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertGreaterEqual(self.client._connection.warm_checks, 3)
            warm_ports = {r[2] for r in self.requests}
            self.assertEqual(len(warm_ports), 1)
            self.client.close()
            count = len(self.requests)
            time.sleep(.12)
            self.assertEqual(len(self.requests), count)
            self.client.close()
            with self.assertRaises(RuntimeError):
                self.client.speech.create(text="closed", voice_id="voice")

    def test_speech_reuses_the_preconnected_idle_pool(self):
        # Real default20s heartbeat leaves the socket idle for this POST;
        # compressed heartbeat tests must not assume concurrent HTTP/1.1 work
        # can share one socket while a response is still being delivered.
        self.client.connect()
        with self.client.speech.stream(text="hello", voice_id="voice") as body:
            self.assertEqual(body.read(), b"pcm!")
        self.assertEqual(len({r[2] for r in self.requests}), 1)

    def test_reconnects_closed_idle_socket_but_never_replays_paid_post(self):
        self.close_health = True
        self.client.connect()
        with self.client.speech.stream(text="hello", voice_id="voice") as body:
            self.assertEqual(body.read(), b"pcm!")
        self.assertEqual(len({r[2] for r in self.requests}), 2)
        self.drop_post = True
        with self.assertRaises(Exception):
            self.client.speech.create(text="do not replay", voice_id="voice")
        self.assertEqual(sum(r[0] == "POST" for r in self.requests), 2)

    def test_first_pcm_is_readable_before_the_response_completes(self):
        self.split_audio = True
        with self.client.speech.stream(text="hello", voice_id="voice") as body:
            self.assertEqual(body.read(2), b"pc")
            self.assertFalse(self.tail_written.is_set(), 'Transport buffered the full response before first audio')
            self.send_tail.set()
            self.assertEqual(body.read(), b"m!")

    def test_dev_combined_server_health_is_supported(self):
        self.primary_health_missing = True
        self.client.connect()
        self.assertEqual([r[1] for r in self.requests], ['/__ingress/health', '/api/internal/health'])


if __name__ == "__main__":
    unittest.main()
