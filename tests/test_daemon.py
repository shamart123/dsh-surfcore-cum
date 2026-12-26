import time
import unittest

from chunfeng_device.adapters import DkPtproAdapter, IntifaceAdapter
from chunfeng_device.daemon import DeviceDaemon
from chunfeng_device.protocol import make_envelope
from chunfeng_device.safety import Limits
from test_adapters import FakeBleTransport, FakeIntifaceTransport


class FakeClock:
    def __init__(self):
        self.t = 0

    def now_ms(self):
        return self.t

    def advance(self, ms):
        self.t += ms


class DaemonTestCase(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.daemon = DeviceDaemon(
            backend="mock",
            clock=self.clock,
            limits=Limits(max_level=20, max_command_ms=3000, min_interval_ms=700),
            watchdog_ms=2000,
        )
        self._n = 0

    def send(self, type_, payload=None):
        self._n += 1
        return self.daemon.handle(
            {
                "v": 1,
                "type": type_,
                "id": f"c{self._n}",
                "ts": self.clock.t,
                "payload": payload or {},
            }
        )

    def hello(self):
        return self.send("hello")[0]

    def connect(self):
        self.send("hello")
        self.send("scan")
        return self.send("connect", {"device_id": "mock-1"})[0]

    def arm(self):
        self.send("heartbeat")
        return self.send("arm")[0]


class TestDaemon(DaemonTestCase):
    def test_handshake_required_and_ready(self):
        messages = self.send("set", {"kind": "vibration", "level": 1, "duration_ms": 100})
        self.assertEqual(messages[0]["type"], "error")
        self.assertEqual(messages[0]["payload"]["code"], "invalid_command")
        ready = self.hello()
        self.assertEqual(ready["type"], "ready")
        self.assertEqual(ready["payload"]["protocol"], 1)
        self.assertEqual(ready["payload"]["backend"], "mock")
        self.assertEqual(ready["payload"]["watchdog_ms"], 2000)
        self.assertEqual(
            ready["payload"]["limits"],
            {"max_level": 20, "max_command_ms": 3000, "min_interval_ms": 700},
        )
        again = self.send("hello")
        self.assertEqual(again[0]["payload"]["code"], "invalid_command")

    def test_scan_connect_arm_and_set(self):
        self.send("hello")
        listing = self.send("scan")[0]
        self.assertEqual(listing["type"], "device.list")
        self.assertEqual(listing["payload"]["devices"][0]["id"], "mock-1")
        state = self.send("connect", {"device_id": "mock-1"})[0]
        self.assertEqual(state["type"], "device.state")
        self.assertTrue(state["payload"]["connected"])
        self.assertEqual(state["payload"]["outputs"], {"vibration": 0, "suction": 0})
        self.assertFalse(state["payload"]["armed"])

        before_arm = self.send("set", {"kind": "vibration", "level": 5, "duration_ms": 500})
        self.assertEqual(before_arm[0]["payload"]["code"], "not_armed")

        arm_state = self.arm()
        self.assertEqual(arm_state["type"], "device.state")
        self.assertTrue(arm_state["payload"]["armed"])

        messages = self.send("set", {"kind": "vibration", "level": 99, "duration_ms": 5000})
        self.assertEqual([m["type"] for m in messages], ["command.result", "device.state"])
        self.assertEqual(
            messages[0]["payload"]["applied"],
            {"kind": "vibration", "level": 20, "duration_ms": 3000},
        )
        self.assertEqual(messages[1]["payload"]["outputs"]["vibration"], 20)
        self.assertTrue(messages[1]["payload"]["armed"])
        self.assertEqual(self.daemon.adapter.get_outputs()["vibration"], 20)

        # 同一时刻再发一条：守护也按 min_interval_ms 拒绝
        too_fast = self.send("set", {"kind": "suction", "level": 5, "duration_ms": 500})
        self.assertEqual(too_fast[0]["type"], "error")
        self.assertEqual(too_fast[0]["payload"]["code"], "invalid_command")
        self.clock.advance(700)
        ok = self.send("set", {"kind": "suction", "level": 5, "duration_ms": 500})
        self.assertEqual(ok[0]["payload"]["applied"]["kind"], "suction")
        self.assertEqual(ok[1]["payload"]["outputs"]["suction"], 5)
        self.assertEqual(ok[1]["payload"]["outputs"]["vibration"], 20)

    def test_zero_level_is_applied_to_adapter(self):
        self.connect()
        self.arm()
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 1000})
        self.clock.advance(700)
        messages = self.send("set", {"kind": "vibration", "level": 0, "duration_ms": 500})
        self.assertEqual(messages[0]["payload"]["applied"]["level"], 0)
        self.assertEqual(self.daemon.adapter.get_outputs()["vibration"], 0)
        self.assertIn(("apply", "vibration", 0, 500), self.daemon.adapter.calls)

    def test_command_expiry_emits_state_and_zeroes_adapter(self):
        self.connect()
        self.arm()
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 1000})
        self.clock.advance(999)
        self.assertEqual(self.daemon.tick(), [])
        self.clock.advance(1)
        messages = self.daemon.tick()
        self.assertEqual([m["type"] for m in messages], ["device.state"])
        self.assertEqual(messages[0]["payload"]["outputs"]["vibration"], 0)
        self.assertTrue(messages[0]["payload"]["armed"])
        self.assertEqual(self.daemon.adapter.get_outputs()["vibration"], 0)
        self.assertIn(("zero", "vibration"), self.daemon.adapter.calls)

    def test_expiry_with_ongoing_heartbeats_still_zeroes_device(self):
        # 复审 P0-1：租约还活着时，命令到期也必须真实归零。
        self.connect()
        self.arm()
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 3000})
        self.clock.advance(1500)
        self.send("heartbeat")
        self.clock.advance(1500)
        messages = self.daemon.tick()
        self.assertEqual([m["type"] for m in messages], ["device.state"])
        self.assertEqual(self.daemon.adapter.get_outputs()["vibration"], 0)
        self.assertIn(("zero", "vibration"), self.daemon.adapter.calls)
        self.assertTrue(messages[0]["payload"]["armed"])
        self.assertEqual(messages[0]["payload"]["outputs"]["vibration"], 0)

    def test_late_heartbeat_cannot_bypass_watchdog(self):
        # 复审 P0-2：不先 tick，直接 handle 一个已到期后的心跳，仍须先 watchdog。
        self.connect()
        self.arm()
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 3000})
        self.clock.advance(2500)
        messages = self.send("heartbeat")
        self.assertEqual([m["type"] for m in messages], ["stopped", "device.state"])
        self.assertEqual(messages[0]["payload"], {"reason": "watchdog", "at": 2500})
        self.assertFalse(messages[1]["payload"]["armed"])
        self.assertEqual(messages[1]["payload"]["last_error"], "watchdog")
        self.assertEqual(self.daemon.adapter.get_outputs()["vibration"], 0)
        self.assertIn(("stop_all",), self.daemon.adapter.calls)

    def test_late_set_zeroes_adapter_and_returns_lease_expired(self):
        self.connect()
        self.arm()
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 3000})
        self.clock.advance(2500)
        messages = self.send("set", {"kind": "suction", "level": 5, "duration_ms": 500})
        self.assertEqual([m["type"] for m in messages], ["stopped", "device.state", "error"])
        self.assertEqual(messages[2]["payload"]["code"], "lease_expired")
        self.assertEqual(self.daemon.adapter.get_outputs()["vibration"], 0)
        self.assertEqual(self.daemon.adapter.get_outputs()["suction"], 0)

    def test_stop_all_button_and_disconnect(self):
        self.connect()
        self.arm()
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 1000})
        messages = self.send("stop_all", {"reason": "button"})
        self.assertEqual([m["type"] for m in messages], ["stopped", "device.state"])
        self.assertEqual(messages[0]["payload"], {"reason": "button", "at": 0})
        self.assertEqual(messages[1]["payload"]["outputs"]["vibration"], 0)
        self.assertFalse(messages[1]["payload"]["armed"])
        self.assertEqual(self.daemon.adapter.get_outputs()["vibration"], 0)

        self.send("heartbeat")
        self.send("arm")
        disconnected = self.send("disconnect")[0]
        self.assertEqual(disconnected["type"], "device.state")
        self.assertFalse(disconnected["payload"]["connected"])
        self.assertIsNone(disconnected["payload"]["id"])
        self.assertFalse(disconnected["payload"]["armed"])
        self.assertEqual(disconnected["payload"]["outputs"], {})

    def test_disconnect_adapter_error_still_clears_logical_state(self):
        self.connect()
        self.arm()
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 3000})

        def boom():
            raise RuntimeError("adapter disconnect failed")

        self.daemon.adapter.disconnect = boom
        messages = self.send("disconnect")
        self.assertEqual([m["type"] for m in messages], ["error", "device.state"])
        self.assertEqual(messages[0]["payload"]["code"], "internal_error")
        self.assertFalse(messages[1]["payload"]["connected"])
        self.assertFalse(messages[1]["payload"]["armed"])
        self.assertIsNone(self.daemon.connected_device)
        self.assertEqual(self.daemon.governor.deadlines, {})

    def test_rental_does_not_carry_across_disconnect(self):
        self.connect()
        self.arm()
        self.clock.advance(1000)
        self.send("disconnect")
        state = self.send("connect", {"device_id": "mock-1"})[0]
        self.assertEqual(state["type"], "device.state")
        failed = self.send("arm")[0]
        self.assertEqual(failed["payload"]["code"], "not_armed")

    def test_watchdog_emits_stop_and_requires_new_heartbeat(self):
        self.connect()
        self.arm()
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 3000})
        self.clock.advance(1999)
        self.assertEqual(self.daemon.tick(), [])
        self.clock.advance(1)
        messages = self.daemon.tick()
        self.assertEqual([m["type"] for m in messages], ["stopped", "device.state"])
        self.assertEqual(messages[0]["payload"], {"reason": "watchdog", "at": 2000})
        self.assertEqual(messages[1]["payload"]["outputs"]["vibration"], 0)
        self.assertFalse(messages[1]["payload"]["armed"])
        self.assertEqual(messages[1]["payload"]["last_error"], "watchdog")
        self.assertEqual(self.daemon.adapter.get_outputs()["vibration"], 0)
        failed = self.send("arm")[0]
        self.assertEqual(failed["payload"]["code"], "lease_expired")
        self.send("heartbeat")
        self.assertEqual(self.send("arm")[0]["type"], "device.state")

    def test_shutdown_and_invalid_messages(self):
        self.connect()
        messages = self.send("shutdown")
        self.assertEqual([m["type"] for m in messages], ["stopped", "device.state"])
        self.assertEqual(messages[0]["payload"]["reason"], "shutdown")
        self.assertFalse(self.daemon.running)
        self.assertIn(("close",), self.daemon.adapter.calls)
        # 收工后守护不再处理消息
        self.assertEqual(self.daemon.handle({"bad": "message"}), [])

    def test_payload_and_envelope_strictness(self):
        # 首条 hello 的 payload 必须为空对象
        bad_hello = self.send("hello", {"extra": 1})[0]
        self.assertEqual(bad_hello["type"], "error")
        self.assertEqual(bad_hello["payload"]["code"], "invalid_command")
        self.assertFalse(self.daemon.ready_sent)
        self.assertEqual(self.hello()["type"], "ready")

        # 心跳/扫描/停止的 payload 也按 schema 严格校验
        self.assertEqual(
            self.send("heartbeat", {"extra": 1})[0]["payload"]["code"],
            "invalid_command",
        )
        self.assertEqual(
            self.send("scan", {"duration_ms": 50})[0]["payload"]["code"],
            "invalid_command",
        )
        self.assertEqual(self.send("scan", {"duration_ms": 100})[0]["type"], "device.list")
        self.assertEqual(
            self.send("stop_all", {"reason": "button", "extra": 1})[0]["payload"]["code"],
            "invalid_command",
        )
        self.assertEqual(
            self.send("stop_all", {"reason": "not_a_reason"})[0]["payload"]["code"],
            "invalid_command",
        )

        self.send("connect", {"device_id": "mock-1"})
        self.arm()
        for payload in (
            {"kind": "vibration", "level": 1, "duration_ms": 600001},
            {"kind": "vibration", "level": 1, "duration_ms": 100, "extra": 1},
            {"kind": "vibration", "level": 1.5, "duration_ms": 100},
        ):
            messages = self.send("set", payload)
            self.assertEqual(messages[0]["type"], "error")
            self.assertEqual(messages[0]["payload"]["code"], "invalid_command")

        # 非法 id 超长时，错误回复不能回显超长 reply_to
        long_id = "c" * 65
        response = self.daemon.handle(
            {
                "v": 1,
                "type": "heartbeat",
                "id": long_id,
                "ts": 0,
                "payload": {},
            }
        )[0]
        self.assertEqual(response["payload"]["code"], "invalid_command")
        self.assertNotIn("reply_to", response)

        with self.assertRaises(ValueError):
            make_envelope("ready", {}, "x" * 65, 0)

    def test_v_true_is_not_accepted_as_integer_one(self):
        response = self.daemon.handle(
            {
                "v": True,
                "type": "hello",
                "id": "c1",
                "ts": 0,
                "payload": {},
            }
        )[0]
        self.assertEqual(response["type"], "error")
        self.assertEqual(response["payload"]["code"], "invalid_command")

    def test_intiface_device_removed_is_reported_as_disconnected(self):
        adapter = IntifaceAdapter(transport=FakeIntifaceTransport(), scan_seconds=0.01)
        self.daemon.adapter = adapter
        self.send("hello")
        self.send("scan")
        state = self.send("connect", {"device_id": "intiface:0"})[0]
        self.assertTrue(state["payload"]["connected"])
        self.send("heartbeat")
        self.send("arm")
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 1000})

        adapter._handle_event({"MessageType": "DeviceRemoved", "DeviceIndex": 0})
        self.assertFalse(adapter.is_alive())
        messages = self.daemon.tick()
        types = [m["type"] for m in messages]
        self.assertIn("device.state", types)
        final = [m for m in messages if m["type"] == "device.state"][-1]["payload"]
        self.assertFalse(final["connected"])
        self.assertEqual(final["outputs"], {})
        self.assertFalse(final["armed"])
        self.assertEqual(final["last_error"], "device_not_connected")
        self.assertIsNone(self.daemon.connected_device)
        self.assertFalse(self.daemon.governor.armed)

    def test_dk_heartbeat_failure_is_reported_as_disconnected(self):
        transport = FakeBleTransport()
        adapter = DkPtproAdapter(transport=transport, heartbeat_seconds=0.05)
        self.daemon.adapter = adapter
        self.send("hello")
        self.send("scan")
        self.assertTrue(
            self.send("connect", {"device_id": "AA:BB:CC:DD:EE:01"})[0]["payload"]["connected"]
        )
        self.send("heartbeat")
        self.send("arm")
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 2000})

        def fail_write(*args, **kwargs):
            raise OSError("BLE link down")

        transport.write = fail_write
        deadline = time.monotonic() + 1.5
        while adapter.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(adapter.is_alive())
        messages = self.daemon.tick()
        final = [m for m in messages if m["type"] == "device.state"][-1]["payload"]
        self.assertFalse(final["connected"])
        self.assertEqual(final["outputs"], {})
        self.assertFalse(final["armed"])
        self.assertEqual(final["last_error"], "device_not_connected")
        self.assertIsNone(self.daemon.connected_device)
        self.assertFalse(self.daemon.governor.armed)

    def test_stop_all_failure_is_not_reported_as_success(self):
        self.connect()
        self.arm()
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 1000})

        def fail_stop():
            raise RuntimeError("stop stuck")

        self.daemon.adapter.stop_all = fail_stop
        messages = self.send("stop_all", {"reason": "button"})
        self.assertEqual([m["type"] for m in messages], ["error", "device.state"])
        self.assertEqual(messages[0]["payload"]["code"], "internal_error")
        state = messages[1]["payload"]
        self.assertFalse(state["connected"])
        self.assertEqual(state["outputs"], {})
        self.assertFalse(state["armed"])
        self.assertEqual(state["last_error"], "internal_error")
        self.assertIsNone(self.daemon.connected_device)
        self.assertEqual(self.daemon.adapter.get_outputs(), {})

    def test_zero_failure_disconnects_and_reports_error(self):
        self.connect()
        self.arm()
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 1000})

        def fail_zero(kind):
            raise RuntimeError("zero stuck")

        self.daemon.adapter.zero = fail_zero
        self.clock.advance(1000)
        messages = self.daemon.tick()
        self.assertEqual([m["type"] for m in messages], ["error", "device.state"])
        state = messages[1]["payload"]
        self.assertFalse(state["connected"])
        self.assertEqual(state["outputs"], {})
        self.assertFalse(state["armed"])
        self.assertEqual(state["last_error"], "internal_error")
        self.assertIsNone(self.daemon.connected_device)
        self.assertFalse(self.daemon.governor.armed)
        self.assertEqual(self.daemon.adapter.get_outputs(), {})

    def test_apply_failure_reports_error_and_stops_arming(self):
        self.connect()
        self.arm()

        def fail_apply(kind, level, duration_ms):
            raise RuntimeError("write stuck")

        self.daemon.adapter.apply = fail_apply
        messages = self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 1000})
        self.assertEqual([m["type"] for m in messages], ["error", "device.state"])
        self.assertEqual(messages[0]["payload"]["code"], "internal_error")
        state = messages[1]["payload"]
        self.assertTrue(state["connected"])
        self.assertFalse(state["armed"])
        self.assertEqual(state["outputs"]["vibration"], 0)
        self.assertEqual(state["last_error"], "internal_error")


if __name__ == "__main__":
    unittest.main()
