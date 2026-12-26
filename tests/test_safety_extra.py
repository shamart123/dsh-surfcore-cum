"""安全/异常/并发边界的补充测试：重复停止幂等、停止后乱序命令、模型异常不夺设备。"""
from __future__ import annotations

import unittest

from chunfeng_core import protocol
from chunfeng_core.machine import SessionMachine
from chunfeng_device.daemon import DeviceDaemon
from chunfeng_device.safety import Limits


class FakeClock:
    def __init__(self) -> None:
        self.t = 0

    def now_ms(self) -> int:
        return self.t

    def advance(self, ms: int) -> None:
        self.t += ms


class DaemonEdgeCase(unittest.TestCase):
    """守护层的并发/乱序边界。"""

    def setUp(self) -> None:
        self.clock = FakeClock()
        self.daemon = DeviceDaemon(
            backend="mock",
            clock=self.clock,
            limits=Limits(max_level=20, max_command_ms=3000, min_interval_ms=700),
            watchdog_ms=2000,
        )
        self._n = 0

    def send(self, type_: str, payload: dict | None = None) -> list[dict]:
        self._n += 1
        return self.daemon.handle(
            {"v": 1, "type": type_, "id": f"c{self._n}", "ts": self.clock.t, "payload": payload or {}}
        )

    def connect_and_arm(self) -> None:
        self.send("hello")
        self.send("scan")
        self.send("connect", {"device_id": "mock-1"})
        self.send("heartbeat")
        self.send("arm")

    def test_double_stop_all_is_idempotent(self) -> None:
        self.connect_and_arm()
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 1000})
        first = self.send("stop_all", {"reason": "button"})
        second = self.send("stop_all", {"reason": "button"})
        self.assertEqual(first[0]["payload"]["reason"], "button")
        self.assertEqual(second[0]["payload"]["reason"], "button")
        for messages in (first, second):
            self.assertEqual(messages[-1]["payload"]["outputs"]["vibration"], 0)
        self.assertEqual(self.daemon.adapter.get_outputs()["vibration"], 0)

    def test_set_after_stop_without_rearm_is_rejected(self) -> None:
        self.connect_and_arm()
        self.send("set", {"kind": "vibration", "level": 10, "duration_ms": 1000})
        self.send("stop_all", {"reason": "button"})
        stale = self.send("set", {"kind": "vibration", "level": 5, "duration_ms": 500})
        self.assertEqual(stale[0]["type"], "error")
        self.assertEqual(stale[0]["payload"]["code"], "not_armed")
        self.assertEqual(self.daemon.adapter.get_outputs()["vibration"], 0)


class MachineEdgeCase(unittest.TestCase):
    """核心状态机：模型异常/停止后，设备仍由状态机决定，不被动摇。"""

    def make_active(self) -> SessionMachine:
        return SessionMachine(
            state="active",
            device_connected=True,
            control_owner="ai",
            kinds=("vibration", "suction"),
            caps={"max_level": 20, "max_command_ms": 3000, "min_interval_ms": 0},
        )

    def test_model_turn_without_intents_does_not_change_outputs(self) -> None:
        machine = self.make_active()
        machine.apply_ai_intents([{"kind": "vibration", "level": 8, "duration_ms": 2000}])
        self.assertEqual(machine.outputs["vibration"], 8)
        ok, _ = protocol.validate_model_output(
            {"reply": "没事", "device_intents": [], "voice_cue": None}
        )
        self.assertTrue(ok)
        machine.handle_event("turn.reply", {
            "reply": "没事", "device_intents": [], "voice_cue": None,
        })
        self.assertEqual(machine.state, "active")
        self.assertEqual(machine.outputs["vibration"], 8)

    def test_invalid_model_output_does_not_stop_or_zero_device(self) -> None:
        machine = self.make_active()
        machine.apply_ai_intents([{"kind": "vibration", "level": 8, "duration_ms": 2000}])
        machine.handle_event("turn.reply", {"reply": "x"})  # 缺 device_intents，格式不合格
        self.assertEqual(machine.state, "active")
        self.assertEqual(machine.outputs["vibration"], 8)
        self.assertEqual(machine.last_error, "invalid_model_output")

    def test_ai_intents_after_stop_are_ignored(self) -> None:
        machine = self.make_active()
        machine.apply_ai_intents([{"kind": "vibration", "level": 8, "duration_ms": 2000}])
        machine.handle_event("stop.system")
        self.assertEqual(machine.state, "stopped")
        self.assertEqual(machine.outputs["vibration"], 0)
        applied = machine.apply_ai_intents([{"kind": "vibration", "level": 9, "duration_ms": 2000}])
        self.assertFalse(applied)
        self.assertEqual(machine.outputs["vibration"], 0)


if __name__ == "__main__":
    unittest.main()
