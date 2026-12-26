"""连接过的设备缓存：成功连接后落盘，重启后可直接再次连接，无需重新扫描。"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")

from chunfeng_device.adapters import DkPtproAdapter
from chunfeng_m5.app import ChunfengApp
from tests.test_adapters import FakeBleTransport
from tests.test_auto_connect import AutoConnectDeviceClient


class KnownDeviceCacheTests(unittest.TestCase):
    def test_connection_is_cached_and_available_after_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "chunfeng.db")
            first = AutoConnectDeviceClient()
            app = ChunfengApp(
                db,
                scheduler=False,
                now_ms=1000,
                clock=lambda: 1_767_225_600_000,
                device_backend="dk-ptpro",
                device_client=first,
                auto_connect=False,
            )
            self.addCleanup(app.shutdown)

            ok, state = app.device_connect("AA:BB:CC:DD:EE:01")
            self.assertTrue(ok, state)
            known = app.known_devices_payload()
            self.assertEqual(len(known), 1)
            self.assertEqual(known[0]["id"], "AA:BB:CC:DD:EE:01")
            self.assertEqual(known[0]["backend"], "dk-ptpro")
            self.assertEqual(known[0]["connect_count"], 1)

            cache = Path(tmp) / "connected-devices" / "devices.json"
            self.assertTrue(cache.is_file())
            saved = json.loads(cache.read_text(encoding="utf-8"))
            self.assertEqual(saved["devices"][0]["id"], "AA:BB:CC:DD:EE:01")
            app.shutdown()

            # 新的服务进程（新 adapter/客户端）只凭缓存列表就能重新连接。
            restarted = AutoConnectDeviceClient()
            app2 = ChunfengApp(
                db,
                scheduler=False,
                now_ms=1000,
                clock=lambda: 1_767_225_601_000,
                device_backend="dk-ptpro",
                device_client=restarted,
                auto_connect=False,
            )
            self.addCleanup(app2.shutdown)
            self.assertEqual(app2.known_devices_payload()[0]["id"], "AA:BB:CC:DD:EE:01")
            ok, state = app2.device_connect("AA:BB:CC:DD:EE:01")
            self.assertTrue(ok, state)
            self.assertEqual(app2.known_devices_payload()[0]["connect_count"], 2)
            # Windows 上 SQLite 文件句柄必须释放后，TemporaryDirectory 才能清理。
            app2.shutdown()


class DkPtproCachedConnectTests(unittest.TestCase):
    def test_connects_cached_ble_address_without_scan(self) -> None:
        transport = FakeBleTransport()
        adapter = DkPtproAdapter(transport=transport, heartbeat_seconds=60.0)
        self.addCleanup(adapter.close)
        info = adapter.connect("AA:BB:CC:DD:EE:01")
        self.assertEqual(transport.connected_addr, "AA:BB:CC:DD:EE:01")
        self.assertEqual(info["id"], "AA:BB:CC:DD:EE:01")


if __name__ == "__main__":
    unittest.main()
