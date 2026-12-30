"""M3 事件队列：同时间戳停止优先的契约向量与调度测试。"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from chunfeng_core import EventQueue, SessionMachine
from chunfeng_core.harness import _matches
from chunfeng_core.queue import is_stop_event

DATA = Path(__file__).parent / "data" / "m3-event-queue-vectors.json"


class QueueVectorTest(unittest.TestCase):
    def test_queue_vectors(self) -> None:
        data = json.loads(DATA.read_text(encoding="utf-8"))
        defaults = data["defaults"]
        for case in data["cases"]:
            with self.subTest(case=case["id"]):
                init = case["initial"]
                caps = dict(defaults["caps"])
                caps.update(init.get("caps") or {})
                device = defaults["device"]
                machine = SessionMachine(
                    state=init["state"],
                    device_connected=init["device_connected"],
                    control_owner=init.get("control_owner"),
                    stop_reason=init.get("stop_reason"),
                    stop_at=init.get("stop_at", 0),
                    elapsed_ms=init.get("elapsed_ms", 0),
                    device_id=device["id"],
                    device_name=device["name"],
                    kinds=device["kinds"],
                    caps=caps,
                    now=0,
                    session_id=f"vec-{case['id']}",
                )
                queue = EventQueue(machine)
                for step in case["steps"]:
                    target = machine.now + step["advance_ms"]
                    batch = []
                    for index, item in enumerate(step["events"], start=1):
                        event = item["event"]
                        if event == "message":
                            inner = item["message"]
                            envelope = {
                                "v": 1,
                                "type": inner["type"],
                                "id": f"vec-{case['id']}-{index}",
                                "ts": target,
                                "payload": inner["payload"],
                            }
                            batch.append({"event": event, "data": envelope, "ts": target})
                        elif event == "turn.reply":
                            batch.append({"event": event, "data": item["payload"], "ts": target})
                        else:
                            batch.append({"event": event, "data": None, "ts": target})
                    queue.submit_batch(batch)
                    queue.drain()
                problem = _matches(machine.actual_fields(), case["expect"])
                self.assertIsNone(problem, f"{case['id']}: {problem}")


class QueueOrderTest(unittest.TestCase):
    def test_stop_priority_same_ts(self) -> None:
        machine = SessionMachine(state="connected", device_connected=True)
        queue = EventQueue(machine)
        start = {
            "v": 1,
            "type": "session.start",
            "id": "m1",
            "ts": 10,
            "payload": {"controller": "ai"},
        }
        stop = {
            "v": 1,
            "type": "stop.request",
            "id": "m2",
            "ts": 10,
            "payload": {"source": "button"},
        }
        queue.submit_batch([
            {"event": "message", "data": start, "ts": 10},
            {"event": "message", "data": stop, "ts": 10},
        ])
        processed = queue.drain()
        self.assertEqual([item.data["type"] for item in processed], ["stop.request", "session.start"])
        self.assertEqual(machine.state, "stopped")
        self.assertEqual(machine.stop["reason"], "button")
        self.assertEqual(machine.last_error, "must_resume_first")

    def test_only_explicit_stop_request_is_stop_class(self) -> None:
        for text in ("停下一下", "你好", "别, 我想全射给你", "不要拔", "不要停", "停", "停下，我不行了"):
            self.assertFalse(
                is_stop_event("message", {"type": "chat.send", "payload": {"text": text}}),
                text,
            )
        self.assertTrue(is_stop_event("message", {"type": "stop.request", "payload": {"source": "button"}}))
        self.assertFalse(is_stop_event("message", {"type": "ping", "payload": {}}))

    def test_tick_without_active_output_does_not_count_session_cap(self) -> None:
        machine = SessionMachine(
            state="active",
            device_connected=True,
            control_owner="ai",
            caps={"session_cap_ms": 1000},
            session_id="s1",
            now=0,
        )
        started = machine.session["started_at"]
        queue = EventQueue(machine)
        queue.tick(started + 1000)
        self.assertEqual(machine.state, "active")
        self.assertIsNone(machine.stop)
        self.assertEqual(machine.last_error, None)

    def test_tick_stops_active_device_at_session_cap(self) -> None:
        machine = SessionMachine(
            state="active",
            device_connected=True,
            control_owner="manual",
            caps={"session_cap_ms": 1000},
            session_id="s1",
            now=0,
        )
        queue = EventQueue(machine)
        machine.queue.append({"kind": "vibration", "level": 10, "duration_ms": 1000})
        queue.tick(0)  # 先在 t=0 下发，设备才真正开始输出并进入活跃计时
        queue.tick(1000)
        self.assertEqual(machine.state, "stopped")
        self.assertEqual(machine.stop["reason"], "session_cap")
        self.assertEqual(machine.outputs, {"vibration": 0, "suction": 0})

    def test_tick_dispatches_queued_commands(self) -> None:
        machine = SessionMachine(
            state="active",
            device_connected=True,
            control_owner="manual",
            caps={"max_level": 20, "max_command_ms": 3000, "min_interval_ms": 700},
        )
        queue = EventQueue(machine)
        cmd1 = {
            "v": 1,
            "type": "manual.command",
            "id": "m1",
            "ts": 0,
            "payload": {"kind": "vibration", "level": 10, "duration_ms": 1000},
        }
        cmd2 = {
            "v": 1,
            "type": "manual.command",
            "id": "m2",
            "ts": 0,
            "payload": {"kind": "suction", "level": 5, "duration_ms": 1000},
        }
        queue.submit_batch([
            {"event": "message", "data": cmd1, "ts": 0},
            {"event": "message", "data": cmd2, "ts": 0},
        ])
        queue.drain()
        self.assertEqual(machine.outputs["vibration"], 10)
        self.assertEqual(machine.outputs["suction"], 0)
        self.assertEqual(len(machine.queue), 1)
        queue.tick(700)
        self.assertEqual(machine.outputs["suction"], 5)


if __name__ == "__main__":
    unittest.main()
