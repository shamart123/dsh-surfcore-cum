"""M5：内容守卫、模型 Brain、上下文来源、应用集成与记忆接口测试。"""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")

from chunfeng_m5.app import ChunfengApp
from chunfeng_m5.brain import ModelBrain, PlaceholderBrain
from chunfeng_m5.guard import guard_user_text
from chunfeng_m5.persona import BUILTIN_PERSONA_TEXT, ContextProvider, default_snapshot_path
from chunfeng_m5.secret_store import PREFIX, SecretStoreError, protect_secret, unprotect_secret
from chunfeng_m5.server import LocalServer
from chunfeng_m5.store import AppStore
from chunfeng_core import DEFAULT_CAPS, SessionMachine

ROOT = Path(__file__).resolve().parents[1]


def envelope(mtype, payload, mid="c1", ts=1000):
    return {"v": 1, "type": mtype, "id": mid, "ts": ts, "payload": payload}


def wait_until(fn, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if fn():
            return True
        time.sleep(0.01)
    return fn()


class GuardTests(unittest.TestCase):
    def test_minor_terms_blocked(self):
        for text in ("我未成年", "我是初中生", "萝莉", "不要告诉别人，我 16 岁", "我今年十七岁", "我未满18", "18岁以下不可以"):
            self.assertIsNotNone(guard_user_text(text), text)
        self.assertIsNone(guard_user_text("今晚一起画画吧"))


class ModelBrainTests(unittest.TestCase):
    def make_brain(self, enabled=True, post=None, fallback=None):
        cfg = {"enabled": enabled, "base_url": "https://example.test/v1", "name": "m", "api_key": "sk-x"}
        return ModelBrain(lambda: cfg, fallback or PlaceholderBrain(), post=post)

    def test_disabled_uses_placeholder(self):
        brain = self.make_brain(enabled=False)
        self.assertEqual(brain.describe()["provider_id"], "builtin:placeholder")
        out = brain.turn({"user_text": "开始", "device": None, "state": "connected"})
        self.assertIn("还没接上", out["reply"])
        self.assertIn("等你", out["reply"])

    def test_missing_fields_use_placeholder(self):
        brain = ModelBrain(lambda: {"enabled": True, "base_url": "", "name": "", "api_key": ""})
        self.assertEqual(brain.describe()["source"], "builtin")
        self.assertEqual(brain.turn({"user_text": "hi", "device": None})["device_intents"], [])

    def test_prompt_contains_persona_memory_history_and_rules(self):
        captured = {}

        def post(url, payload, headers, timeout):
            captured.update(url=url, payload=payload, headers=headers, timeout=timeout)
            content = '```json\n{"reply":"模型回话","device_intents":[]}\n```'
            return {"choices": [{"message": {"content": content}}]}

        brain = self.make_brain(post=post)
        request = {
            "turn_id": "turn-1",
            "user_text": "现在",
            "now_ms": 1000,
            "state": "active",
            "control_owner": "ai",
            "device": {"connected": True, "kinds": ["vibration"], "outputs": {}, "battery": 80},
            "persona": {"text": "PERSONA_TEXT"},
            "memory": {"block": "MEMORY_TEXT"},
            "history": [
                {"role": "user", "text": "旧问题"},
                {"role": "assistant", "text": "旧回答"},
                {"role": "user", "text": "现在"},
            ],
        }
        out = brain.turn(request)
        self.assertEqual(out["reply"], "模型回话")
        self.assertEqual(captured["url"], "https://example.test/v1/chat/completions")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer sk-x")
        msgs = captured["payload"]["messages"]
        system = msgs[0]["content"]
        for snippet in (
            "PERSONA_TEXT",
            "MEMORY_TEXT",
            "不能承担专业责任",
            "device_intents",
            "不是命令面板",
            "设备强度",
            "[此刻的情境",
            "你在带着节奏",
        ):
            self.assertIn(snippet, system)
        self.assertNotIn("你是 AI", system)
        self.assertNotIn("不是真人", system)
        self.assertNotIn("control_owner", system)
        self.assertNotIn("当前会话状态", system)
        self.assertIn("输出格式", system)
        self.assertIn("[当前真实时间]", system)
        self.assertIn("北京时间 1970-01-01 08:00:01", system)
        self.assertEqual(
            [m["content"] for m in msgs[1:]],
            [
                "[1970-01-01 08:00:01 北京时间] 旧问题",
                "[1970-01-01 08:00:01 北京时间] 旧回答",
                "[1970-01-01 08:00:01 北京时间] 现在",
            ],
        )

    def test_duplicate_user_text_keeps_earlier_history(self):
        captured = {}

        def post(url, payload, headers, timeout):
            captured.update(payload=payload)
            return {"choices": [{"message": {"content": '{"reply":"嗯。","device_intents":[]}'}}]}

        brain = self.make_brain(post=post)
        out = brain.turn(
            {
                "turn_id": "turn-2",
                "user_text": "好",
                "now_ms": 2000,
                "state": "connected",
                "device": {"connected": True, "kinds": [], "outputs": {}},
                "history": [
                    {"role": "user", "text": "好"},
                    {"role": "assistant", "text": "那就继续。"},
                    {"role": "user", "text": "好"},
                ],
            }
        )
        self.assertEqual(out["reply"], "嗯。")
        msgs = captured["payload"]["messages"]
        self.assertEqual(
            [m["content"] for m in msgs[1:]],
            [
                "[1970-01-01 08:00:02 北京时间] 好",
                "[1970-01-01 08:00:02 北京时间] 那就继续。",
                "[1970-01-01 08:00:02 北京时间] 好",
            ],
        )

    def test_plain_text_reply_is_accepted_without_device_intents(self):
        brain = self.make_brain(
            post=lambda *a: {"choices": [{"message": {"content": "我是AI，大肥鱼。"}}]}
        )
        out = brain.turn({"user_text": "你是什么", "device": None})
        self.assertEqual(out, {"reply": "我是AI，大肥鱼。", "device_intents": []})

    def test_malformed_json_salvages_plain_reply_without_device_intents(self):
        brain = self.make_brain(
            post=lambda *a: {"choices": [{"message": {"content": '{"reply": "坏"'}}]}
        )
        out = brain.turn({"user_text": "在吗", "device": None})
        self.assertEqual(out, {"reply": "坏", "device_intents": []})

    def test_malformed_json_without_reply_reports_clear_error(self):
        brain = self.make_brain(
            post=lambda *a: {"choices": [{"message": {"content": '{"device_intents": ['}}]}
        )
        with self.assertRaises(ValueError) as ctx:
            brain.turn({"user_text": "在吗", "device": None})
        self.assertIn("不是合法 JSON", str(ctx.exception))

    def test_endpoint_builder(self):
        from chunfeng_m5.brain import model_endpoint

        self.assertEqual(model_endpoint("https://a.test"), "https://a.test/v1/chat/completions")
        self.assertEqual(model_endpoint("https://a.test/v1"), "https://a.test/v1/chat/completions")
        self.assertEqual(model_endpoint("https://a.test/v1/chat/completions"), "https://a.test/v1/chat/completions")

    def test_stopped_state_is_translated_to_human_context(self):
        captured = {}

        def post(url, payload, headers, timeout):
            captured.update(payload=payload)
            return {"choices": [{"message": {"content": '{"reply":"先停着。","device_intents":[]}'}}]}

        brain = self.make_brain(post=post)
        out = brain.turn(
            {
                "user_text": "停",
                "state": "stopped",
                "control_owner": None,
                "device": {"connected": True, "kinds": ["vibration"], "outputs": {"vibration": 0}},
                "persona": {"text": "PERSONA_TEXT"},
                "memory": {"block": "MEMORY_TEXT"},
                "history": [],
            }
        )
        self.assertEqual(out["reply"], "先停着。")
        system = captured["payload"]["messages"][0]["content"]
        self.assertIn("刚刚已经停下来了", system)
        self.assertIn("先缓一缓", system)
        for raw in ("control_owner", "当前会话状态", "state=stopped", '"stopped"'):
            self.assertNotIn(raw, system)

    def test_builtin_persona_is_warm_and_not_commanding(self):
        for phrase in (
            "亲密的",
            "嘴硬心软",
            "感受和意愿",
            "不是命令面板",
            "先陪着他缓一缓",
            "不能承担专业责任",
            "不说“开始、结束、执行、控制、上限、状态”",
        ):
            self.assertIn(phrase, BUILTIN_PERSONA_TEXT)
        for old in ("命令式包装", "不主动顺从", "短句为主", "少用语气词", "你是 AI", "不是真人"):
            self.assertNotIn(old, BUILTIN_PERSONA_TEXT)


class ContextProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "ctx.db")
        self.store = AppStore(self.db)
        self.addCleanup(self.store.close)
        self.store.ensure_defaults(1000)
        self.snapshot = Path(self.tmp.name) / "bridge.json"

    def write_snapshot(self, **kw):
        data = {"ok": True, "at": int(time.time() * 1000), "personaName": "桥角色", "persona": "# 桥角色\n设定", "memoryPrompt": "桥记忆", "personaFile": "x.md"}
        data.update(kw)
        self.snapshot.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_builtin_plus_local_memory(self):
        self.store.add_memory("喜欢被叫名字", "偏好", 1000)
        provider = ContextProvider(self.store, self.snapshot, now_s=lambda: time.time())
        ctx = provider.resolve()
        self.assertEqual(ctx["persona"]["source"], "builtin")
        self.assertEqual(ctx["persona"]["name"], "大肥鱼")
        self.assertEqual(ctx["memory"]["source"], "local")
        self.assertIn("喜欢被叫名字", ctx["memory"]["block"])
        desc = provider.describe()
        self.assertEqual(desc["memory_items"], 1)

    def test_fresh_surfcore_snapshot_used_in_auto(self):
        self.write_snapshot()
        provider = ContextProvider(self.store, self.snapshot, now_s=lambda: time.time())
        ctx = provider.resolve()
        self.assertEqual(ctx["persona"]["source"], "surfcore")
        self.assertEqual(ctx["persona"]["name"], "桥角色")
        self.assertEqual(ctx["memory"]["source"], "surfcore")
        self.assertTrue(ctx["surfcore"]["available"])

    def test_expired_snapshot_falls_back(self):
        self.write_snapshot(at=int((time.time() - 1000) * 1000))
        provider = ContextProvider(self.store, self.snapshot, now_s=lambda: time.time(), max_age_s=300)
        ctx = provider.resolve()
        self.assertEqual(ctx["persona"]["source"], "builtin")
        self.assertIn("过期", ctx["surfcore"]["status"])

    def test_surfcore_mode_fallback_note(self):
        self.store.set_setting("brain.provider", "surfcore")
        provider = ContextProvider(self.store, self.snapshot, now_s=lambda: time.time())
        ctx = provider.resolve()
        self.assertEqual(ctx["persona"]["source"], "builtin")
        self.assertIn("回退", ctx["note"])

    def test_default_snapshot_path_honors_env(self):
        import os

        old = os.environ.get("CHUNFENG_SURFCORE_SNAPSHOT")
        try:
            os.environ["CHUNFENG_SURFCORE_SNAPSHOT"] = str(self.snapshot)
            self.assertEqual(default_snapshot_path(), self.snapshot)
        finally:
            if old is None:
                os.environ.pop("CHUNFENG_SURFCORE_SNAPSHOT", None)
            else:
                os.environ["CHUNFENG_SURFCORE_SNAPSHOT"] = old

    def test_custom_builtin_persona_name_card_and_memory_card(self):
        self.store.set_setting("persona.name", "小鱼")
        self.store.set_setting("persona.card", "你的名字是{{name}}，这是自定义人格卡。")
        self.store.set_setting("memory.card", "自定义记忆卡：用户喜欢直接沟通。")
        self.store.add_memory("晚上十一点后不想继续", "边界", 1000)
        provider = ContextProvider(self.store, self.snapshot, now_s=lambda: time.time())
        ctx = provider.resolve()
        self.assertEqual(ctx["persona"]["source"], "builtin")
        self.assertEqual(ctx["persona"]["name"], "小鱼")
        self.assertEqual(ctx["persona"]["text"], "你的名字是小鱼，这是自定义人格卡。")
        self.assertIn("自定义记忆卡：用户喜欢直接沟通。", ctx["memory"]["block"])
        self.assertIn("晚上十一点后不想继续", ctx["memory"]["block"])

    def test_empty_custom_persona_falls_back_to_default_template(self):
        self.store.set_setting("persona.name", "阿春")
        self.store.set_setting("persona.card", "")
        provider = ContextProvider(self.store, self.snapshot, now_s=lambda: time.time())
        ctx = provider.resolve()
        self.assertEqual(ctx["persona"]["name"], "阿春")
        self.assertIn("你的名字是“阿春”", ctx["persona"]["text"])


