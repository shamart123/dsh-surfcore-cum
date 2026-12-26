import os
import time
import unittest

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")

from chunfeng_m5.app import ChunfengApp


def envelope(mtype, payload, mid="c1", ts=1000):
    return {"v": 1, "type": mtype, "id": mid, "ts": ts, "payload": payload}


def wait_until(fn, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if fn():
            return True
        time.sleep(0.01)
    return fn()


class FixedIntentBrain:
    def __init__(self):
        self.requests = []

    def describe(self):
        return {
            "provider_id": "fixed",
            "provider_label": "固定测试模型",
            "available": True,
            "reason": "",
            "mode": "fixed",
        }

    def turn(self, request):
        self.requests.append(request)
        return {
            "reply": "嗯，我收着。",
            "stage": "升温",
            "device_intents": [{"kind": "vibration", "level": 9, "duration_ms": 1200}],
        }


class FollowupDeviceTests(unittest.TestCase):
    def test_turn_decision_shows_raw_intent_and_why_it_was_ignored(self):
        brain = FixedIntentBrain()
        app = ChunfengApp(
            db_path=":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: 1000,
            brain=brain,
            mock=True,
        )
        try:
            self.assertTrue(app.update_settings({"age_confirmed": True})[0])
            self.assertEqual(app.machine.state, "connected")
            app.handle_envelope(envelope("chat.send", {"text": "我连上了"}, "c1"))
            self.assertTrue(wait_until(lambda: len([m for m in app.history() if m["role"] == "assistant"]) == 1))
            decision = app.debug_info()["turn_decisions"][-1]["payload"]
            self.assertEqual(
                decision["raw_intents"],
                [{"kind": "vibration", "level": 9, "duration_ms": 1200}],
            )
            self.assertEqual(decision["ignored_reason"], "state:connected")
            self.assertEqual(decision["before"]["state"], "connected")
            self.assertEqual(app.machine.outputs["vibration"], 0)

            app.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1"))
            self.assertEqual(app.machine.state, "active")
            app.handle_envelope(envelope("chat.send", {"text": "开始"}, "c2"))
            self.assertTrue(wait_until(lambda: len([m for m in app.history() if m["role"] == "assistant"]) == 2))
            decision = app.debug_info()["turn_decisions"][-1]["payload"]
            self.assertEqual(decision["ignored_reason"], "")
            self.assertEqual(decision["after"]["outputs"]["vibration"], 9)
            self.assertEqual(app.machine.outputs["vibration"], 9)
        finally:
            app.shutdown()


if __name__ == "__main__":
    unittest.main()
