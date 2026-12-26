"""M4 适配器单测：用可注入的假传输验证 Buttplug 与 DK-PTPRO 的协议帧，不依赖真机。"""
from __future__ import annotations

import unittest
from collections import deque
from typing import Any

from chunfeng_device.adapters import (
    AdapterError,
    DK_ACTION,
    DK_NOTIFY,
    DK_SERVICE,
    DK_TX,
    DkPtproAdapter,
    IntifaceAdapter,
    create_adapter,
)


DEVICE_MESSAGES = {
    "ScalarCmd": [
        {"StepCount": 20, "ActuatorType": "Vibrate"},
        {"StepCount": 20, "ActuatorType": "Suction"},
    ]
}


class FakeIntifaceTransport:
    def __init__(self) -> None:
        self.connected = False
        self.closed = False
        self.sent: list[dict[str, Any]] = []
        self.queue: deque[dict[str, Any]] = deque()
        self.device_available = True

    def connect(self) -> None:
        self.connected = True

    def close(self) -> None:
        self.closed = True
        self.connected = False

    def send_json(self, obj: dict[str, Any]) -> None:
        if not self.connected:
            raise ConnectionError("not connected")
        self.sent.append(obj)
        mid = obj.get("Id")
        mtype = obj.get("MessageType")
        if mtype == "RequestServerInfo":
            self.queue.append({"Id": mid, "MessageType": "ServerInfo", "Message": {"ServerName": "fake"}})
        elif mtype == "RequestDeviceList":
            devices = []
            if self.device_available:
                devices.append(
                    {"DeviceIndex": 0, "Device": {"DeviceName": "Fake Stroker", "DeviceMessages": DEVICE_MESSAGES}}
                )
            self.queue.append({"Id": mid, "MessageType": "DeviceList", "Message": {"Devices": devices}})
        elif mtype == "StartScanning":
            self.queue.append({"Id": mid, "MessageType": "Ok", "Message": {}})
            if self.device_available:
                self.queue.append(
                    {
                        "Id": 0,
                        "MessageType": "DeviceAdded",
                        "DeviceIndex": 0,
                        "Device": {"DeviceName": "Fake Stroker", "DeviceMessages": DEVICE_MESSAGES},
                    }
                )
        elif mtype in ("StopScanning", "ScalarCmd", "VibrateCmd", "StopDeviceCmd"):
            self.queue.append({"Id": mid, "MessageType": "Ok", "Message": {}})

    def recv_json(self, timeout: float | None = None) -> dict[str, Any]:
        if not self.queue:
            raise TimeoutError("no message")
        return self.queue.popleft()


class FakeBleTransport:
    def __init__(self, devices: list[dict[str, Any]] | None = None, services: set[str] | None = None) -> None:
        self.devices = devices if devices is not None else [
            {"address": "AA:BB:CC:DD:EE:01", "name": "DK-PTPRO", "rssi": -40, "service_uuids": []},
            {"address": "AA:BB:CC:DD:EE:02", "name": "Other", "rssi": -50, "service_uuids": []},
            {"address": "AA:BB:CC:DD:EE:03", "name": "Nameless", "rssi": -60, "service_uuids": [DK_SERVICE]},
        ]
        self._services = services if services is not None else {DK_SERVICE, DK_TX, DK_ACTION, DK_NOTIFY}
        self.connected_addr: str | None = None
        self.writes: list[tuple[str, bytes, bool]] = []
        self.callback = None

    def scan(self, timeout: float) -> list[dict[str, Any]]:
        return list(self.devices)

    def connect(self, address: str) -> None:
        self.connected_addr = address

    def disconnect(self) -> None:
        self.connected_addr = None

    def write(self, char_uuid: str, data: bytes, response: bool) -> None:
        if self.connected_addr is None:
            raise OSError("not connected")
        self.writes.append((char_uuid, bytes(data), response))

    def start_notify(self, char_uuid: str, callback: Any) -> None:
        self.callback = callback

    def services(self) -> set[str]:
        return set(self._services) if self.connected_addr else set()


def parse_dk_frame(data: bytes) -> tuple[int, bytes, int]:
    msg_id, start, _, length = data[0], data[1], data[2], data[3]
    payload = data[4 : 4 + length - 1]
    checksum = data[-1]
    return msg_id, payload, checksum