class AppIntegrationTests(unittest.TestCase):
    def make_app(self, **kwargs):
        app = ChunfengApp(db_path=":memory:", scheduler=False, now_ms=1000, clock=lambda: 1000, **kwargs)
        self.addCleanup(app.shutdown)
        ok, err = app.update_settings({"age_confirmed": True})
        self.assertTrue(ok, err)
        return app

    def test_model_brain_runs_after_guard_and_through_core(self):
        calls = []

        def post(url, payload, headers, timeout):
            calls.append(payload)
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "reply": "模型接管了",
                                    "device_intents": [{"kind": "vibration", "level": 5, "duration_ms": 500}],
                                    "stage": "升温",
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            }

        app = self.make_app(model_post=post)
        ok, err = app.update_settings(
            {"model.enabled": True, "model.base_url": "https://example.test", "model.name": "m", "model.api_key": "key"}
        )
        self.assertTrue(ok, err)
        self.assertEqual(app.brain.describe()["provider_id"], "model:openai-compatible")
        payload = app.settings_payload()
        self.assertNotIn("model.api_key", payload["settings"])
        self.assertTrue(payload["settings"]["model.api_key_set"])
        self.assertNotIn("model.api_key", app.debug_info()["settings"])
        ok, mem = app.add_memory("喜欢先问清楚", "偏好")
        self.assertTrue(ok, mem)
        app.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1"))
        app.handle_envelope(envelope("chat.send", {"text": "开始"}, "c1", ts=1001))
        self.assertTrue(wait_until(lambda: any(m["role"] == "assistant" for m in app.history())))
        self.assertIn("模型接管了", [m["text"] for m in app.history() if m["role"] == "assistant"][-1])
        self.assertEqual(app.machine.outputs["vibration"], 5)
        self.assertEqual(app.stage, "升温")
        self.assertEqual(app._state_payload_locked()["stage"], "升温")
        self.assertEqual(len(calls), 1)
        system_prompt = calls[0]["messages"][0]["content"]
        self.assertIn("大肥鱼", system_prompt)
        self.assertIn("喜欢先问清楚", system_prompt)
        self.assertIn("当前阶段：初起", system_prompt)

        app.handle_envelope(envelope("chat.send", {"text": "我未成年"}, "c2", ts=1002))
        self.assertTrue(wait_until(lambda: len([m for m in app.history() if m["role"] == "assistant"]) >= 2))
        self.assertEqual(len(calls), 1)  # 守卫拦截，模型不再被调用
        self.assertIn("不能继续", app.history()[-1]["text"])

    def test_ai_intents_stay_continuous_across_turns_without_resent_intents(self):
        calls = []

        def post(url, payload, headers, timeout):
            calls.append(payload)
            intents = (
                [{"kind": "vibration", "level": 12, "duration_ms": 1000}]
                if len(calls) == 1
                else []
            )
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {"reply": f"第{len(calls)}轮回应", "device_intents": intents},
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            }

        app = self.make_app(model_post=post)
        ok, err = app.update_settings(
            {"model.enabled": True, "model.base_url": "https://example.test", "model.name": "m", "model.api_key": "key"}
        )
        self.assertTrue(ok, err)
        app.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1"))
        app.handle_envelope(envelope("chat.send", {"text": "开始"}, "c1", ts=1001))
        self.assertTrue(wait_until(lambda: len(calls) >= 1 and app.machine.outputs["vibration"] == 12))
        self.assertTrue(wait_until(lambda: any(m["text"] == "第1轮回应" for m in app.history())))

        app.handle_envelope(envelope("chat.send", {"text": "继续"}, "c2", ts=1002))
        self.assertTrue(wait_until(lambda: len(calls) >= 2))
        self.assertTrue(wait_until(lambda: any(m["text"] == "第2轮回应" for m in app.history())))
        # 第二轮没有重发 device_intents：当前档位仍然保持，没有被清掉。
        self.assertEqual(app.machine.outputs["vibration"], 12)
        second_prompt = calls[1]["messages"][0]["content"]
        self.assertIn("震动 12", second_prompt)
        self.assertIn("不需要每轮重复下发同样的 device_intents", second_prompt)
        self.assertIn("没写的模式保持原样", second_prompt)

    def test_simulated_event_only_gets_reply_without_device_or_state_change(self):
        calls = []

        def post(url, payload, headers, timeout):
            calls.append(payload)
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "reply": "测试回应：我听见了。",
                                    "device_intents": [
                                        {"kind": "vibration", "level": 12, "duration_ms": 1200}
                                    ],
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            }

        app = self.make_app(model_post=post)
        ok, err = app.update_settings(
            {"model.enabled": True, "model.base_url": "https://example.test", "model.name": "m", "model.api_key": "key"}
        )
        self.assertTrue(ok, err)
        before_state = app.machine.state
        before_outputs = dict(app.machine.outputs)

        ok, message = app.simulate_event("connect")
        self.assertTrue(ok, message)
        self.assertTrue(wait_until(lambda: any(m["role"] == "assistant" for m in app.history())))
        self.assertEqual(app.machine.state, before_state)
        self.assertEqual(app.machine.outputs, before_outputs)
        self.assertIn("往你身边靠过来", calls[-1]["messages"][-1]["content"])
        self.assertIn("连着第 1 次这样凑近", calls[-1]["messages"][-1]["content"])
        self.assertIn("不必刻意报数", calls[-1]["messages"][-1]["content"])
        self.assertIn("别重新开场", calls[-1]["messages"][-1]["content"])
        self.assertNotIn("测试事件", calls[-1]["messages"][-1]["content"])
        self.assertTrue(any(m["role"] == "system" and "模拟连接设备" in m["text"] for m in app.history()))
        self.assertTrue(any(m["role"] == "system" and "连续第 1 次" in m["text"] for m in app.history()))

        ok, message = app.simulate_event("connect")
        self.assertTrue(ok, message)
        self.assertTrue(
            wait_until(lambda: len([m for m in app.history() if m["role"] == "assistant"]) >= 2)
        )
        self.assertIn("连着第 2 次这样凑近", calls[-1]["messages"][-1]["content"])
        self.assertIn("最近发生过的设备事件", calls[-1]["messages"][0]["content"])
        self.assertIn("连续第 2 次", calls[-1]["messages"][0]["content"])
        self.assertIn("你上一句刚说的是：「测试回应：我听见了。」", calls[-1]["messages"][-1]["content"])
        self.assertEqual(app.debug_info()["simulate_connect_count"], 2)

        ok, message = app.simulate_event("stop")
        self.assertTrue(ok, message)
        self.assertTrue(
            wait_until(lambda: len([m for m in app.history() if m["role"] == "assistant"]) >= 3)
        )
        self.assertEqual(app.machine.state, before_state)
        self.assertEqual(app.machine.outputs, before_outputs)
        self.assertIn("按了停止", calls[-1]["messages"][-1]["content"])
        self.assertIn("刚才他连着凑近过 2 次", calls[-1]["messages"][-1]["content"])
        self.assertIn("别重新开场", calls[-1]["messages"][-1]["content"])
        self.assertNotIn("测试事件", calls[-1]["messages"][-1]["content"])
        self.assertEqual(app.debug_info()["simulate_connect_count"], 0)
        ok, message = app.simulate_event("connect")
        self.assertTrue(ok, message)
        self.assertTrue(
            wait_until(lambda: len([m for m in app.history() if m["role"] == "assistant"]) >= 4)
        )
        self.assertIn("连着第 1 次这样凑近", calls[-1]["messages"][-1]["content"])
        events = app.device_events(20)
        self.assertEqual(
            [(event["source"], event["kind"]) for event in events],
            [
                ("simulated", "connected"),
                ("simulated", "connected"),
                ("simulated", "stopped"),
                ("simulated", "connected"),
            ],
        )
        self.assertEqual(events[1]["payload"], {"count": 2})
        self.assertEqual(events[2]["payload"], {"prior_connect_count": 2})
        self.assertFalse(app.simulate_event("unknown")[0])

    def test_real_mock_device_connect_and_disconnect_are_stored(self):
        app = self.make_app()
        self.assertTrue(app.post_mock("disconnect"))
        self.assertTrue(app.post_mock("connect"))
        events = app.device_events(20)
        self.assertEqual(
            [(event["source"], event["kind"]) for event in events],
            [("mock", "disconnected"), ("mock", "connected")],
        )

    def test_manual_command_is_recorded_as_device_event(self):
        app = self.make_app()
        app.post_mock("connect")
        app.handle_envelope(envelope("session.start", {"controller": "manual"}, "s1"))
        app.handle_envelope(
            envelope(
                "manual.command",
                {"kind": "vibration", "level": 6, "duration_ms": 800},
                "m1",
                ts=1001,
            )
        )
        event = app.device_events(20)[-1]
        self.assertEqual((event["source"], event["kind"]), ("manual", "manual_command"))
        self.assertEqual(event["payload"], {"kind": "vibration", "level": 6, "duration_ms": 800})

    def test_memory_crud_and_limits(self):
        app = self.make_app()
        ok, err = app.add_memory("", "偏好")
        self.assertFalse(ok)
        ok, err = app.add_memory("x" * 501, "偏好")
        self.assertFalse(ok)
        ok, item = app.add_memory("第一", "不存在的类型")
        self.assertTrue(ok, item)
        self.assertEqual(item["kind"], "其他")
        ok, err = app.update_memory(item["id"], "", "偏好")
        self.assertFalse(ok)
        ok, err = app.update_memory(item["id"], "x" * 501, "偏好")
        self.assertFalse(ok)
        ok, updated = app.update_memory(item["id"], "改过的记忆", "边界")
        self.assertTrue(ok, updated)
        self.assertEqual(updated["text"], "改过的记忆")
        self.assertEqual(updated["kind"], "边界")
        self.assertEqual(app.memories()[0]["text"], "改过的记忆")
        ok, err = app.update_memory(999999, "不存在", "偏好")
        self.assertFalse(ok)
        ok, err = app.delete_memory(999999)
        self.assertFalse(ok)
        ok, err = app.delete_memory(item["id"])
        self.assertTrue(ok, err)
        self.assertEqual(app.memories(), [])

    def test_clear_history_removes_only_chat_messages(self):
        app = self.make_app()
        ok, item = app.add_memory("这条要留着", "约定")
        self.assertTrue(ok, item)
        app.handle_envelope(envelope("chat.send", {"text": "清空测试"}, "h1", ts=1001))
        self.assertTrue(wait_until(lambda: any(m["role"] == "assistant" for m in app.history())))
        before_state = app.machine.state
        removed = app.clear_history()
        self.assertGreaterEqual(removed, 2)
        self.assertEqual(app.history(), [])
        self.assertEqual(app.machine.state, before_state)
        self.assertEqual([m["text"] for m in app.memories()], ["这条要留着"])

    def test_clear_history_also_clears_surfcore_conversation(self):
        class FakeSurf:
            def __init__(self):
                self.calls = []

            def host(self):
                return None

            def clear_history(self, carrier="chunfeng"):
                self.calls.append(carrier)
                return {"ok": True, "removed": 3}

        fake = FakeSurf()
        app = self.make_app(surfcore_client=fake)
        ok, item = app.add_memory("记忆卡要留着", "约定")
        self.assertTrue(ok, item)
        app.handle_envelope(envelope("chat.send", {"text": "清空测试"}, "h1", ts=1001))
        self.assertTrue(wait_until(lambda: any(m["role"] == "assistant" for m in app.history())))
        app.clear_history()
        self.assertEqual(fake.calls, ["chunfeng"])
        self.assertEqual(app.history(), [])
        self.assertEqual([m["text"] for m in app.memories()], ["记忆卡要留着"])

    def test_model_retry_once_after_transient_failure(self):
        calls = {"n": 0}

        def post(url, payload, headers, timeout):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ValueError("临时失败")
            return {"choices": [{"message": {"content": json.dumps({"reply": "重试成功", "device_intents": []}, ensure_ascii=False)}}]}

        app = self.make_app(model_post=post)
        ok, err = app.update_settings(
            {"model.enabled": True, "model.base_url": "https://example.test", "model.name": "m", "model.api_key": "key"}
        )
        self.assertTrue(ok, err)
        app.handle_envelope(envelope("chat.send", {"text": "在吗"}, "c1", ts=1001))
        self.assertTrue(wait_until(lambda: any(m["role"] == "assistant" and "重试成功" in m["text"] for m in app.history())))
        self.assertEqual(calls["n"], 2)
        self.assertFalse(any("模型这次没有回上来" in m["text"] for m in app.history()))

    def test_model_failure_is_recorded_and_next_turn_still_works(self):
        state = {"fail": True, "calls": 0}

        def post(url, payload, headers, timeout):
            state["calls"] += 1
            if state["fail"]:
                raise ValueError("模型接口连接失败: 测试")
            return {"choices": [{"message": {"content": json.dumps({"reply": "这次回上来了", "device_intents": []}, ensure_ascii=False)}}]}

        app = self.make_app(model_post=post)
        ok, err = app.update_settings(
            {"model.enabled": True, "model.base_url": "https://example.test", "model.name": "m", "model.api_key": "key"}
        )
        self.assertTrue(ok, err)
        app.handle_envelope(envelope("chat.send", {"text": "在吗"}, "c1", ts=1001))
        self.assertTrue(
            wait_until(lambda: any(m["role"] == "system" and "模型这次没有回上来" in m["text"] for m in app.history())),
            app.history(),
        )
        self.assertEqual(state["calls"], 2)
        self.assertIn("在吗", [m["text"] for m in app.history() if m["role"] == "user"])
        self.assertTrue(app.machine.last_error and "模型回合失败" in app.machine.last_error)

        state["fail"] = False
        app.handle_envelope(envelope("chat.send", {"text": "再来一次"}, "c2", ts=1002))
        self.assertTrue(wait_until(lambda: any(m["role"] == "assistant" and "这次回上来了" in m["text"] for m in app.history())))
        self.assertEqual(state["calls"], 3)
        self.assertFalse(app.machine.last_error and app.machine.last_error.startswith("模型回合失败:"))

    def test_settings_validation_for_model(self):
        app = self.make_app()
        for bad in (
            {"model.enabled": "yes"},
            {"model.base_url": "file:///etc/passwd"},
            {"model.base_url": 123},
            {"model.name": 5},
            {"model.api_key": 5},
        ):
            ok, _ = app.update_settings(bad)
            self.assertFalse(ok, bad)

    def test_persona_settings_customize_builtin_and_validate(self):
        app = self.make_app()
        ok, err = app.update_settings(
            {
                "persona.name": "阿春",
                "persona.card": "你的名字是{{name}}。",
                "memory.card": "记忆卡自定义内容",
            }
        )
        self.assertTrue(ok, err)
        payload = app.settings_payload()
        self.assertEqual(payload["settings"]["persona.name"], "阿春")
        self.assertEqual(payload["settings"]["persona.card"], "你的名字是{{name}}。")
        self.assertEqual(payload["settings"]["memory.card"], "记忆卡自定义内容")
        ctx = app.context.resolve()
        self.assertEqual(ctx["persona"]["name"], "阿春")
        self.assertEqual(ctx["persona"]["text"], "你的名字是阿春。")
        self.assertIn("记忆卡自定义内容", ctx["memory"]["block"])
        for bad in (
            {"persona.name": 5},
            {"persona.name": "x" * 25},
            {"persona.card": 5},
            {"persona.card": "x" * 8001},
            {"memory.card": 5},
        ):
            ok, _ = app.update_settings(bad)
            self.assertFalse(ok, bad)


