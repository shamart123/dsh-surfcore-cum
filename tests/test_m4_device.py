"""M4：设备守护子进程桥、设备后端接入与核心事件转发。"""
from __future__ import annotations

import threading
import time
import unittest
import os
import json
import urllib.request
from pathlib import Path

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")

from chunfeng_m5.app import ChunfengApp
from chunfeng_m5.device_client import DeviceClient
from chunfeng_m5.server import LocalServer


def envelope(mtype: str, payload: dict, mid: str) -> dict:
    return {"v": 1, "type": mtype, "id": mid, "ts": int(time.time() * 1000), "payload": payload}


def wait_until(fn, timeout: float = 3.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.02)
    return bool(fn())


class FakeDeviceClient:
    def __init__(self) -> None:
        self.started = False
        self.closed = False
        self.armed = 0
        self.commands: list[tuple[str, int, int]] = []
        self.stops: list[str] = []
        self.connected: dict | None = None

    def start(self) -> None:
        self.started = True

    def close(self) -> None:
        self.closed = True

    def scan(self) -> list[dict]:
        return [
            {
                "id": "intiface:0",
                "name": "Fake Vibrator",
                "backend": "intiface",
                "kinds": ["vibration", "suction"],
                "battery": 77,
            }
        ]

    def connect(self, device_id: str) -> dict:
        self.connected = {
            "id": device_id,
            "name": "Fake Vibrator",
            "backend": "intiface",
            "kinds": ["vibration", "suction"],
            "battery": 77,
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
            "battery": 77,
            "outputs": {"vibration": 0, "suction": 0},
            "armed": True,
            "last_error": None,
        }

    def arm(self) -> None:
        self.armed += 1

    def set_command(self, kind: str, level: int, duration_ms: int) -> None:
        self.commands.append((kind, level, duration_ms))

    def stop_all(self, reason: str = "system") -> None:
        self.stops.append(reason)

    def status(self) -> dict:
        return {"backend": "intiface", "running": self.started, "ready": self.started, "pid": None}