class IntifaceAdapterTests(unittest.TestCase):
    def test_scan_parses_scalar_capabilities(self) -> None:
        transport = FakeIntifaceTransport()
        adapter = IntifaceAdapter(transport=transport, scan_seconds=0.05)
        devices = adapter.scan()
        self.assertEqual(devices[0]["id"], "intiface:0")
        self.assertEqual(devices[0]["name"], "Fake Stroker")
        self.assertEqual(devices[0]["backend"], "intiface")
        self.assertEqual(devices[0]["kinds"], ["vibration", "suction"])
        self.assertTrue(any(m.get("MessageType") == "StartScanning" for m in transport.sent))

    def test_connect_and_scalar_commands(self) -> None:
        transport = FakeIntifaceTransport()
        adapter = IntifaceAdapter(transport=transport, scan_seconds=0.01)
        adapter.scan()
        info = adapter.connect("intiface:0")
        self.assertEqual(info["kinds"], ["vibration", "suction"])
        adapter.apply("vibration", 30, 1000)
        last = transport.sent[-1]
        self.assertEqual(last["MessageType"], "ScalarCmd")
        self.assertEqual(last["DeviceIndex"], 0)
        self.assertEqual(last["Message"]["Scalars"][0]["Scalar"], 0.3)
        self.assertEqual(last["Message"]["Scalars"][0]["ActuatorType"], "Vibrate")
        adapter.apply("suction", 20, 500)
        last = transport.sent[-1]
        self.assertEqual(last["Message"]["Scalars"][0]["Index"], 1)
        self.assertEqual(last["Message"]["Scalars"][0]["Scalar"], 0.2)
        self.assertEqual(adapter.get_outputs(), {"vibration": 30, "suction": 20})
        adapter.zero("vibration")
        self.assertEqual(transport.sent[-1]["MessageType"], "ScalarCmd")
        self.assertEqual(apapter_scalar(transport.sent[-1], 0), 0.0)
        adapter.stop_all()
        self.assertEqual(transport.sent[-1]["MessageType"], "StopDeviceCmd")
        self.assertEqual(adapter.get_outputs(), {"vibration": 0, "suction": 0})
        adapter.close()
        self.assertTrue(transport.closed)

    def test_connection_failure_has_guide(self) -> None:
        class Broken(FakeIntifaceTransport):
            def connect(self) -> None:
                raise OSError("refused")

        adapter = IntifaceAdapter(transport=Broken())
        with self.assertRaises(AdapterError) as ctx:
            adapter.scan()
        self.assertEqual(ctx.exception.code, "device_not_connected")
        self.assertIn("Intiface Central", str(ctx.exception))

    def test_vibrate_cmd_compatibility(self) -> None:
        class Legacy(FakeIntifaceTransport):
            def send_json(self, obj: dict[str, Any]) -> None:
                if obj.get("MessageType") == "RequestDeviceList":
                    self.sent.append(obj)
                    self.queue.append({
                        "Id": obj["Id"], "MessageType": "DeviceList",
                        "Message": {"Devices": [{
                            "DeviceIndex": 0,
                            "Device": {"DeviceName": "Legacy", "DeviceMessages": {"VibrateCmd": [{"StepCount": 10}]}},
                        }]},
                    })
                    return
                super().send_json(obj)

        transport = Legacy()
        adapter = IntifaceAdapter(transport=transport, scan_seconds=0.01)
        devices = adapter.scan()
        self.assertEqual(devices[0]["kinds"], ["vibration"])
        adapter.connect("intiface:0")
        adapter.apply("vibration", 50, 800)
        last = transport.sent[-1]
        self.assertEqual(last["MessageType"], "VibrateCmd")
        self.assertEqual(last["Message"]["Speeds"][0]["Speed"], 0.5)


def apapter_scalar(msg: dict[str, Any], index: int) -> float:
    return msg["Message"]["Scalars"][index]["Scalar"]


