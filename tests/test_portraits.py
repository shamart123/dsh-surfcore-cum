import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from chunfeng_m5.app import ChunfengApp

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")
from chunfeng_m5.server import LocalServer


PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Z0X0AAAAASUVORK5CYII="
)
PNG_DATA_URL = "data:image/png;base64," + base64.b64encode(PNG_BYTES).decode("ascii")


class PortraitAppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.portraits_dir = Path(self.tmp.name) / "portraits"
        self.app = ChunfengApp(
            db_path=str(Path(self.tmp.name) / "test.db"),
            scheduler=False,
            device_backend="none",
            portraits_dir=self.portraits_dir,
        )

    def tearDown(self):
        self.app.shutdown()
        self.tmp.cleanup()

    def test_import_scan_and_select_custom_portrait(self):
        builtins = {item["id"] for item in self.app.portraits_payload()}
        self.assertEqual(builtins, {"placeholder", "deepseek-maid"})

        ok, result = self.app.import_portrait("我的 立绘.PNG", PNG_DATA_URL)
        self.assertTrue(ok, result)
        portrait_id = result["portrait"]
        self.assertTrue(portrait_id.startswith("user-"))
        self.assertTrue(portrait_id.endswith(".png"))
        self.assertTrue((self.portraits_dir / portrait_id[len("user-"):]).is_file())
        self.assertIn(portrait_id, {item["id"] for item in result["portraits"]})
        self.assertEqual(self.app.settings_payload()["settings"]["portrait"], portrait_id)

        # A file dropped into the folder is picked up on the next scan, without a manifest.
        dropped = self.portraits_dir / "dropped.webp"
        dropped.write_bytes(b"RIFF\x00\x00\x00\x00WEBPVP8 ")
        payload = {item["id"]: item for item in self.app.portraits_payload()}
        self.assertIn("user-dropped.webp", payload)
        self.assertIn("/api/portraits/file/", payload["user-dropped.webp"]["url"])

        ok, err = self.app.update_settings({"portrait": "deepseek-maid"})
        self.assertTrue(ok, err)
        ok, err = self.app.update_settings({"portrait": portrait_id})
        self.assertTrue(ok, err)
        ok, err = self.app.update_settings({"portrait": "user-not-there.png"})
        self.assertFalse(ok)
        self.assertIn("不可用", err)

    def test_import_rejects_non_images_and_unsafe_names(self):
        ok, err = self.app.import_portrait("x.png", "data:image/png;base64,aGVsbG8=")
        self.assertFalse(ok)
        self.assertIn("有效", err)
        ok, err = self.app.import_portrait("x.svg", "data:image/svg+xml;base64," + base64.b64encode(b"<svg/>").decode())
        self.assertFalse(ok)
        self.assertEqual(self.app.portraits_payload()[0]["id"], "placeholder")
        self.assertIsNone(self.app.portrait_path("../secret.png"))
        self.assertIsNone(self.app.portrait_path(""))

        ok, result = self.app.import_portrait("../../evil?.PNG", PNG_DATA_URL)
        self.assertTrue(ok, result)
        self.assertTrue((self.portraits_dir / result["portrait"][len("user-"):]).is_file())
        self.assertNotIn("..", result["portrait"])
        self.assertNotIn("/", result["portrait"])

    def test_duplicate_upload_gets_unique_name(self):
        ok1, first = self.app.import_portrait("same.png", PNG_DATA_URL)
        ok2, second = self.app.import_portrait("same.png", PNG_DATA_URL)
        self.assertTrue(ok1 and ok2)
        self.assertNotEqual(first["portrait"], second["portrait"])

    def test_delete_custom_portrait_removes_file_and_falls_back(self):
        ok, first = self.app.import_portrait("first.png", PNG_DATA_URL)
        self.assertTrue(ok, first)
        ok, second = self.app.import_portrait("second.png", PNG_DATA_URL)
        self.assertTrue(ok, second)
        second_file = self.portraits_dir / second["portrait"][len("user-"):]
        first_file = self.portraits_dir / first["portrait"][len("user-"):]
        self.assertTrue(second_file.is_file())

        ok, result = self.app.delete_portrait(second["portrait"])
        self.assertTrue(ok, result)
        self.assertFalse(second_file.exists())
        self.assertTrue(first_file.is_file())
        self.assertEqual(result["portrait"], "placeholder")
        self.assertEqual(self.app.settings_payload()["settings"]["portrait"], "placeholder")
        self.assertNotIn(second["portrait"], {item["id"] for item in self.app.portraits_payload()})
        self.assertIn(first["portrait"], {item["id"] for item in self.app.portraits_payload()})

    def test_delete_builtin_hides_it_but_protects_default(self):
        ok, err = self.app.delete_portrait("placeholder")
        self.assertFalse(ok)
        self.assertIn("不能删除", err)
        ok, err = self.app.delete_portrait("not-there")
        self.assertFalse(ok)

        ok, err = self.app.update_settings({"portrait": "deepseek-maid"})
        self.assertTrue(ok, err)
        ok, result = self.app.delete_portrait("deepseek-maid")
        self.assertTrue(ok, result)
        self.assertEqual(result["portrait"], "placeholder")
        self.assertEqual(result["deleted"], "deepseek-maid")
        ids = {item["id"] for item in self.app.portraits_payload()}
        self.assertNotIn("deepseek-maid", ids)
        ok, err = self.app.update_settings({"portrait": "deepseek-maid"})
        self.assertFalse(ok)
        self.assertEqual(self.app.portraits_payload()[0]["id"], "placeholder")


class PortraitServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = ChunfengApp(
            db_path=str(Path(self.tmp.name) / "test.db"),
            scheduler=False,
            device_backend="none",
            portraits_dir=Path(self.tmp.name) / "portraits",
        )
        self.app.update_settings({"age_confirmed": True})
        self.server = LocalServer(self.app, host="127.0.0.1", port=0).start()
        self.base = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        self.app.shutdown()
        self.tmp.cleanup()

    def test_portrait_http_routes(self):
        with urlopen(self.base + "/api/portraits", timeout=4) as res:
            listing = json.loads(res.read().decode("utf-8"))
        self.assertEqual(listing["portraits"][0]["id"], "placeholder")

        body = json.dumps({"filename": "测试.png", "data": PNG_DATA_URL}).encode("utf-8")
        req = Request(
            self.base + "/api/portraits/upload",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=4) as res:
            result = json.loads(res.read().decode("utf-8"))
        self.assertTrue(result["ok"])
        self.assertTrue(result["portrait"].startswith("user-"))
        self.assertEqual(self.app.settings_payload()["settings"]["portrait"], result["portrait"])

        name = result["portrait"][len("user-"):]
        from urllib.parse import quote
        with urlopen(self.base + "/api/portraits/file/" + quote(name), timeout=4) as res:
            self.assertEqual(res.read(), PNG_BYTES)
            self.assertTrue((res.headers.get("Content-Type") or "").startswith("image/png"))

        delete_body = json.dumps({"portrait": result["portrait"]}).encode("utf-8")
        delete_req = Request(
            self.base + "/api/portraits/delete",
            data=delete_body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(delete_req, timeout=4) as res:
            deleted = json.loads(res.read().decode("utf-8"))
        self.assertTrue(deleted["ok"])
        self.assertEqual(deleted["portrait"], "placeholder")
        self.assertNotIn(result["portrait"], {item["id"] for item in deleted["portraits"]})
        with self.assertRaises(HTTPError) as exc:
            urlopen(self.base + "/api/portraits/file/" + quote(name), timeout=4)
        self.assertEqual(exc.exception.code, 404)
        exc.exception.close()

        protected = Request(
            self.base + "/api/portraits/delete",
            data=json.dumps({"portrait": "placeholder"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as exc:
            urlopen(protected, timeout=4)
        self.assertEqual(exc.exception.code, 400)
        exc.exception.close()


if __name__ == "__main__":
    unittest.main()
