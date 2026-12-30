import json
import unittest
from pathlib import Path

from chunfeng_core.machine import SessionMachine
from schema_validator import validate

PROTOCOL_SCHEMA = json.loads(
    (Path(__file__).parent / "data" / "protocol.schema.json").read_text(encoding="utf-8")
)


def active(owner="ai", **kwargs):
    return SessionMachine(
        state="active",
        control_owner=owner,
        device_connected=True,
        kinds=("vibration", "suction"),
        **kwargs,
    )


def send(machine, type_, payload, *, msg_id="c1"):
    machine.handle_event(
        "message",
        {"v": 1, "type": type_, "id": msg_id, "ts": machine.now, "payload": payload},
    )


def chat(machine, text):
    send(machine, "chat.send", {"text": text})


def reply(machine, intents, text="好"):
    machine.handle_event("turn.reply", {"reply": text, "device_intents": intents})


class TestMachineEdges(unittest.TestCase):
    def test_chat_text_never_stops_by_keyword(self):
        m = active()
        for text in ("停", "  停  ", "不要这样", "别, 我想全射给你", "不要停"):
            chat(m, text)
            self.assertEqual(m.state, "active", text)
        self.assertEqual(m.model_calls, 5)
        self.assertEqual(m.audit, [])
        self.assertIsNone(m.last_error)

    def test_model_stop_device_field_is_rejected_and_does_not_stop(self):
        m = active()
        chat(m, "停")
        m.handle_event("turn.reply", {
            "reply": "好，我停下。",
            "device_intents": [{"kind": "vibration", "level": 10, "duration_ms": 500}],
            "stop_device": True,
        })
        self.assertEqual(m.state, "active")
        self.assertIsNone(m.stop)
        self.assertEqual(m.model_calls, 1)
        self.assertEqual(m.outputs, {"vibration": 0, "suction": 0})
        self.assertEqual(m.audit, [])
        self.assertEqual(m.last_error, "invalid_model_output")
        self.assertFalse(any(e["type"] == "set" for e in m.effects))

    def test_ui_disconnect_does_not_stop_and_session_cap_event_stops_once(self):
        m = active()
        m.handle_event("ui.disconnected")
        self.assertEqual(m.state, "active")
        self.assertIsNone(m.stop)
        m.handle_event("timer.session_cap")
        self.assertEqual(m.state, "stopped")
        self.assertEqual(m.stop["reason"], "session_cap")
        self.assertTrue(m.stop["manual_resume_required"])
        self.assertEqual(m.outputs, {"vibration": 0, "suction": 0})
        # 已停后再收到旧到点事件不重复停止、不覆盖原因
        m.handle_event("timer.session_cap")
        self.assertEqual(m.stop["reason"], "session_cap")
        self.assertEqual(sum(1 for a in m.audit if a["reason"] == "session_cap"), 1)
        m.handle_event("stop.hotkey")
        self.assertEqual(m.state, "stopped")

    def test_session_cap_counts_active_output_time_only(self):
        m = active(caps={"session_cap_ms": 5000})
        m._tick()
        m.now += 5000
        m._tick()
        self.assertEqual(m.state, "active")
        self.assertEqual(m.elapsed_ms, 0)
        m.queue.clear()
        m.queue.append({
            "kind": "vibration",
            "level": 10,
            "duration_ms": 3000,
        })
        m._tick()  # 在 t=0 下发，设备开始输出
        m.now += 1000
        m._tick()
        self.assertEqual(m.state, "active")
        self.assertGreater(m.elapsed_ms, 0)
        self.assertLess(m.elapsed_ms, 3000)
        m.now += 3000
        m._tick()
        self.assertLessEqual(m.elapsed_ms, 5000)

    def test_session_cap_auto_stop_blocks_ai_and_manual_until_resume(self):
        m = active(caps={"session_cap_ms": 5000})
        m.queue.clear()
        m.queue.append({"kind": "vibration", "level": 10, "duration_ms": 5000})
        m._tick()
        m.now = 5000
        m._tick()
        self.assertEqual(m.state, "stopped")
        self.assertEqual(m.stop["reason"], "session_cap")
        m.handle_event("stop.request", {"source": "button"})
        self.assertEqual(m.stop["reason"], "session_cap")
        m.handle_event("message", {
            "v": 1, "type": "session.start", "id": "s2", "ts": m.now,
            "payload": {"controller": "ai"},
        })
        self.assertEqual(m.state, "stopped")
        self.assertEqual(m.last_error, "must_resume_first")

    def test_session_timer_resets_after_idle_gap(self):
        m = active(caps={"session_cap_ms": 10000})
        m.queue.clear()
        m.queue.append({"kind": "vibration", "level": 10, "duration_ms": 1000})
        m._tick()
        m.now += 1000
        m._tick()
        self.assertGreater(m.elapsed_ms, 0)
        m.now += 130_000
        m._tick()
        self.assertEqual(m.elapsed_ms, 0)

    def test_invalid_model_output_discards_whole_turn(self):
        m = active()
        chat(m, "来")
        m.handle_event("turn.reply", {
            "reply": "好",
            "device_intents": [{"kind": "vibration", "level": 10, "duration_ms": 500}],
            "extra": 1,
        })
        self.assertEqual(m.last_error, "invalid_model_output")
        self.assertIsNone(m.last_command)
        self.assertEqual(m.outputs, {"vibration": 0, "suction": 0})
        self.assertFalse(any(msg["type"] == "message" for msg in m.outbox))

    def test_first_supported_intent_immediate_after_unsupported(self):
        m = active()
        reply(m, [
            {"kind": "rotation", "level": 10, "duration_ms": 500},
            {"kind": "vibration", "level": 10, "duration_ms": 500},
        ])
        self.assertEqual(m.last_error, "unsupported_capability")
        self.assertEqual(m.outputs["vibration"], 10)
        self.assertEqual(m.last_command, {"kind": "vibration", "level": 10, "duration_ms": 500})
        self.assertTrue(len(m.queue) == 0)

    def test_valid_turn_reply_under_manual_ignores_intents_but_keeps_reply(self):
        m = active("manual")
        reply(m, [{"kind": "vibration", "level": 10, "duration_ms": 500}])
        self.assertIsNone(m.last_error)
        self.assertIsNone(m.last_command)
        self.assertEqual(m.ignored_intents, 1)
        self.assertTrue(any(msg["type"] == "message" and msg["payload"]["text"] == "好" for msg in m.outbox))

    def test_manual_command_unsupported_kind(self):
        m = active("manual")
        send(m, "manual.command", {"kind": "rotation", "level": 10, "duration_ms": 500})
        self.assertEqual(m.last_error, "unsupported_capability")
        self.assertIsNone(m.last_command)

    def test_manual_command_when_not_manual_or_not_active(self):
        m = active("ai")
        send(m, "manual.command", {"kind": "vibration", "level": 10, "duration_ms": 500})
        self.assertEqual(m.last_error, "not_manual_control")
        m2 = SessionMachine(state="connected", device_connected=True)
        send(m2, "manual.command", {"kind": "vibration", "level": 10, "duration_ms": 500})
        self.assertEqual(m2.last_error, "not_manual_control")

    def test_boolean_envelope_version_rejected(self):
        m = active()
        m.handle_event("message", {
            "v": True,
            "type": "chat.send",
            "id": "c1",
            "ts": 0,
            "payload": {"text": "你好"},
        })
        self.assertEqual(m.state, "active")
        self.assertEqual(m.last_error, "internal_error")

    def test_extra_payload_field_rejected(self):
        m = active()
        send(m, "chat.send", {"text": "你好", "extra": True})
        self.assertEqual(m.last_error, "internal_error")
        self.assertEqual(m.model_calls, 0)

    def test_two_kinds_overlap_and_expire_independently(self):
        m = active()
        reply(m, [
            {"kind": "vibration", "level": 10, "duration_ms": 1000},
            {"kind": "suction", "level": 12, "duration_ms": 1000},
        ])
        self.assertEqual(m.outputs, {"vibration": 10, "suction": 0})
        m.advance(700)
        m.handle_event("timer.tick")
        self.assertEqual(m.outputs, {"vibration": 10, "suction": 12})
        m.advance(300)
        m.handle_event("timer.tick")
        self.assertEqual(m.outputs, {"vibration": 0, "suction": 12})
        m.advance(700)
        m.handle_event("timer.tick")
        self.assertEqual(m.outputs, {"vibration": 0, "suction": 0})

    def test_control_set_same_owner_is_noop_keeps_queue(self):
        m = active("ai")
        reply(m, [
            {"kind": "vibration", "level": 10, "duration_ms": 1000},
            {"kind": "vibration", "level": 15, "duration_ms": 1000},
        ])
        self.assertEqual(len(m.queue), 1)
        send(m, "control.set", {"owner": "ai"})
        self.assertEqual(len(m.queue), 1)
        m.advance(700)
        m.handle_event("timer.tick")
        self.assertEqual(m.outputs["vibration"], 15)
        self.assertEqual(len(m.queue), 0)

    def test_cooldown_initial_can_have_device_offline_but_active_cannot(self):
        m = SessionMachine(state="cooldown", device_connected=False, caps={"cooldown_ms": 60000})
        self.assertEqual(m.state, "cooldown")
        send(m, "session.resume", {})
        self.assertEqual(m.last_error, "device_not_connected")
        with self.assertRaises(ValueError):
            SessionMachine(state="active", control_owner="ai", device_connected=False)

    def test_stop_clears_queue_and_outputs_and_keeps_chat_available(self):
        m = active()
        reply(m, [
            {"kind": "vibration", "level": 10, "duration_ms": 3000},
            {"kind": "suction", "level": 12, "duration_ms": 3000},
        ])
        self.assertEqual(len(m.queue), 1)
        m.advance(100)
        send(m, "stop.request", {"source": "button"})
        self.assertEqual(m.state, "stopped")
        self.assertEqual(m.stop, {"reason": "button", "at": 100, "manual_resume_required": True})
        self.assertEqual(len(m.queue), 0)
        self.assertEqual(m.outputs, {"vibration": 0, "suction": 0})
        self.assertEqual(m.audit, [{"reason": "button", "at": 100}])
        chat(m, "你好")
        self.assertEqual(m.model_calls, 1)
        self.assertEqual(m.state, "stopped")

    def test_outbound_messages_and_snapshots_match_protocol_schema(self):
        m = SessionMachine(state="idle", device_connected=False)
        m.handle_event("device.connected")
        m.handle_event("message", {"v": 1, "type": "ping", "id": "p1", "ts": m.now, "payload": {}})
        send(m, "session.start", {"controller": "ai"}, msg_id="c1")
        chat(m, "来")
        reply(m, [{"kind": "vibration", "level": 50, "duration_ms": 10000}])
        send(m, "stop.request", {"source": "button"}, msg_id="c2")
        for msg in m.outbox:
            self.assertEqual(validate(msg, PROTOCOL_SCHEMA), [], msg)

    def test_state_snapshot_goes_out_only_through_outbox(self):
        m = SessionMachine(state="idle", device_connected=False)
        m.handle_event("message", {"v": 1, "type": "ping", "id": "p0", "ts": 0, "payload": {}})
        self.assertEqual([x["type"] for x in m.outbox], ["pong"])  # 状态没变，不发快照
        m.handle_event("device.connected")
        snaps = [x for x in m.outbox if x["type"] == "state.snapshot"]
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["payload"], m.snapshot())
        self.assertEqual(snaps[0]["payload"]["state"], "connected")
        m.handle_event("device.connected")  # 无变化，不重复广播
        self.assertEqual(len([x for x in m.outbox if x["type"] == "state.snapshot"]), 1)
        send(m, "stop.request", {"source": "button"})
        snaps = [x for x in m.outbox if x["type"] == "state.snapshot"]
        self.assertEqual(len(snaps), 2)
        self.assertEqual(snaps[-1]["payload"]["state"], "stopped")
        for msg in m.outbox:
            self.assertEqual(validate(msg, PROTOCOL_SCHEMA), [], msg)

    def test_cooldown_end_while_device_offline_stops_with_device_lost(self):
        m = SessionMachine(state="cooldown", device_connected=False, caps={"cooldown_ms": 60000})
        m.advance(60000)
        m.handle_event("timer.cooldown_end")
        self.assertEqual(m.state, "stopped")
        self.assertEqual(m.stop, {"reason": "device_lost", "at": 60000, "manual_resume_required": True})
        self.assertEqual(m.audit, [{"reason": "device_lost", "at": 60000}])
        self.assertFalse(any(x["type"] == "state.snapshot" and x["payload"]["state"] == "connected" for x in m.outbox))

    def test_cooldown_end_after_device_reconnects_goes_connected(self):
        m = SessionMachine(state="cooldown", device_connected=False, caps={"cooldown_ms": 60000})
        m.handle_event("device.connected")
        self.assertEqual(m.state, "cooldown")
        self.assertTrue(m.device_connected)
        m.advance(60000)
        m.handle_event("timer.cooldown_end")
        self.assertEqual(m.state, "connected")
        self.assertIsNone(m.stop)

    def test_adult_chat_has_no_extra_censorship_signals(self):
        # 状态机只做状态/安全结构，不对对话文本做内容分类或量化
        m = active()
        chat(m, "随便说点成人向的话，只验证它照常进模型")
        self.assertEqual(m.state, "active")
        self.assertEqual(m.model_calls, 1)
        self.assertIsNone(m.last_error)


if __name__ == "__main__":
    unittest.main()
