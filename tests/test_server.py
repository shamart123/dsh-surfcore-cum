import base64
import json
import os
import socket
import struct
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from chunfeng_m5.app import ChunfengApp

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")
from chunfeng_m5.server import LocalServer, QueuedWsClient


class WSClient:
    def __init__(self, host, port):
        self.sock = socket.create_connection((host, port), timeout=4)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET /ws HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(request.encode("ascii"))
        self.buffer = b""
        while b"\r\n\r\n" not in self.buffer:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise AssertionError("handshake closed")
            self.buffer += chunk
        head, self.buffer = self.buffer.split(b"\r\n\r\n", 1)
        assert b"101 Switching Protocols" in head, head
        assert b"Sec-WebSocket-Accept" in head, head

    def _read_exact(self, n):
        while len(self.buffer) < n:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise AssertionError("socket closed")
            self.buffer += chunk
        out, self.buffer = self.buffer[:n], self.buffer[n:]
        return out

    def recv_json(self, timeout=4.0):
        self.sock.settimeout(timeout)
        while True:
            b1, b2 = self._read_exact(2)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            if b2 & 0x80:
                mask = self._read_exact(4)
            else:
                mask = None
            data = self._read_exact(length)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            opcode = b1 & 0x0F
            if opcode == 0x1:
                return json.loads(data.decode("utf-8"))
            if opcode == 0x8:
                raise AssertionError("server sent close")

    def send_text(self, text):
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        if len(payload) < 126:
            header.append(0x80 | len(payload))
        elif len(payload) < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", len(payload)))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", len(payload)))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def send_json(self, obj):
        self.send_text(json.dumps(obj, ensure_ascii=False))

    def wait_type(self, mtype, predicate=None, timeout=4.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = self.recv_json(max(0.1, deadline - time.time()))
            if msg.get("type") == mtype and (predicate is None or predicate(msg)):
                return msg
        raise AssertionError(f"timeout waiting for {mtype}")

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.app = ChunfengApp(db_path=":memory:", scheduler=False)
        self.app.update_settings({"age_confirmed": True})
        self.server = LocalServer(self.app, host="127.0.0.1", port=0).start()
        self.base = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        self.app.shutdown()

    def get(self, path):
        with urlopen(self.base + path, timeout=4) as res:
            return res.status, res.read().decode("utf-8")

    def post(self, path, obj):
        req = Request(self.base + path, data=json.dumps(obj).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(req, timeout=4) as res:
            return res.status, json.loads(res.read().decode("utf-8"))

    def test_http_pages_and_api(self):
        status, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("春风·伴侣", body)
        self.assertIn("stopBtn", body)
        status, js = self.get("/static/app.js")
        self.assertEqual(status, 200)
        self.assertIn("state.snapshot", js)
        status, css = self.get("/static/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("--accent", css)
        status, settings = self.get("/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(settings)["brain"]["provider_id"], "builtin:placeholder")
        status, state = self.get("/api/state")
        self.assertEqual(json.loads(state)["snapshot"]["state"], "connected")
        status, data = self.post("/api/mock", {"action": "disconnect"})
        self.assertEqual(status, 200)
        self.assertEqual(data["snapshot"]["state"], "idle")
        status, data = self.post("/api/mock", {"action": "connect"})
        self.assertEqual(data["snapshot"]["state"], "connected")
        status, debug = self.get("/api/debug")
        self.assertIn("audit", json.loads(debug))

    def test_websocket_protocol_and_stop(self):
        ws = WSClient("127.0.0.1", self.server.port)
        try:
            snap = ws.wait_type("state.snapshot")
            self.assertEqual(snap["payload"]["state"], "connected")
            self.assertTrue(ws.wait_type("device.state")["payload"]["connected"])

            now = int(time.time() * 1000)
            ws.send_json({"v": 1, "type": "ping", "id": "p1", "ts": now, "payload": {}})
            pong = ws.wait_type("pong")
            self.assertEqual(pong.get("reply_to"), "p1")

            ws.send_json({"v": 1, "type": "session.start", "id": "p2", "ts": now, "payload": {"controller": "manual"}})
            active = ws.wait_type("state.snapshot", lambda m: m["payload"]["state"] == "active")
            self.assertEqual(active["payload"]["control_owner"], "manual")

            ws.send_json({"v": 1, "type": "stop.request", "id": "p3", "ts": now, "payload": {"source": "button"}})
            stopped = ws.wait_type("state.snapshot", lambda m: m["payload"]["state"] == "stopped")
            self.assertEqual(stopped["payload"]["stop"]["reason"], "button")

            ws.send_json({"v": 1, "type": "session.start", "id": "p4", "ts": now, "payload": {"controller": "ai"}})
            err = ws.wait_type("error")
            self.assertEqual(err["payload"]["code"], "must_resume_first")

            ws.send_json({"v": 1, "type": "bogus", "id": "p5", "ts": now, "payload": {}})
            err2 = ws.wait_type("error")
            self.assertEqual(err2["payload"]["code"], "internal_error")
        finally:
            ws.close()

    def test_cross_site_and_plain_text_are_rejected(self):
        def rejected(request):
            with self.assertRaises(HTTPError) as caught:
                urlopen(request, timeout=4)
            code = caught.exception.code
            caught.exception.close()
            return code

        code = rejected(Request(
            self.base + "/api/settings",
            data=b'{"age_confirmed": false}',
            headers={"Content-Type": "application/json", "Origin": "http://evil.example"},
            method="POST",
        ))
        self.assertEqual(code, 403)
        self.assertIs(self.app.store.get_setting("age_confirmed"), True)

        code = rejected(Request(
            self.base + "/api/debug/action",
            data=b'{"action": "disconnect"}',
            headers={"Content-Type": "text/plain", "Origin": self.base},
            method="POST",
        ))
        self.assertEqual(code, 415)
        self.assertEqual(self.app.machine.state, "connected")

        code = rejected(Request(
            self.base + "/api/state",
            headers={"Origin": "http://evil.example"},
        ))
        self.assertEqual(code, 403)

        sock = socket.create_connection(("127.0.0.1", self.server.port), timeout=4)
        try:
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            sock.sendall(
                (
                    "GET /ws HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{self.server.port}\r\n"
                    "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                    "Origin: http://evil.example\r\n\r\n"
                ).encode("ascii")
            )
            data = sock.recv(4096)
            self.assertIn(b" 403 ", data.split(b"\r\n", 1)[0])
        finally:
            sock.close()

    def test_bad_json_errors_have_unique_ids(self):
        ws = WSClient("127.0.0.1", self.server.port)
        try:
            ws.wait_type("state.snapshot")
            ws.send_text("{broken-1")
            err1 = ws.wait_type("error")
            ws.send_text("{broken-2")
            err2 = ws.wait_type("error")
            self.assertNotEqual(err1["id"], err2["id"])
            self.assertEqual(err2["payload"]["code"], "internal_error")
            ws.send_json({"v": 1, "type": "ping", "id": "still-alive", "ts": 1, "payload": {}})
            self.assertEqual(ws.wait_type("pong").get("reply_to"), "still-alive")
        finally:
            ws.close()

    def test_handler_exception_does_not_trigger_ui_lost(self):
        ws = WSClient("127.0.0.1", self.server.port)
        try:
            ws.wait_type("state.snapshot")
            now = int(time.time() * 1000)
            self.app.handle_envelope(
                {"v": 1, "type": "session.start", "id": "a1", "ts": now, "payload": {"controller": "manual"}}
            )
            self.assertEqual(self.app.machine.state, "active")

            def boom(*args, **kwargs):
                raise RuntimeError("boom")

            self.app.handle_envelope = boom
            ws.send_json({"v": 1, "type": "ping", "id": "bad", "ts": now, "payload": {}})
            err = ws.wait_type("error")
            self.assertEqual(err["payload"]["code"], "internal_error")
            self.assertEqual(self.app.machine.state, "active")
        finally:
            ws.close()

    def test_queued_ws_client_queue_is_bounded(self):
        class BlockingWs:
            def __init__(self):
                self.started = threading.Event()
                self.release = threading.Event()
                self.closed = False

            def send_json(self, obj):
                self.started.set()
                self.release.wait(2.0)

            def close(self):
                self.closed = True
                self.release.set()

        ws = BlockingWs()
        client = QueuedWsClient(ws, maxsize=2)
        try:
            client.send_json({"n": 0})
            self.assertTrue(ws.started.wait(1.0))
            client.send_json({"n": 1})
            client.send_json({"n": 2})
            with self.assertRaises(ConnectionError):
                client.send_json({"n": 3})
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()
