"""设备开机自动发现与连接。"""
from __future__ import annotations

import os
import time
import unittest

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")

from chunfeng_m5.app import ChunfengApp


class AutoConnectDeviceClient:
    def __init__(self) -> None:
        self.started = False
        self.closed = False
        self.ready = True
        self.devices: list[dict] = []
        self.scan_calls = 0
        self.connect_calls: list[str] = []
        self.connected: dict | None = None

    def start(self) -> None:
        self.started = True

    def close(self) -> None:
        self.closed = True

    def scan(self) -> list[dict]:
        self.scan_calls += 1
        return list(self.devices)

    def connect(self, device_id: str) -> dict:
        self.connect_calls.append(device_id)
        self.connected = {
            "id": device_id,
            "name": "DK-PTPRO",
            "backend": "dk-ptpro",
            "kinds": ["vibration", "suction"],
            "battery": None,
        }
        return self._state(True)

    def disconnect(self) -> dict:
        self.connected = None
        return self._state(False)

    def _state(self, connected: bool) -> dict:
        if not connected or not self.connected:
            return {
                "connected": False,
                "id": None,
                "name": None,
                "kinds": [],
                "battery": None,
                "outputs": {},
                "armed": False,
                "last_error": None,
            }
        return {
            "connected": True,
            "id": self.connected["id"],
            "name": self.connected["name"],
            "kinds": ["vibration", "suction"],
            "battery": None,
            "outputs": {"vibration": 0, "suction": 0},
            "armed": True,
            "last_error": None,
        }

    def arm(self) -> None:
        pass

    def set_command(self, kind: str, level: int, duration_ms: int) -> None:
        pass

    def stop_all(self, reason: str = "system") -> None:
        pass

    def status(self) -> dict:
        return {"backend": "dk-ptpro", "running": self.started, "ready": self.ready, "pid": None}


def wait_until(fn, timeout: float = 3.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.02)
    return bool(fn())


class AutoConnectTests(unittest.TestCase):
    def _app(self, fake: AutoConnectDeviceClient, *, auto_connect: bool = False) -> ChunfengApp:
        return ChunfengApp(
            ":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: 1000,
            device_backend="dk-ptpro",
            device_client=fake,
            auto_connect=auto_connect,
        )

    def test_auto_connect_waits_for_device_then_connects(self) -> None:
        fake = AutoConnectDeviceClient()
        app = self._app(fake)
        try:
            self.assertFalse(app._auto_connect_once())
            self.assertFalse(app.machine.device_connected)
            fake.devices = [{"id": "23:DE:B9:B6:C6:2C", "name": "DK-PTPRO"}]
            self.assertTrue(app._auto_connect_once())
            self.assertTrue(app.machine.device_connected)
            self.assertEqual(fake.connect_calls, ["23:DE:B9:B6:C6:2C"])
            scans = fake.scan_calls
            self.assertFalse(app._auto_connect_once())
            self.assertEqual(fake.scan_calls, scans, "已连接后不应继续扫描")
        finally:
            app.shutdown()

    def test_manual_disconnect_pauses_auto_until_scan_or_connect(self) -> None:
        fake = AutoConnectDeviceClient()
        fake.devices = [{"id": "23:DE:B9:B6:C6:2C", "name": "DK-PTPRO"}]
        app = self._app(fake)
        try:
            self.assertTrue(app._auto_connect_once())
            ok, _ = app.device_disconnect()
            self.assertTrue(ok)
            self.assertFalse(app.machine.device_connected)
            scans = fake.scan_calls
            self.assertFalse(app._auto_connect_once(), "手动断开后不能自动重连")
            self.assertEqual(fake.scan_calls, scans)
            ok, _ = app.device_scan()
            self.assertTrue(ok)
            self.assertTrue(app._auto_connect_once(), "手动扫描后恢复自动连接")
            self.assertTrue(app.machine.device_connected)
        finally:
            app.shutdown()

    def test_background_loop_connects_after_device_appears(self) -> None:
        fake = AutoConnectDeviceClient()
        app = self._app(fake, auto_connect=True)
        try:
            self.assertFalse(app.machine.device_connected)
            fake.devices = [{"id": "23:DE:B9:B6:C6:2C", "name": "DK-PTPRO"}]
            self.assertTrue(
                wait_until(lambda: app.machine.device_connected, timeout=3.5),
                "后台自动连接线程没有发现设备",
            )
            self.assertEqual(fake.connect_calls, ["23:DE:B9:B6:C6:2C"])
        finally:
            app.shutdown()

    def test_auto_connect_backoff_delays_grow_and_cap(self) -> None:
        fake = AutoConnectDeviceClient()
        app = self._app(fake)
        try:
            self.assertEqual(
                [app._auto_connect_delay(i) for i in range(1, 7)],
                [4.0, 8.0, 16.0, 30.0, 60.0, 60.0],
            )
            self.assertEqual(app._auto_connect_delay(0), 4.0)
        finally:
            app.shutdown()


if __name__ == "__main__":
    unittest.main()
