import json
import os
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from chunfeng_m5.app import ChunfengApp

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")
from chunfeng_m5.server import ChunfengHandler, LocalServer
from chunfeng_m5.share import (
    ShareAccess,
    format_pair_code,
    is_share_source,
    is_tailscale_ip,
    normalize_pair_code,
)


class ShareUnitTests(unittest.TestCase):
    def test_tailscale_network_detection(self):
        self.assertTrue(is_tailscale_ip("100.64.0.1"))
        self.assertTrue(is_tailscale_ip("100.127.255.254"))
        self.assertTrue(is_tailscale_ip("fd7a:115c:a1e0::884e:3365"))
        self.assertTrue(is_tailscale_ip("::ffff:100.64.0.10"))
        self.assertFalse(is_tailscale_ip("10.16.68.143"))
        self.assertFalse(is_tailscale_ip("8.8.8.8"))
        self.assertFalse(is_tailscale_ip("not-an-ip"))
        self.assertTrue(is_share_source("127.0.0.1"))
        self.assertTrue(is_share_source("100.64.0.10"))
        self.assertFalse(is_share_source("192.168.1.20"))

    def test_pair_code_normalization(self):
        self.assertEqual(normalize_pair_code(" abcd-2345 "), "ABCD2345")
        self.assertEqual(format_pair_code("abcd2345"), "ABCD-2345")

    def test_access_persistence_and_rate_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "auth.json"
            first = ShareAccess(path, pair_code="ABCD2345")
            second = ShareAccess(path)
            self.assertEqual(second.pair_code, "ABCD-2345")
            self.assertEqual(second.token, first.token)
            self.assertTrue(first.verify_token(first.cookie_header().split("chunfeng_auth=", 1)[1].split(";", 1)[0]))
            for _ in range(8):
                self.assertEqual(first.attempt_pair("100.64.0.2", "00000000"), (False, "bad_code"))
            self.assertEqual(first.attempt_pair("100.64.0.2", "ABCD2345"), (False, "rate_limited"))
            self.assertEqual(first.attempt_pair("100.64.0.3", "ABCD2345"), (True, "ok"))

    def test_cookie_parsing(self):
        access = ShareAccess(pair_code="ABCD2345")
        cookie = access.cookie_header()
        token = access.token_from_cookie("other=1; " + cookie)
        self.assertTrue(access.verify_token(token))
        self.assertFalse(access.verify_token("wrong"))
        self.assertIsNone(access.token_from_cookie("other=1"))

    def test_state_file_does_not_store_plaintext_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "auth.json"
            access = ShareAccess(path, pair_code="ABCD2345")
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn(access.token, raw)
            self.assertIn('"version": 2', raw)

    def test_rotation_invalidates_old_token_and_changes_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "auth.json"
            access = ShareAccess(path, pair_code="ABCD2345")
            old_code, old_token = access.pair_code, access.token
            new_code = access.rotate()
            self.assertNotEqual(new_code, old_code)
            self.assertNotEqual(access.token, old_token)
            self.assertFalse(access.verify_token(old_token))
            self.assertTrue(access.verify_token(access.token))
            reloaded = ShareAccess(path)
            self.assertEqual(reloaded.pair_code, new_code)
            self.assertEqual(reloaded.token, access.token)

    def test_expired_token_needs_re_pair_and_rotates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "auth.json"
            access = ShareAccess(path, pair_code="ABCD2345")
            access._token_expires_at = time.time() - 1
            self.assertFalse(access.verify_token(access.token))
            old_token = access.token
            ok, reason = access.attempt_pair("100.64.0.2", "ABCD2345")
            self.assertEqual((ok, reason), (True, "ok"))
            self.assertNotEqual(access.token, old_token)
            self.assertTrue(access.verify_token(access.token))