class DkPtproAdapterTests(unittest.TestCase):
    def test_scan_filters_protocol_candidate(self) -> None:
        adapter = DkPtproAdapter(transport=FakeBleTransport())
        devices = adapter.scan()
        ids = [d["id"] for d in devices]
        self.assertIn("AA:BB:CC:DD:EE:01", ids)
        self.assertIn("AA:BB:CC:DD:EE:03", ids)
        self.assertNotIn("AA:BB:CC:DD:EE:02", ids)
        self.assertEqual(devices[0]["kinds"], ["vibration", "suction"])

    def test_scan_permission_error_has_actionable_guide(self) -> None:
        class DeniedBle(FakeBleTransport):
            def scan(self, timeout: float) -> list[dict[str, Any]]:
                raise PermissionError("Access is denied")

        adapter = DkPtproAdapter(transport=DeniedBle())
        with self.assertRaises(AdapterError) as ctx:
            adapter.scan()
        self.assertEqual(ctx.exception.code, "unsupported_capability")
        self.assertIn("蓝牙权限", str(ctx.exception))
        self.assertIn("Windows 设置", str(ctx.exception))

    def test_scan_busy_error_mentions_other_programs(self) -> None:
        class BusyBle(FakeBleTransport):
            def scan(self, timeout: float) -> list[dict[str, Any]]:
                raise OSError("adapter busy")

        adapter = DkPtproAdapter(transport=BusyBle())
        with self.assertRaises(AdapterError) as ctx:
            adapter.scan()
        self.assertIn("占用", str(ctx.exception))

    def test_frames_heartbeat_apply_and_stop(self) -> None:
        transport = FakeBleTransport()
        adapter = DkPtproAdapter(transport=transport, heartbeat_seconds=60.0)
        adapter.scan()
        info = adapter.connect("AA:BB:CC:DD:EE:01")
        self.assertEqual(info["backend"], "dk-ptpro")
        self.assertEqual(len(transport.writes), 2)
        for idx, (char, data, response) in enumerate(transport.writes):
            msg_id, payload, checksum = parse_dk_frame(data)
            self.assertEqual(char, DK_TX)
            self.assertTrue(response)
            self.assertEqual(payload, b"\xef\x01")
            self.assertEqual(msg_id, idx + 1)
            self.assertEqual(checksum, (-sum(payload)) & 0xFF)
        adapter.apply("vibration", 20, 1000)
        char, data, response = transport.writes[-1]
        self.assertEqual(char, DK_ACTION)
        self.assertFalse(response)
        msg_id, payload, checksum = parse_dk_frame(data)
        self.assertEqual(payload, bytes((0x07, 0x01, 0x09, 20)))
        self.assertEqual(checksum, (-sum(payload)) & 0xFF)
        adapter.apply("suction", 15, 500)
        _, data, _ = transport.writes[-1]
        self.assertEqual(parse_dk_frame(data)[1], bytes((0x10, 0x01, 0x12, 15)))
        adapter.zero("vibration")
        self.assertEqual(parse_dk_frame(transport.writes[-1][1])[1], bytes((0x07, 0x00, 0x09, 0x00)))
        adapter.stop_all()
        self.assertEqual(
            parse_dk_frame(transport.writes[-1][1])[1],
            bytes((0x07, 0x00, 0x10, 0x00, 0x09, 0x00, 0x12, 0x00)),
        )
        self.assertEqual(adapter.get_outputs(), {"vibration": 0, "suction": 0})
        adapter.close()
        self.assertIsNone(transport.connected_addr)

    def test_protocol_mismatch_rejected(self) -> None:
        transport = FakeBleTransport(services={DK_SERVICE, DK_TX})
        adapter = DkPtproAdapter(transport=transport, heartbeat_seconds=60.0)
        adapter.scan()
        with self.assertRaises(AdapterError) as ctx:
            adapter.connect("AA:BB:CC:DD:EE:01")
        self.assertEqual(ctx.exception.code, "unsupported_capability")
        self.assertIsNone(transport.connected_addr)

    def test_unknown_device_requires_scan(self) -> None:
        adapter = DkPtproAdapter(transport=FakeBleTransport(), heartbeat_seconds=60.0)
        with self.assertRaises(AdapterError) as ctx:
            adapter.connect("no-such")
        self.assertEqual(ctx.exception.code, "device_not_connected")


class FactoryTests(unittest.TestCase):
    def test_factory_creates_lazy_adapters(self) -> None:
        self.assertEqual(create_adapter("mock").backend, "mock")
        self.assertEqual(create_adapter("intiface").backend, "intiface")
        self.assertEqual(create_adapter("dk-ptpro").backend, "dk-ptpro")


if __name__ == "__main__":
    unittest.main()
