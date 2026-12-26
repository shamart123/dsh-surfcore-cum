import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import start_chunfeng


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        payload = json.dumps({"snapshot": {}, "device": {}, "messages": [], "actual": {}, "screen": {}}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class _StubApp:
    def __init__(self):
        self.calls = []

    def update_settings(self, payload):
        self.calls.append(payload)
        return True, ""


class LauncherTests(unittest.TestCase):
    def test_service_running_only_accepts_spring_shape(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        self.assertTrue(start_chunfeng.service_running(server.server_address[1]))

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        self.addCleanup(sock.close)
        port = sock.getsockname()[1]
        self.assertTrue(start_chunfeng.port_in_use(port))
        self.assertFalse(start_chunfeng.service_running(port))

    def test_clean_test_settings_turns_off_only_test_flags(self):
        app = _StubApp()
        self.assertTrue(start_chunfeng.clean_test_settings(app))
        self.assertEqual(app.calls, [{
            "dev_mode": False,
            "screen.enabled": False,
            "screen.cloud_consent": False,
        }])


if __name__ == "__main__":
    unittest.main()
