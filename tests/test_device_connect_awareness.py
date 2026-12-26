"""真实设备连接后，模型主动感知一次；不自动开始设备输出。"""
from __future__ import annotations

import json
import os
import time
import unittest

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")

from chunfeng_m5.app import ChunfengApp
from tests.test_auto_connect import AutoConnectDeviceClient, wait_until


class DeviceConnectAwarenessTests(unittest.TestCase):
    def _make_app(self, *, fake=None, mock=False, enable_model=True):
        fake = fake or AutoConnectDeviceClient()
        app = ChunfengApp(
            ":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: 1000,
            mock=mock,
            device_backend="dk-ptpro" if not mock else "mock",
            device_client=fake,
            auto_connect=False,
        )
        self.addCleanup(app.shutdown)
        ok, err = app.update_settings({"age_confirmed": True})
        self.assertTrue(ok, err)
        if enable_model:
            ok, err = app.update_settings(
                {
                    "model.enabled": True,
                    "model.base_url": "https://example.test",
                    "model.name": "test-model",
                    "model.api_key": "test-key",
                }
            )
            self.assertTrue(ok, err)
        return app, fake

    def _post(self, calls):
        def post(url, payload, headers, timeout):
            calls.append(payload)
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "reply": "（看了你一眼）连上了，那就过来吧。",
                                    "device_intents": [
                                        {"kind": "vibration", "level": 10, "duration_ms": 1000}
                                    ],
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            }

        return post

    def test_real_device_connect_triggers_model_awareness_without_starting_output(self) -> None:
        calls: list[dict] = []
        app, fake = self._make_app()
        # Replace the local brain's HTTP sender before the worker receives the turn.
        app.local_brain._post_impl = self._post(calls)
        ok, err = app.device_connect("23:DE:B9:B6:C6:2C")
        self.assertTrue(ok, err)
        self.assertTrue(wait_until(lambda: any(m["role"] == "assistant" for m in app.history())))
        self.assertEqual(app._real_connect_seq, 1)
        self.assertTrue(calls, "真实设备连接后应自动触发一次模型回合")
        prompt = calls[-1]["messages"][-1]["content"]
        self.assertIn("真实的「DK-PTPRO」连上了", prompt)
        self.assertIn("不是测试，也不是模拟事件", prompt)
        self.assertIn("准备和你开始这一场亲密互动了", prompt)
        self.assertIn("还没开始输出", prompt)
        self.assertNotIn("模拟连接设备", prompt)
        self.assertNotIn("测试事件", prompt)
        self.assertTrue(any(m["role"] == "assistant" and "连上了" in m["text"] for m in app.history()))
        self.assertFalse(any(m["role"] == "system" and "模拟连接设备" in m["text"] for m in app.history()))

        # 回复里的 device_intents 不能把设备偷偷启动起来。
        self.assertNotEqual(app.machine.state, "active")
        self.assertTrue(app.machine.device_connected)
        self.assertEqual(app.machine.outputs.get("vibration", 0), 0)
        self.assertEqual(
            [(e["source"], e["kind"]) for e in app.device_events(20)],
            [("dk-ptpro", "connected")],
        )

    def test_duplicate_connected_state_does_not_trigger_again(self) -> None:
        calls: list[dict] = []
        app, fake = self._make_app()
        app.local_brain._post_impl = self._post(calls)
        ok, err = app.device_connect("23:DE:B9:B6:C6:2C")
        self.assertTrue(ok, err)
        self.assertTrue(wait_until(lambda: len(calls) == 1))
        self.assertTrue(wait_until(lambda: any(m["role"] == "assistant" for m in app.history())))
        with app.lock:
            app._apply_device_state_locked(fake._state(True))
        self.assertEqual(app._real_connect_seq, 1)
        self.assertEqual(len(calls), 1)

    def test_disconnect_then_reconnect_triggers_again(self) -> None:
        calls: list[dict] = []
        app, fake = self._make_app()
        app.local_brain._post_impl = self._post(calls)
        ok, err = app.device_connect("23:DE:B9:B6:C6:2C")
        self.assertTrue(ok, err)
        self.assertTrue(wait_until(lambda: len(calls) == 1))
        self.assertTrue(wait_until(lambda: any(m["role"] == "assistant" for m in app.history())))
        ok, err = app.device_disconnect()
        self.assertTrue(ok, err)
        ok, err = app.device_connect("23:DE:B9:B6:C6:2C")
        self.assertTrue(ok, err)
        self.assertTrue(wait_until(lambda: len(calls) == 2))
        self.assertEqual(app._real_connect_seq, 2)

    def test_auto_connect_does_not_trigger_model_awareness(self) -> None:
        calls: list[dict] = []
        app, fake = self._make_app()
        app.local_brain._post_impl = self._post(calls)
        fake.devices = [{"id": "23:DE:B9:B6:C6:2C", "name": "DK-PTPRO"}]
        self.assertTrue(app._auto_connect_once())
        self.assertTrue(app.machine.device_connected)
        self.assertEqual(app._real_connect_seq, 0)
        self.assertEqual(calls, [])
        # 用户明确重连时仍要通知模型一次。
        ok, err = app.device_disconnect()
        self.assertTrue(ok, err)
        ok, err = app.device_connect("23:DE:B9:B6:C6:2C")
        self.assertTrue(ok, err)
        self.assertEqual(app._real_connect_seq, 1)

    def test_mock_connect_does_not_trigger_real_connection_awareness(self) -> None:
        calls: list[dict] = []
        app, _ = self._make_app(mock=True)
        app.local_brain._post_impl = self._post(calls)
        self.assertTrue(app.post_mock("connect"))
        time.sleep(0.25)
        self.assertEqual(app._real_connect_seq, 0)
        self.assertEqual(calls, [])

    def test_no_model_ready_does_not_queue_awareness_turn(self) -> None:
        calls: list[dict] = []
        app, _ = self._make_app(enable_model=False)
        app.local_brain._post_impl = self._post(calls)
        ok, err = app.device_connect("23:DE:B9:B6:C6:2C")
        self.assertTrue(ok, err)
        time.sleep(0.25)
        self.assertEqual(app._real_connect_seq, 0)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
