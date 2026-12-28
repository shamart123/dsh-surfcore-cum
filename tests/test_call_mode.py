"""连续对话模式：流式输出、用户开口硬打断、下一轮告知模型被打断。"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")

from chunfeng_m5.app import ChunfengApp
from chunfeng_m5.surfcore import SurfCoreClient


class FakeClient:
    def __init__(self):
        self.sent = []

    def send_json(self, obj):
        self.sent.append(obj)

    def close(self):
        pass


def env(mtype: str, payload: dict, mid: str = "c1", ts: int = 1000) -> dict:
    return {"v": 1, "type": mtype, "id": mid, "ts": ts, "payload": payload}


def wait_until(fn, timeout: float = 3.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.01)
    return bool(fn())


class RecordingBrain:
    def __init__(self, reply: str = "一二三四五六七八九十", block_first: bool = False):
        self.reply = reply
        self.calls: list[dict] = []
        self.block_first = block_first
        self.release = threading.Event()
        if not block_first:
            self.release.set()
        self.started = threading.Event()
        self.first = True

    def describe(self) -> dict:
        return {
            "provider_id": "test:recording",
            "display_name": "测试",
            "source": "builtin",
            "available": True,
            "detail": "",
        }

    def turn(self, request: dict) -> dict:
        self.calls.append(request)
        self.started.set()
        if self.first and self.block_first:
            self.release.wait(3.0)
        self.first = False
        return {"reply": self.reply, "device_intents": []}


class CallModeTests(unittest.TestCase):
    def make_app(self, brain: RecordingBrain, **kwargs) -> ChunfengApp:
        app = ChunfengApp(":memory:", mock=True, brain=brain, scheduler=False, now_ms=1000, clock=lambda: 1000, **kwargs)
        self.addCleanup(app.shutdown)
        ok, err = app.update_settings({"age_confirmed": True})
        self.assertTrue(ok, err)
        app.call_stream_base_ms = 1
        return app

    def assistant_payloads(self, client: FakeClient) -> list[dict]:
        return [
            m["payload"]
            for m in client.sent
            if m.get("type") == "message" and isinstance(m.get("payload"), dict)
            and m["payload"].get("role") == "assistant"
        ]

    def test_call_mode_streams_partial_then_final(self):
        brain = RecordingBrain("你好，今天过得怎么样？")
        app = self.make_app(brain)
        client = FakeClient()
        app.add_client(client)
        app.set_call_mode(True)
        app.handle_envelope(env("chat.send", {"text": "在吗"}, "c1"))

        self.assertTrue(wait_until(lambda: any(p.get("final") for p in self.assistant_payloads(client))))
        payloads = self.assistant_payloads(client)
        partials = [p for p in payloads if p.get("streaming") and not p.get("final")]
        self.assertGreater(len(partials), 1)
        self.assertTrue(all(p.get("text") != brain.reply for p in partials))
        self.assertEqual(payloads[-1]["text"], brain.reply)
        self.assertEqual(app.history()[-1]["text"], brain.reply)

    def test_punctuation_newlines_and_symbols_are_not_counted_in_speech_pace(self):
        full = "你，好\n！A。B"
        app = self.make_app(RecordingBrain(full))
        self.assertTrue(app._is_speech_char("你"))
        self.assertTrue(app._is_speech_char("A"))
        self.assertTrue(app._is_speech_char("7"))
        self.assertFalse(app._is_speech_char("，"))
        self.assertFalse(app._is_speech_char("\n"))
        self.assertFalse(app._is_speech_char(" "))
        self.assertFalse(app._is_speech_char("*"))
        app.call_stream_base_ms = 12
        self.assertEqual(app._call_stream_delay_ms("你"), 12)
        self.assertEqual(app._call_stream_delay_ms("，"), 0)
        self.assertEqual(app._call_stream_delay_ms("\n"), 0)
        self.assertEqual(app._call_stream_delay_ms("*"), 0)

        client = FakeClient()
        app.add_client(client)
        app.set_call_mode(True)
        app.handle_envelope(env("chat.send", {"text": "测试"}, "c1"))
        self.assertTrue(wait_until(lambda: any(p.get("final") for p in self.assistant_payloads(client))))
        partials = [p["text"] for p in self.assistant_payloads(client) if p.get("streaming") and not p.get("final")]
        # 4 个有效字符（你/好/A/B）只占 4 个节拍：前 3 个节拍各带出紧跟的标点/换行，
        # 标点、换行、符号不单独占一个节拍，也不会增加额外停顿。
        self.assertEqual(partials, ["你，", "你，好\n！", "你，好\n！A。"])
        self.assertEqual(self.assistant_payloads(client)[-1]["text"], full)

    def test_user_speech_hard_interrupts_stream_and_ai_learns_it(self):
        full = "这是一段还没说完的回复内容，后面还有很长一段，应该被直接截断。"
        brain = RecordingBrain(full)
        app = self.make_app(brain)
        app.call_stream_base_ms = 40
        client = FakeClient()
        app.add_client(client)
        app.set_call_mode(True)
        app.handle_envelope(env("chat.send", {"text": "你说说看"}, "c1"))

        def has_partial():
            return any(
                p.get("streaming") and not p.get("final") and p.get("text")
                for p in self.assistant_payloads(client)
            )

        self.assertTrue(wait_until(has_partial, timeout=3.0))
        result = app.interrupt_call_reply()
        self.assertTrue(result["ok"])
        self.assertTrue(result["interrupted"])
        truncated = result["text"]
        self.assertLess(len(truncated), len(full))
        self.assertEqual(app.history()[-1]["text"], truncated)
        self.assertTrue(wait_until(lambda: any(p.get("final") and p.get("interrupted") for p in self.assistant_payloads(client))))

        app.handle_envelope(env("chat.send", {"text": "继续说，刚才说到哪了"}, "c2"))
        self.assertTrue(wait_until(lambda: len(brain.calls) >= 2 and any(
            p.get("final") and not p.get("interrupted") and p.get("text") == full
            for p in self.assistant_payloads(client)
        )))
        request = brain.calls[1]
        interrupted = request.get("interrupted_reply")
        self.assertIsInstance(interrupted, dict)
        self.assertEqual(interrupted["text"], truncated)
        self.assertEqual(interrupted["reason"], "user_speech")
        history = app.history()
        first_assistant = [m for m in history if m["role"] == "assistant"][0]
        self.assertEqual(first_assistant["text"], truncated)

    def test_interrupt_while_model_is_generating_discards_whole_reply(self):
        brain = RecordingBrain("这条回复在显示之前就应该被作废。", block_first=True)
        app = self.make_app(brain)
        app.call_stream_base_ms = 1
        client = FakeClient()
        app.add_client(client)
        app.set_call_mode(True)
        app.handle_envelope(env("chat.send", {"text": "先说第一句"}, "c1"))
        self.assertTrue(brain.started.wait(2.0))

        result = app.interrupt_call_reply()
        self.assertTrue(result["ok"])
        self.assertEqual(result.get("stage"), "generating")
        brain.release.set()
        time.sleep(0.15)
        self.assertEqual([p for p in self.assistant_payloads(client) if p.get("final")], [])
        self.assertEqual([m for m in app.history() if m["role"] == "assistant"], [])

        app.handle_envelope(env("chat.send", {"text": "没事，你继续"}, "c2"))
        self.assertTrue(wait_until(lambda: len(brain.calls) >= 2))
        self.assertTrue(wait_until(lambda: any(p.get("final") for p in self.assistant_payloads(client))))
        interrupted = brain.calls[1].get("interrupted_reply")
        self.assertIsInstance(interrupted, dict)
        self.assertEqual(interrupted["text"], "")
        self.assertEqual(interrupted["reason"], "user_speech")

    def test_surfcore_chat_gets_explicit_interruption_notice(self):
        with tempfile.TemporaryDirectory() as td:
            host = Path(td) / "host.json"
            host.write_text(json.dumps({
                "baseUrl": "http://127.0.0.1:1",
                "token": "t",
                "api": "/dsh-surfcore/pet-api",
                "version": 1,
                "pluginVersion": "0.8.9",
            }), encoding="utf-8")
            client = SurfCoreClient(host)
            captured: dict = {}

            def fake_request(method, host_obj, suffix, payload=None, *, timeout):
                captured["suffix"] = suffix
                captured["payload"] = payload
                return {"ok": True, "reply": "好", "device_intents": []}

            client._request = fake_request  # type: ignore[method-assign]
            client.chat({
                "user_text": "我刚才想说什么来着",
                "interrupted_reply": {"text": "上一条只说到一半", "reason": "user_speech"},
                "device_events": [],
            })
            text = captured["payload"]["text"]
            self.assertIn("强行打断", text)
            self.assertIn("上一条只说到一半", text)
            self.assertTrue(text.endswith("我刚才想说什么来着"))


if __name__ == "__main__":
    unittest.main()