class ShareServerTests(unittest.TestCase):
    def setUp(self):
        self.app = ChunfengApp(db_path=":memory:", scheduler=False)
        self.app.update_settings({"age_confirmed": True})
        self.server = LocalServer(
            self.app,
            host="127.0.0.1",
            port=0,
            share=True,
            pair_code="ABCD2345",
            public_url="http://100.64.0.10:8765/",
        ).start()
        self.base = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()

    def _request(self, path, method="GET", body=None, headers=None):
        headers = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        req = Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urlopen(req, timeout=4) as resp:
                return resp.status, resp.read(), resp.headers
        except HTTPError as exc:
            try:
                return exc.code, exc.read(), exc.headers
            finally:
                exc.close()

    @staticmethod
    def _as_client(ip):
        return mock.patch.object(ChunfengHandler, "_client_ip", lambda self: ip)

    def test_local_loopback_is_not_required_to_pair(self):
        status, raw, _ = self._request("/api/auth/status")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual(data, {"share": True, "required": False, "authenticated": True, "local": True})
        status, raw, _ = self._request("/api/settings")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["settings"]["age_confirmed"])
        status, raw, _ = self._request("/api/share/info")
        self.assertEqual(status, 200)
        info = json.loads(raw)
        self.assertTrue(info["enabled"])
        self.assertEqual(info["pair_code"], "ABCD-2345")
        self.assertEqual(info["url"], "http://100.64.0.10:8765/")

    def test_tailscale_client_needs_pairing_and_cookie(self):
        with self._as_client("100.64.0.10"):
            status, raw, _ = self._request("/api/auth/status")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(raw), {"share": True, "required": True, "authenticated": False, "local": False})
            for path in ("/", "/static/app.js", "/api/auth/status"):
                status, _, _ = self._request(path)
                self.assertEqual(status, 200, path)
            for path in ("/api/settings", "/api/state", "/api/debug", "/api/portraits"):
                status, _, _ = self._request(path)
                self.assertEqual(status, 401, path)
            status, _, _ = self._request("/api/share/info")
            self.assertEqual(status, 403)

            status, _, _ = self._request("/api/auth/pair", "POST", {"code": "00000000"})
            self.assertEqual(status, 401)
            status, raw, headers = self._request("/api/auth/pair", "POST", {"code": "abcd-2345"})
            self.assertEqual(status, 200)
            cookie = headers.get("Set-Cookie")
            self.assertIn("chunfeng_auth=", cookie)
            self.assertIn("HttpOnly", cookie)
            self.assertIn("SameSite=Strict", cookie)
            cookie_pair = cookie.split(";", 1)[0]

            status, raw, _ = self._request("/api/settings", headers={"Cookie": cookie_pair})
            self.assertEqual(status, 200)
            status, _, _ = self._request("/api/state", headers={"Cookie": cookie_pair})
            self.assertEqual(status, 200)
            status, _, _ = self._request(
                "/api/settings",
                headers={"Cookie": cookie_pair, "Origin": "http://evil.example"},
            )
            self.assertEqual(status, 403)

            self.assertIn(" 401 ", self._ws_handshake(""))
            self.assertIn(" 101 ", self._ws_handshake(cookie_pair))

    def test_tailscale_host_header_is_allowed(self):
        with self._as_client("100.64.0.10"):
            status, _, _ = self._request(
                "/api/auth/status",
                headers={"Host": f"100.64.0.10:{self.server.port}"},
            )
            self.assertEqual(status, 200)
            status, _, _ = self._request(
                "/api/auth/status",
                headers={"Host": f"evil.example:{self.server.port}"},
            )
            self.assertEqual(status, 403)

    def test_non_tailscale_remote_source_is_rejected(self):
        with self._as_client("10.16.68.143"):
            for path in ("/", "/api/auth/status", "/api/settings"):
                status, _, _ = self._request(path)
                self.assertEqual(status, 403, path)

    def test_pair_endpoint_rate_limits_bad_codes(self):
        with self._as_client("100.64.0.10"):
            for _ in range(8):
                status, _, _ = self._request("/api/auth/pair", "POST", {"code": "00000000"})
                self.assertEqual(status, 401)
            status, _, _ = self._request("/api/auth/pair", "POST", {"code": "ABCD2345"})
            self.assertEqual(status, 429)

    def test_share_reset_is_local_only_and_invalidates_old_cookie(self):
        access = self.server.httpd.access
        old_code, old_token = access.pair_code, access.token
        status, raw, _ = self._request("/api/share/reset", "POST", {})
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertNotEqual(data["pair_code"], old_code)
        self.assertFalse(access.verify_token(old_token))
        self.assertTrue(access.verify_token(access.token))
        with self._as_client("100.64.0.10"):
            status, _, _ = self._request("/api/share/reset", "POST", {})
            self.assertEqual(status, 403)

    def _ws_handshake(self, cookie):
        key = "dGhlIHNhbXBsZSBub25jZQ=="
        request = (
            f"GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{self.server.port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
            + (f"Cookie: {cookie}\r\n" if cookie else "")
            + "\r\n"
        )
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=4) as sock:
            sock.sendall(request.encode("ascii"))
            return sock.recv(4096).split(b"\r\n", 1)[0].decode("ascii", "replace")


class ShareDisabledTests(unittest.TestCase):
    def test_share_info_disabled_by_default(self):
        app = ChunfengApp(db_path=":memory:", scheduler=False)
        app.update_settings({"age_confirmed": True})
        server = LocalServer(app, host="127.0.0.1", port=0).start()
        try:
            with urlopen(f"http://127.0.0.1:{server.port}/api/share/info", timeout=4) as resp:
                self.assertEqual(json.loads(resp.read()), {"enabled": False})
            with urlopen(f"http://127.0.0.1:{server.port}/api/auth/status", timeout=4) as resp:
                self.assertEqual(
                    json.loads(resp.read()),
                    {"share": False, "required": False, "authenticated": True, "local": True},
                )
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()
