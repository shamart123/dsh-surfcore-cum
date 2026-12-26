"""沉默后续句（最小版）的行为测试。"""
from __future__ import annotations

import time
import unittest

from chunfeng_m5.app import ChunfengApp


def env(mtype: str, payload: dict, mid: str, ts: int) -> dict:
    return {"v": 1, "type": mtype, "id": mid, "ts": ts, "payload": payload}


def wait_until(fn, timeout: float = 3.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.02)
    return bool(fn())


class ScriptedBrain:
    def __init__(self, followup_reply: str = " 我还是想再说一句。") -> None:
        self.followup_reply = followup_reply
        self.calls: list[dict] = []

    def describe(self) -> dict:
        return {
            "provider_id": "test:scripted",
            "display_name": "测试",
            "source": "builtin",
            "available": True,
            "detail": "",
        }

    def turn(self, request: dict) -> dict:
        self.calls.append(request)
        if request.get("turn_kind") == "followup":
            return {
                "reply": self.followup_reply,
                "device_intents": [
                    {"kind": "vibration", "level": 10, "duration_ms": 1000}
                ],
            }
        return {"reply": "回:" + str(request.get("user_text")), "device_intents": []}


class FollowupTests(unittest.TestCase):
    def make_app(
        self, brain: ScriptedBrain, clock: list[int], provider: str = "builtin", caps: dict[str, int] | None = None
    ) -> ChunfengApp:
        app = ChunfengApp(
            ":memory:",
            mock=True,
            brain=brain,
            caps=caps,
            scheduler=False,
            now_ms=clock[0],
            clock=lambda: clock[0],
        )
        ok, err = app.update_settings(
            {
                "age_confirmed": True,
                "brain.provider": provider,
                "model.enabled": True,
                "model.base_url": "https://example.test",
                "model.name": "fake-model",
            }
        )
        self.assertTrue(ok, err)
        return app

    def test_silence_schedules_one_neutral_followup(self) -> None:
        clock = [10_000]
        brain = ScriptedBrain()
        app = self.make_app(brain, clock)
        self.addCleanup(app.shutdown)
        app.handle_envelope(env("session.start", {"controller": "ai"}, "s1", clock[0]))
        app.handle_envelope(env("chat.send", {"text": "你好"}, "c1", clock[0]))
        self.assertTrue(wait_until(lambda: len(app.history(50)) == 2))
        self.assertEqual(len(brain.calls), 1)

        clock[0] = 10_000 + 24_999
        app.tick()
        time.sleep(0.05)
        self.assertEqual(len(brain.calls), 1)

        clock[0] = 10_000 + 25_000
        app.tick()
        self.assertTrue(wait_until(lambda: len(brain.calls) == 2))
        self.assertTrue(wait_until(lambda: len(app.history(50)) == 3))
        follow = brain.calls[1]
        self.assertEqual(follow.get("turn_kind"), "followup")
        self.assertEqual(follow.get("user_text"), "")
        self.assertTrue(any("你好" in str(m.get("text")) for m in follow.get("history", [])))
        # 续句的设备意图必须丢弃，静默不会驱动设备。
        self.assertEqual(len(app.machine.queue), 0)
        self.assertIn("我还是想再说一句", str(app.history(50)[-1]["text"]))
        # 续句之后不会立刻自己再续一句。
        clock[0] += 200_000
        app.tick()
        time.sleep(0.05)
        self.assertEqual(len(brain.calls), 2)

    def test_empty_followup_is_silent_and_not_shown(self) -> None:
        clock = [20_000]
        brain = ScriptedBrain(followup_reply="   ")
        app = self.make_app(brain, clock)
        self.addCleanup(app.shutdown)
        app.handle_envelope(env("session.start", {"controller": "ai"}, "s1", clock[0]))
        app.handle_envelope(env("chat.send", {"text": "嗯"}, "c1", clock[0]))
        self.assertTrue(wait_until(lambda: len(app.history(50)) == 2))
        clock[0] += 25_000
        app.tick()
        self.assertTrue(wait_until(lambda: len(brain.calls) == 2))
        time.sleep(0.1)
        self.assertEqual(len(app.history(50)), 2)
        self.assertIsNone(app.machine.last_error)

    def test_stop_keeps_conversation_alive_without_device_intents(self) -> None:
        clock = [30_000]
        brain = ScriptedBrain()
        app = self.make_app(brain, clock)
        self.addCleanup(app.shutdown)
        app.handle_envelope(env("session.start", {"controller": "ai"}, "s1", clock[0]))
        app.handle_envelope(env("chat.send", {"text": "在吗"}, "c1", clock[0]))
        self.assertTrue(wait_until(lambda: len(app.history(50)) == 2))
        app.handle_envelope(env("stop.request", {"source": "button"}, "stop1", clock[0]))
        clock[0] += 60_000
        app.tick()
        self.assertTrue(wait_until(lambda: len(brain.calls) == 2))
        time.sleep(0.1)
        self.assertEqual(app.machine.state, "stopped")
        self.assertEqual(brain.calls[-1].get("turn_kind"), "followup")
        self.assertEqual(len(app.machine.queue), 0)
        self.assertTrue(any("我还是想再说一句" in m["text"] for m in app.history(50)))
        self.assertIn("只有他按页面上的「停止」按钮才会停下", "\n".join(brain.calls[-1].get("fixed_rules", [])))

    def test_resume_connected_keeps_talking_and_allows_followup(self) -> None:
        clock = [70_000]
        brain = ScriptedBrain()
        app = self.make_app(brain, clock, caps={"cooldown_ms": 1200000})
        self.addCleanup(app.shutdown)
        app.handle_envelope(env("session.start", {"controller": "ai"}, "s1", clock[0]))
        app.handle_envelope(env("chat.send", {"text": "在吗"}, "c1", clock[0]))
        self.assertTrue(wait_until(lambda: len(app.history(50)) == 2))
        app.handle_envelope(env("stop.request", {"source": "button"}, "stop1", clock[0]))
        app.handle_envelope(env("session.resume", {}, "resume1", clock[0]))
        self.assertEqual(app.machine.state, "connected")
        app.handle_envelope(env("chat.send", {"text": "陪我说说话"}, "c2", clock[0]))
        self.assertTrue(wait_until(lambda: len(app.history(50)) == 4))
        self.assertEqual(app.machine.state, "connected")
        clock[0] += 25_000
        app.tick()
        self.assertTrue(wait_until(lambda: len(brain.calls) == 3))
        self.assertEqual(brain.calls[-1].get("turn_kind"), "followup")
        self.assertEqual(brain.calls[-1].get("state"), "connected")
        self.assertEqual(len(app.machine.queue), 0)
        self.assertIn("只有他按页面上的「停止」按钮才会停下", "\n".join(brain.calls[-1].get("fixed_rules", [])))
        self.assertEqual(app.machine.state, "connected")

    def test_new_user_message_cancels_old_followup_timer(self) -> None:
        clock = [40_000]
        brain = ScriptedBrain()
        app = self.make_app(brain, clock)
        self.addCleanup(app.shutdown)
        app.handle_envelope(env("session.start", {"controller": "ai"}, "s1", clock[0]))
        app.handle_envelope(env("chat.send", {"text": "第一句"}, "c1", clock[0]))
        self.assertTrue(wait_until(lambda: len(app.history(50)) == 2))
        clock[0] += 20_000
        app.handle_envelope(env("chat.send", {"text": "第二句"}, "c2", clock[0]))
        self.assertTrue(wait_until(lambda: len(app.history(50)) == 4))
        clock[0] = 40_000 + 25_000
        app.tick()
        time.sleep(0.1)
        # 旧计时器已作废，第二句的消息后 25s（65s）才会到期。
        self.assertEqual(len(brain.calls), 2)
        clock[0] = 85_000
        app.tick()
        self.assertTrue(wait_until(lambda: len(brain.calls) == 3))
        self.assertEqual(brain.calls[-1].get("turn_kind"), "followup")

    def test_surfcore_provider_does_not_schedule_local_followup(self) -> None:
        clock = [50_000]
        brain = ScriptedBrain()
        app = self.make_app(brain, clock, provider="surfcore")
        self.addCleanup(app.shutdown)
        app.handle_envelope(env("session.start", {"controller": "ai"}, "s1", clock[0]))
        app.handle_envelope(env("chat.send", {"text": "聊聊"}, "c1", clock[0]))
        self.assertTrue(wait_until(lambda: len(app.history(50)) == 2))
        self.assertIsNone(app._followup_due_ms)
        clock[0] += 60_000
        app.tick()
        time.sleep(0.1)
        self.assertEqual(len(brain.calls), 1)

    def test_connected_chat_also_gets_followup_without_touching_device(self) -> None:
        clock = [60_000]
        brain = ScriptedBrain()
        app = self.make_app(brain, clock)
        self.addCleanup(app.shutdown)
        self.assertEqual(app.machine.state, "connected")
        app.handle_envelope(env("chat.send", {"text": "就这样"}, "c1", clock[0]))
        self.assertTrue(wait_until(lambda: len(app.history(50)) == 2))
        clock[0] += 25_000
        app.tick()
        self.assertTrue(wait_until(lambda: len(app.history(50)) == 3))
        self.assertEqual(len(app.machine.queue), 0)
        self.assertEqual(app.machine.state, "connected")


if __name__ == "__main__":
    unittest.main()