class M4DeviceTests(unittest.TestCase):
    def test_device_http_endpoints_with_mock_backend(self) -> None:
        app = ChunfengApp(":memory:", scheduler=False)
        srv = LocalServer(app, port=0).start()
        try:
            base = srv.url.rstrip("/")
            with urllib.request.urlopen(base + "/api/device", timeout=3) as r:
                data = json.loads(r.read().decode("utf-8"))
            self.assertEqual(data["backend"], "mock")

            def post(path: str, body: dict):
                req = urllib.request.Request(
                    base + path,
                    data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=3) as r:
                    return json.loads(r.read().decode("utf-8"))

            scan = post("/api/device/scan", {})
            self.assertEqual(scan["devices"][0]["id"], "mock-1")
            off = post("/api/device/disconnect", {})
            self.assertFalse(off["device"]["connected"])
            on = post("/api/device/connect", {"device_id": "mock-1"})
            self.assertTrue(on["device"]["connected"])
        finally:
            srv.stop()
            app.shutdown()

    def test_device_client_spawns_mock_daemon_end_to_end(self) -> None:
        events: list[dict] = []
        lock = threading.Lock()

        def on_event(msg: dict) -> None:
            with lock:
                events.append(msg)

        client = DeviceClient("mock", on_event=on_event, cwd=Path(__file__).resolve().parents[1])
        try:
            client.start()
            devices = client.scan()
            self.assertEqual([d["id"] for d in devices], ["mock-1"])
            state = client.connect("mock-1")
            self.assertTrue(state["connected"])
            self.assertIn("vibration", state["kinds"])
            client.arm()
            client.set_command("vibration", 12, 1500)
            self.assertTrue(
                wait_until(
                    lambda: any(
                        m.get("type") == "device.state"
                        and (m.get("payload") or {}).get("outputs", {}).get("vibration") == 12
                        for m in events
                    )
                ),
                f"没有收到设备输出状态: {events}",
            )
            client.stop_all("button")
            self.assertTrue(
                wait_until(lambda: any(m.get("type") == "stopped" for m in events)),
                f"没有收到 stopped: {events}",
            )
        finally:
            client.close()

    def test_app_forwards_active_effects_to_device_backend(self) -> None:
        fake = FakeDeviceClient()
        app = ChunfengApp(
            ":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: 1000,
            device_backend="intiface",
            device_client=fake,
        )
        try:
            self.assertTrue(fake.started)
            app.update_settings({"age_confirmed": True})
            ok, devices = app.device_scan()
            self.assertTrue(ok)
            self.assertEqual(devices[0]["id"], "intiface:0")
            ok, state = app.device_connect("intiface:0")
            self.assertTrue(ok, state)
            self.assertEqual(app.machine.state, "connected")
            self.assertEqual(app.machine.device_name, "Fake Vibrator")
            self.assertEqual(app.machine.device_kinds, ("vibration", "suction"))
            app.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1"))
            self.assertEqual(app.machine.state, "active")
            app.handle_envelope(envelope("chat.send", {"text": "开始"}, "c1"))
            self.assertTrue(
                wait_until(lambda: bool(fake.commands)),
                "active 后设备意图没有转发给设备后台",
            )
            self.assertGreaterEqual(fake.armed, 1)
            kind, level, duration = fake.commands[0]
            self.assertEqual(kind, "vibration")
            self.assertLessEqual(level, app.machine.caps["max_level"])
            self.assertLessEqual(duration, app.machine.caps["max_command_ms"])
            app.handle_envelope(envelope("stop.request", {"source": "button"}, "stop1"))
            self.assertEqual(app.machine.state, "stopped")
            self.assertIn("button", fake.stops)
        finally:
            app.shutdown()
        self.assertTrue(fake.closed)

    def test_unsolicited_device_state_does_not_complete_pending_request(self) -> None:
        client = DeviceClient("mock")
        waiter = {
            "id": "m4-9",
            "event": threading.Event(),
            "expect": {"device.state"},
            "msg": None,
        }
        client._pending = waiter
        client._deliver(
            {
                "v": 1,
                "type": "device.state",
                "id": "daemon-1",
                "ts": 0,
                "payload": {"connected": True},
            }
        )
        self.assertFalse(waiter["event"].is_set())
        self.assertIs(client._pending, waiter)
        client._deliver(
            {
                "v": 1,
                "type": "device.state",
                "id": "daemon-2",
                "ts": 0,
                "reply_to": "m4-9",
                "payload": {"connected": True},
            }
        )
        self.assertTrue(waiter["event"].is_set())
        self.assertEqual(waiter["msg"]["id"], "daemon-2")

    def test_device_state_disconnected_stops_active_as_device_lost(self) -> None:
        fake = FakeDeviceClient()
        app = ChunfengApp(
            ":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: 1000,
            device_backend="intiface",
            device_client=fake,
        )
        try:
            app.update_settings({"age_confirmed": True})
            ok, state = app.device_connect("intiface:0")
            self.assertTrue(ok, state)
            app.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1"))
            app.handle_envelope(envelope("chat.send", {"text": "开始"}, "c1"))
            self.assertTrue(wait_until(lambda: bool(fake.commands)))
            time.sleep(0.05)
            self.assertEqual(app.machine.state, "active")

            app._on_device_event(
                {
                    "v": 1,
                    "type": "device.state",
                    "id": "daemon-lost-1",
                    "ts": 1001,
                    "payload": {
                        "connected": False,
                        "id": None,
                        "name": None,
                        "kinds": [],
                        "battery": None,
                        "outputs": {},
                        "armed": False,
                        "last_error": "device_not_connected",
                    },
                }
            )
            self.assertEqual(app.machine.state, "stopped")
            self.assertEqual(app.machine.stop["reason"], "device_lost")
            self.assertFalse(app.machine.device_connected)
            self.assertEqual(app.machine.outputs.get("vibration", 0), 0)
            self.assertEqual(app.machine.outputs.get("suction", 0), 0)
            self.assertEqual(app.machine.last_error, "device_not_connected")
        finally:
            app.shutdown()


if __name__ == "__main__":
    unittest.main()
