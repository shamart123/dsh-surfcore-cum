import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from chunfeng_m5.app import ChunfengApp
from chunfeng_m5.paths import (
    default_db_path,
    default_share_state_path,
    migrate_legacy_data,
    user_data_dir,
)
from chunfeng_m5.server import LocalServer


class ReleasePathTests(unittest.TestCase):
    def test_data_dir_uses_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"CHUNFENG_DATA_DIR": tmp}):
                self.assertEqual(user_data_dir(), Path(tmp).resolve())
                self.assertEqual(default_db_path(), Path(tmp).resolve() / "chunfeng.db")
                self.assertEqual(default_share_state_path(), Path(tmp).resolve() / "share-auth.json")

    def test_legacy_data_migration_copies_once_without_deleting_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy = root / "project" / "data"
            (legacy / "portraits").mkdir(parents=True)
            (legacy / "chunfeng.db").write_bytes(b"legacy-db")
            (legacy / "portraits" / "me.png").write_bytes(b"png")
            env = {"LOCALAPPDATA": str(root / "local"), "CHUNFENG_DATA_DIR": ""}
            with patch.dict(os.environ, env):
                self.assertTrue(migrate_legacy_data(root / "project"))
                target = user_data_dir()
                self.assertEqual((target / "chunfeng.db").read_bytes(), b"legacy-db")
                self.assertEqual((target / "portraits" / "me.png").read_bytes(), b"png")
                self.assertTrue((legacy / "chunfeng.db").exists())
                # Removing the migrated DB must not silently resurrect the legacy copy.
                (target / "chunfeng.db").unlink()
                self.assertFalse(migrate_legacy_data(root / "project"))
                self.assertFalse((target / "chunfeng.db").exists())


class AdminShutdownTests(unittest.TestCase):
    def setUp(self):
        self.app = ChunfengApp(db_path=":memory:", scheduler=False)
        self.server = LocalServer(self.app, host="127.0.0.1", port=0).start()
        self.base = f"http://127.0.0.1:{self.server.port}"
        self.token = "unit-test-admin-token"

    def tearDown(self):
        try:
            self.server.stop()
        finally:
            self.app.shutdown()

    def _post(self, path, payload, headers=None):
        request = Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST",
        )
        with urlopen(request, timeout=4) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_admin_shutdown_requires_token(self):
        with patch.dict(os.environ, {"CHUNFENG_ADMIN_TOKEN": self.token}):
            for headers in ({}, {"X-Chunfeng-Admin-Token": "wrong"}):
                with self.assertRaises(HTTPError) as ctx:
                    self._post("/api/admin/shutdown", {}, headers)
                self.assertEqual(ctx.exception.code, 403)
                ctx.exception.close()
            self.assertFalse(self.app.exit_requested())

    def test_admin_shutdown_with_token_closes_app(self):
        with patch.dict(os.environ, {"CHUNFENG_ADMIN_TOKEN": self.token}):
            status, data = self._post(
                "/api/admin/shutdown",
                {},
                {"X-Chunfeng-Admin-Token": self.token},
            )
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertTrue(self.app.exit_requested())

    def test_admin_shutdown_zeroes_active_mock_output(self):
        self.app.update_settings({"age_confirmed": True})
        self.assertTrue(self.app.post_mock("connect"))
        now = int(time.time() * 1000)
        self.app.handle_envelope({
            "v": 1, "type": "session.start", "id": "s1", "ts": now,
            "payload": {"controller": "manual"},
        })
        self.app.handle_envelope({
            "v": 1, "type": "manual.command", "id": "m1", "ts": now + 1,
            "payload": {"kind": "vibration", "level": 6, "duration_ms": 5000},
        })
        self.assertEqual(self.app.machine.outputs["vibration"], 6)
        with patch.dict(os.environ, {"CHUNFENG_ADMIN_TOKEN": self.token}):
            status, data = self._post(
                "/api/admin/shutdown",
                {},
                {"X-Chunfeng-Admin-Token": self.token},
            )
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(self.app.machine.outputs["vibration"], 0)
        self.assertEqual(self.app.machine.state, "stopped")


if __name__ == "__main__":
    unittest.main()