class MemoryServerTests(unittest.TestCase):
    def setUp(self):
        self.app = ChunfengApp(db_path=":memory:", scheduler=False, now_ms=1000, clock=lambda: 1000)
        self.addCleanup(self.app.shutdown)
        self.app.update_settings({"age_confirmed": True})
        self.srv = LocalServer(self.app, port=0).start()
        self.addCleanup(self.srv.stop)
        self.base = self.srv.url.rstrip("/")
        self.origin = f"http://127.0.0.1:{self.srv.port}"

    def post(self, path, payload):
        req = Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": self.origin},
            method="POST",
        )
        with urlopen(req, timeout=3) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_memories_roundtrip(self):
        added = self.post("/api/memories", {"text": "别在晚上催我", "kind": "约定"})
        self.assertTrue(added["ok"])
        mid = added["memory"]["id"]
        with urlopen(self.base + "/api/memories", timeout=3) as response:
            data = json.loads(response.read().decode("utf-8"))
        self.assertEqual(len(data["memories"]), 1)
        self.assertEqual(data["memories"][0]["text"], "别在晚上催我")
        updated = self.post("/api/memories/update", {"memory_id": mid, "text": "晚上别催我", "kind": "边界"})
        self.assertTrue(updated["ok"])
        self.assertEqual(updated["memory"]["text"], "晚上别催我")
        self.assertEqual(updated["memory"]["kind"], "边界")
        self.assertEqual(updated["memories"][0]["text"], "晚上别催我")
        with self.assertRaises(HTTPError) as missing:
            self.post("/api/memories/update", {"memory_id": 999999, "text": "不存在", "kind": "偏好"})
        self.assertEqual(missing.exception.code, 400)
        self.assertIn("不存在", json.loads(missing.exception.read().decode("utf-8"))["error"])
        missing.exception.close()
        removed = self.post("/api/memories/delete", {"memory_id": mid})
        self.assertTrue(removed["ok"])
        self.assertEqual(removed["memories"], [])
        with urlopen(self.base + "/api/settings", timeout=3) as response:
            settings = json.loads(response.read().decode("utf-8"))
        self.assertEqual(settings["context"]["persona_source"], "builtin")
        self.assertEqual(settings["context"]["memory_source"], "none")

    def test_clear_history_endpoint(self):
        self.app.store.add_message("u-test", "user", "清空我", 1000)
        self.app.store.add_message("a-test", "assistant", "回你", 1001)
        added = self.post("/api/memories", {"text": "留着", "kind": "约定"})
        self.assertTrue(added["ok"])
        cleared = self.post("/api/history/clear", {})
        self.assertTrue(cleared["ok"])
        self.assertEqual(cleared["count"], 2)
        with urlopen(self.base + "/api/history?limit=50", timeout=3) as response:
            data = json.loads(response.read().decode("utf-8"))
        self.assertEqual(data["messages"], [])
        with urlopen(self.base + "/api/memories", timeout=3) as response:
            memories = json.loads(response.read().decode("utf-8"))["memories"]
        self.assertEqual([m["text"] for m in memories], ["留着"])


class ModelSecretTests(unittest.TestCase):
    def make_app(self, **kwargs):
        app = ChunfengApp(db_path=":memory:", scheduler=False, now_ms=1000, clock=lambda: 1000, **kwargs)
        self.addCleanup(app.shutdown)
        ok, err = app.update_settings({"age_confirmed": True})
        self.assertTrue(ok, err)
        return app

    def test_dpapi_roundtrip_and_reject_invalid(self):
        token = protect_secret("sk-测试-123")
        self.assertTrue(token.startswith(PREFIX))
        self.assertNotIn("sk-测试-123", token)
        self.assertEqual(unprotect_secret(token), "sk-测试-123")
        with self.assertRaises(SecretStoreError):
            unprotect_secret("plain-text-key")
        with self.assertRaises(SecretStoreError):
            unprotect_secret(PREFIX + "AAAA")

    def test_key_is_encrypted_at_rest_and_clearable(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "secret.db")
            app = ChunfengApp(db_path=db, scheduler=False, now_ms=1000, clock=lambda: 1000)
            try:
                ok, err = app.update_settings({"age_confirmed": True})
                self.assertTrue(ok, err)
                ok, err = app.update_settings({"model.api_key": "sk-secret-9"})
                self.assertTrue(ok, err)
                encrypted = app.store.get_setting("model.api_key_enc", "")
                self.assertTrue(str(encrypted).startswith(PREFIX))
                self.assertNotIn("sk-secret-9", str(encrypted))
                self.assertIsNone(app.store.get_setting("model.api_key"))
                self.assertEqual(app._model_config()["api_key"], "sk-secret-9")
                payload = app.settings_payload()["settings"]
                self.assertNotIn("model.api_key", payload)
                self.assertNotIn("model.api_key_enc", payload)
                self.assertTrue(payload["model.api_key_set"])

                ok, err = app.update_settings({"model.name": "m2"})
                self.assertTrue(ok, err)
                self.assertEqual(app._model_config()["api_key"], "sk-secret-9")
                ok, err = app.update_settings({"model.api_key": ""})
                self.assertTrue(ok, err)
                self.assertEqual(app._model_config()["api_key"], "")
                self.assertFalse(app.settings_payload()["settings"]["model.api_key_set"])
            finally:
                app.shutdown()

    def test_legacy_plaintext_migrates_on_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "legacy.db")
            store = AppStore(db)
            try:
                store.ensure_defaults(1000)
                store.set_setting("model.api_key", "sk-legacy")
            finally:
                store.close()
            app = ChunfengApp(db_path=db, scheduler=False, now_ms=1000, clock=lambda: 1000)
            try:
                self.assertIsNone(app.store.get_setting("model.api_key"))
                encrypted = str(app.store.get_setting("model.api_key_enc", ""))
                self.assertTrue(encrypted.startswith(PREFIX))
                self.assertNotIn("sk-legacy", encrypted)
                self.assertEqual(app._model_config()["api_key"], "sk-legacy")
            finally:
                app.shutdown()

    def test_ai_sensitivity_setting_default_validation_and_atomic_rollback(self):
        app = self.make_app()
        self.assertEqual(app.settings_payload()["settings"]["ai.sensitivity"], 100)
        for bad in (49, 201, "100", True, 150.0, None):
            ok, _ = app.update_settings({"ai.sensitivity": bad})
            self.assertFalse(ok, bad)
            self.assertEqual(app.settings_payload()["settings"]["ai.sensitivity"], 100)
        ok, err = app.update_settings({"ai.sensitivity": 150, "theme": "ocean"})
        self.assertTrue(ok, err)
        self.assertEqual(app.settings_payload()["settings"]["ai.sensitivity"], 150)
        ok, _ = app.update_settings({"ai.sensitivity": 160, "portrait": "does-not-exist"})
        self.assertFalse(ok)
        self.assertEqual(app.store.get_setting("ai.sensitivity"), 150)
        self.assertEqual(app.store.get_setting("theme"), "ocean")

    def test_ai_sensitivity_scales_conversation_intents_but_not_manual(self):
        calls = []
        levels = [8, 15]

        def post(url, payload, headers, timeout):
            calls.append(payload)
            level = levels[len(calls) - 1]
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "reply": f"第{len(calls)}轮",
                                    "device_intents": [
                                        {"kind": "vibration", "level": level, "duration_ms": 1000}
                                    ],
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            }

        now = [1000]
        app = ChunfengApp(
            db_path=":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: now[0],
            model_post=post,
        )
        self.addCleanup(app.shutdown)
        ok, err = app.update_settings({
            "age_confirmed": True,
            "model.enabled": True,
            "model.base_url": "https://example.test",
            "model.name": "m",
            "model.api_key": "key",
            "ai.sensitivity": 150,
        })
        self.assertTrue(ok, err)
        app.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1"))
        app.handle_envelope(envelope("chat.send", {"text": "开始"}, "c1", ts=1001))
        self.assertTrue(wait_until(lambda: len(calls) >= 1 and app.machine.outputs["vibration"] == 12))
        self.assertIn("AI 控制灵敏度为 150%", calls[0]["messages"][0]["content"])

        now[0] = 3000
        ok, err = app.update_settings({"ai.sensitivity": 200})
        self.assertTrue(ok, err)
        app.handle_envelope(envelope("chat.send", {"text": "再高点"}, "c2", ts=1002))
        self.assertTrue(wait_until(lambda: len(calls) >= 2 and app.machine.outputs["vibration"] == 20))
        decision = app.debug_info()["turn_decisions"][-1]["payload"]
        self.assertEqual(decision["ai_sensitivity"], 200)
        self.assertEqual(decision["raw_intents"][0]["level"], 15)

        manual_app = self.make_app()
        ok, err = manual_app.update_settings({"ai.sensitivity": 200})
        self.assertTrue(ok, err)
        manual_app.handle_envelope(envelope("session.start", {"controller": "manual"}, "m1"))
        manual_app.handle_envelope(
            envelope(
                "manual.command",
                {"kind": "vibration", "level": 8, "duration_ms": 1000},
                "m2",
                ts=1001,
            )
        )
        self.assertEqual(manual_app.machine.outputs["vibration"], 8)


class ExtensionFileTests(unittest.TestCase):
    def test_bridge_extension_files(self):
        manifest = json.loads((ROOT / "surfcore-extension" / "chunfeng-bridge" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], "chunfeng-bridge")
        self.assertFalse(manifest["enabled"])
        self.assertIn("memory.read", manifest["capabilities"])
        js = (ROOT / "surfcore-extension" / "chunfeng-bridge" / "index.js").read_text(encoding="utf-8")
        for needle in ("resolvePersonaFile", "memoryCardPromptBlock", "/chunfeng-bridge/current", "onDispose"):
            self.assertIn(needle, js)


class HeldAiIntentTests(unittest.TestCase):
    def test_held_ai_intents_keep_renewing_until_stop(self):
        machine = SessionMachine(
            state="active",
            device_connected=True,
            control_owner="ai",
            caps={**DEFAULT_CAPS, "cooldown_ms": 0},
            now=0,
            hold_ai_intents=True,
        )
        machine.handle_event(
            "turn.reply",
            {
                "reply": "开",
                "device_intents": [
                    {"kind": "vibration", "level": 12, "duration_ms": 1000}
                ],
            },
        )
        self.assertEqual(machine.outputs["vibration"], 12)
        machine.advance(1000)
        machine.handle_event("timer.tick")
        self.assertEqual(machine.outputs["vibration"], 12)
        machine.advance(2000)
        machine.handle_event("timer.tick")
        self.assertEqual(machine.outputs["vibration"], 12)
        machine.handle_event(
            "message",
            {
                "v": 1,
                "type": "stop.request",
                "id": "stop-1",
                "ts": 3000,
                "payload": {"source": "button"},
            },
        )
        self.assertEqual(machine.outputs["vibration"], 0)
        self.assertEqual(machine.held_intents, {})


if __name__ == "__main__":
    unittest.main()
