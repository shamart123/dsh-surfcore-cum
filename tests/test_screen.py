"""M5.5 屏幕共看：图像校验与内存帧流程。"""
from __future__ import annotations

import base64
import os
import time
import unittest

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")

from chunfeng_m5.app import ChunfengApp
from chunfeng_m5.brain import PlaceholderBrain
from chunfeng_m5.screen import ScreenError, normalize_openai_url, parse_image_data_url


PNG_1X1 = base64.b64encode(
    b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
).decode("ascii")
IMAGE = "data:image/png;base64," + PNG_1X1


class ScreenGuardTests(unittest.TestCase):
    def test_parse_image_accepts_png_and_rejects_bad_data(self):
        mime, raw = parse_image_data_url(IMAGE)
        self.assertEqual(mime, "image/png")
        self.assertTrue(raw.startswith(b"\x89PNG"))
        with self.assertRaises(ScreenError):
            parse_image_data_url("not-an-image")
        with self.assertRaises(ScreenError):
            parse_image_data_url("data:image/jpeg;base64," + PNG_1X1)
        with self.assertRaises(ScreenError):
            parse_image_data_url("data:image/png;base64," + base64.b64encode(b"x" * (4 * 1024 * 1024 + 1)).decode())

    def test_normalize_url(self):
        self.assertEqual(normalize_openai_url("http://127.0.0.1:11434/v1"), "http://127.0.0.1:11434/v1/chat/completions")
        self.assertEqual(normalize_openai_url("http://127.0.0.1:11434/v1/chat/completions"), "http://127.0.0.1:11434/v1/chat/completions")


class FakeSurfCore:
    def __init__(self):
        self.calls = []
        self.no_memory_calls = []

    def set_no_memory(self, enabled):
        self.no_memory_calls.append(bool(enabled))

    def host(self):
        return {"url": "http://127.0.0.1:1"}

    def screen_vision_status(self):
        return {"ok": True, "local": True, "target": {"provider": "ollama", "model": "qwen2.5vl:7b"}}

    def screen_chat(self, request):
        self.calls.append(request)
        if request.get("mode") == "summary":
            return {"ok": True, "summary": "一起看了游戏画面。"}
        return {"ok": True, "reply": "这段画面挺有意思。", "stage": "靠近", "device_intents": []}


class FlakySurfCore(FakeSurfCore):
    def __init__(self):
        super().__init__()
        self.fail_next = 1

    def set_no_memory(self, enabled):
        if self.fail_next > 0:
            self.fail_next -= 1
            raise RuntimeError("SurfCore 暂时不可用")
        super().set_no_memory(enabled)


class ScreenFlowTests(unittest.TestCase):
    def setUp(self):
        self.app = ChunfengApp(db_path=":memory:", brain=PlaceholderBrain(), device_backend="none")
        self.fake = FakeSurfCore()
        self.app.surfcore_client = self.fake
        ok, err = self.app.update_settings({
            "age_confirmed": True,
            "screen.enabled": True,
            "screen.vision_url": "http://127.0.0.1:11434/v1",
            "screen.vision_model": "vl",
            "screen.cloud_consent": False,
            "screen.auto_summary": True,
            "screen.proactive": False,
        })
        self.assertTrue(ok, err)

    def tearDown(self):
        self.app.shutdown()

    def test_dsh_vision_provider_default_and_mode_passed(self):
        self.assertEqual(self.app._screen_config()["vision_provider"], "dsh")
        ok, err = self.app.update_settings({"screen.vision_provider": "bogus"})
        self.assertFalse(ok)
        self.assertIn("视觉通道", err)
        ok, err = self.app.update_settings({
            "screen.vision_provider": "dsh",
            "screen.vision_url": "",
            "screen.vision_model": "",
            "screen.proactive": True,
        })
        self.assertTrue(ok, err)
        rejected = self.app.update_settings({"screen.vision_url": "https://api.openai.com/v1"})
        self.assertFalse(rejected[0])
        self.assertIn("云端", rejected[1])
        ok, err = self.app.update_settings({"screen.cloud_consent": True})
        self.assertTrue(ok, err)
        ok, err = self.app.screen_start()
        self.assertTrue(ok, err)
        self.app._screen["session_started_at"] = self.app._now() - 3000
        self.assertTrue(self.app.submit_screen_frame(IMAGE, changed=True)[0])
        deadline = time.time() + 2
        while time.time() < deadline and not self.fake.calls:
            time.sleep(0.02)
        self.assertTrue(self.fake.calls)
        self.assertEqual(self.fake.calls[0]["mode"], "comment")
        self.assertEqual(self.fake.calls[0]["vision"]["mode"], "dsh")
        self.assertEqual(self.fake.calls[0]["vision"]["base_url"], "")

    def test_dsh_vision_payload_reports_ready_when_target_consent_matches(self):
        ok, err = self.app.update_settings({
            "screen.vision_provider": "dsh",
            "screen.vision_url": "",
            "screen.vision_model": "",
            "screen.cloud_consent": False,
        })
        self.assertTrue(ok, err)
        fake_target = {"provider": "deepseek-account", "model": "deepseek-flash"}
        self.fake.screen_vision_status = lambda: {"ok": True, "local": False, "target": fake_target}
        payload = self.app.screen_payload()
        self.assertFalse(payload["config"]["vision_ready"])
        ok, err = self.app.update_settings({"screen.cloud_consent": True})
        self.assertTrue(ok, err)
        # 同意绑定到目标指纹之后，DSH 通道应在状态里显示为 ready。
        payload = self.app.screen_payload()
        self.assertEqual(payload["config"]["vision_ready"], self.fake.screen_vision_status()["local"] or payload["config"]["cloud_consent"])
        self.assertTrue(payload["config"]["vision_ready"])

    def test_main_chat_passes_dsh_vision_mode_when_sharing(self):
        ok, err = self.app.update_settings({
            "screen.vision_provider": "dsh",
            "screen.vision_url": "",
            "screen.vision_model": "",
        })
        self.assertTrue(ok, err)
        ok, err = self.app.screen_start()
        self.assertTrue(ok, err)
        self.app._screen_frame = IMAGE
        self.app._screen_frame_mime = "image/png"
        self.app._screen_frame_at = self.app._now()
        request = self.app._build_turn_request("看看这个")
        self.assertEqual(request["screen_mode"], "reply")
        self.assertEqual(request["vision"]["mode"], "dsh")
        self.assertEqual(request["vision"]["base_url"], "")
        self.assertEqual(request["vision"]["model"], "")
        self.assertEqual(request["screen"]["mime"], "image/png")

    def test_active_chat_suppresses_screen_proactive_comment(self):
        ok, err = self.app.update_settings({"screen.proactive": True})
        self.assertTrue(ok, err)
        ok, err = self.app.screen_start()
        self.assertTrue(ok, err)
        self.app._screen["session_started_at"] = self.app._now() - 3000
        self.app.store.add_message("u-chatting", "user", "我在跟你说话呢", self.app._now())
        self.assertTrue(self.app.submit_screen_frame(IMAGE, changed=True)[0])
        deadline = time.time() + 2
        while time.time() < deadline and self.app._screen["frames"] < 1:
            time.sleep(0.02)
        time.sleep(0.15)
        self.assertEqual(self.fake.calls, [])

    def test_busy_model_lock_suppresses_screen_proactive_comment(self):
        ok, err = self.app.update_settings({"screen.proactive": True})
        self.assertTrue(ok, err)
        ok, err = self.app.screen_start()
        self.assertTrue(ok, err)
        self.app._screen["session_started_at"] = self.app._now() - 3000
        self.assertTrue(self.app._model_lock.acquire(blocking=False))
        try:
            self.assertTrue(self.app.submit_screen_frame(IMAGE, changed=True)[0])
            deadline = time.time() + 2
            while time.time() < deadline and self.app._screen["frames"] < 1:
                time.sleep(0.02)
            time.sleep(0.15)
            self.assertEqual(self.fake.calls, [])
        finally:
            self.app._model_lock.release()

    def test_screen_comment_can_stay_silent_without_forcing_a_reply(self):
        def silent_chat(request):
            self.fake.calls.append(request)
            if request.get("mode") == "summary":
                return {"ok": True, "summary": "一起看了游戏画面。"}
            return {"ok": True, "reply": "", "skipped": True}

        self.fake.screen_chat = silent_chat
        ok, err = self.app.update_settings({"screen.proactive": True})
        self.assertTrue(ok, err)
        ok, err = self.app.screen_start()
        self.assertTrue(ok, err)
        self.app._screen["session_started_at"] = self.app._now() - 3000
        self.assertTrue(self.app.submit_screen_frame(IMAGE, changed=True)[0])
        deadline = time.time() + 2
        while time.time() < deadline and self.app._screen["frames"] < 1:
            time.sleep(0.02)
        time.sleep(0.15)
        self.assertEqual(len(self.fake.calls), 1)
        self.assertIsNone(self.app._screen["last_proactive_at"])
        self.assertIsNotNone(self.app._screen["last_offer_at"])
        self.assertFalse(any(str(m.get("id", "")).startswith("scr-") for m in self.app.store.recent_messages(20)))
        # 她刚刚选择安静，4.5 秒兜底间隔内不会马上再递同一眼去追问。
        self.assertTrue(self.app.submit_screen_frame(IMAGE, changed=True)[0])
        deadline = time.time() + 2
        while time.time() < deadline and self.app._screen["frames"] < 2:
            time.sleep(0.02)
        time.sleep(0.15)
        self.assertEqual(len(self.fake.calls), 1)


    def test_dsh_cloud_vision_is_rejected_before_capture(self):
        self.fake.screen_vision_status = lambda: {
            "ok": True,
            "local": False,
            "target": {"provider": "deepseek-account", "model": "deepseek-flash"},
        }
        ok, err = self.app.screen_start()
        self.assertFalse(ok)
        self.assertIn("云端", err)
        self.assertIn("同意", err)
        self.assertEqual(self.app._screen["status"], "off")
        ok, err = self.app.update_settings({"screen.cloud_consent": True})
        self.assertTrue(ok, err)
        ok, err = self.app.screen_start()
        self.assertTrue(ok, err)
        self.assertEqual(self.app._screen["status"], "watching")
        self.app.screen_stop()

    def test_legacy_cloud_consent_without_binding_requires_explicit_reconsent(self):
        self.fake.screen_vision_status = lambda: {
            "ok": True,
            "local": False,
            "target": {"provider": "deepseek-account", "model": "deepseek-flash"},
        }
        self.app.store.set_setting("screen.cloud_consent", True)
        self.app.store.delete_setting("screen.cloud_consent_for")
        ok, err = self.app.screen_start()
        self.assertFalse(ok)
        self.assertIn("同意", err)
        self.assertFalse(self.app._screen_config()["cloud_consent"])
        self.assertEqual(self.app._screen_config()["cloud_consent_for"], "")
        # 重新明确勾选后才允许绑定当前目标并开始。
        ok, err = self.app.update_settings({"screen.cloud_consent": True})
        self.assertTrue(ok, err)
        ok, err = self.app.screen_start()
        self.assertTrue(ok, err)
        self.assertEqual(self.app._screen_config()["cloud_consent_for"], "dsh|deepseek-account|deepseek-flash")
        self.app.screen_stop()

    def test_revoking_cloud_consent_pauses_and_strips_screen_from_chat(self):
        self.fake.screen_vision_status = lambda: {
            "ok": True,
            "local": False,
            "target": {"provider": "deepseek-account", "model": "deepseek-flash"},
        }
        ok, err = self.app.update_settings({"screen.cloud_consent": True, "screen.auto_summary": False})
        self.assertTrue(ok, err)
        ok, err = self.app.screen_start()
        self.assertTrue(ok, err)
        self.app._screen_frame = IMAGE
        self.app._screen_frame_mime = "image/png"
        self.app._screen_frame_at = self.app._now()
        ok, err = self.app.update_settings({"screen.cloud_consent": False})
        self.assertTrue(ok, err)
        self.assertEqual(self.app._screen["status"], "paused")
        self.assertIsNone(self.app._screen_frame)
        self.assertIsNone(self.app._screen["session_id"])
        self.assertEqual(self.app._screen_frame_at, 0)
        request = self.app._build_turn_request("看看这个")
        self.assertNotIn("screen", request)
        ok, err = self.app.screen_start()
        self.assertFalse(ok)
        self.assertIn("同意", err)

    def test_changing_vision_target_pauses_and_clears_old_frame(self):
        self.fake.screen_vision_status = lambda: {
            "ok": True,
            "local": False,
            "target": {"provider": "deepseek-account", "model": "deepseek-flash"},
        }
        ok, err = self.app.update_settings({"screen.cloud_consent": True, "screen.auto_summary": False})
        self.assertTrue(ok, err)
        ok, err = self.app.screen_start()
        self.assertTrue(ok, err)
        self.app._screen_frame = IMAGE
        self.app._screen_frame_mime = "image/png"
        self.app._screen_frame_at = self.app._now()
        ok, err = self.app.update_settings({"screen.vision_model": "other-vl"})
        self.assertTrue(ok, err)
        self.assertEqual(self.app._screen["status"], "paused")
        self.assertIsNone(self.app._screen_frame)
        self.assertEqual(self.app._screen_frame_at, 0)
        self.assertFalse(self.app._screen_config()["cloud_consent"])
        request = self.app._build_turn_request("还在吗")
        self.assertNotIn("screen", request)

    def test_dsh_target_change_invalidates_bound_consent(self):
        state = {"model": "deepseek-flash"}
        self.fake.screen_vision_status = lambda: {
            "ok": True,
            "local": False,
            "target": {"provider": "deepseek-account", "model": state["model"]},
        }
        ok, err = self.app.update_settings({"screen.cloud_consent": True, "screen.auto_summary": False})
        self.assertTrue(ok, err)
        ok, err = self.app.screen_start()
        self.assertTrue(ok, err)
        self.app._screen_frame = IMAGE
        self.app._screen_frame_mime = "image/png"
        self.app._screen_frame_at = self.app._now()
        state["model"] = "deepseek-vision-pro"
        request = self.app._build_turn_request("换模型了吗")
        self.assertNotIn("screen", request)
        self.assertEqual(self.app._screen["status"], "paused")
        self.assertIsNone(self.app._screen_frame)
        ok, err = self.app.screen_start()
        self.assertFalse(ok)
        self.assertIn("同意", err)

    def test_pause_clears_frame_and_session_id(self):
        ok, err = self.app.screen_start()
        self.assertTrue(ok, err)
        self.app._screen_frame = IMAGE
        self.app._screen_frame_mime = "image/png"
        self.app._screen_frame_at = self.app._now()
        self.app.screen_pause("已暂停")
        self.assertEqual(self.app._screen["status"], "paused")
        self.assertIsNone(self.app._screen["session_id"])
        self.assertIsNone(self.app._screen_frame)
        self.assertEqual(self.app._screen_frame_at, 0)

    def test_frame_is_kept_in_memory_and_stored_as_summary(self):
        ok, err = self.app.screen_start()
        self.assertTrue(ok, err)
        self.assertTrue(self.app.submit_screen_frame(IMAGE, changed=True)[0])
        deadline = time.time() + 2
        while time.time() < deadline and self.app._screen["frames"] < 1:
            time.sleep(0.02)
        self.assertEqual(self.app._screen["frames"], 1)
        self.assertTrue(self.app._screen_frame.startswith("data:image/png;base64,"))
        self.assertEqual(self.fake.calls, [])  # proactive 关闭时不调用主模型
        self.app._screen["session_started_at"] = self.app._now() - 31_000
        self.app.screen_stop()
        deadline = time.time() + 2
        while time.time() < deadline and not self.fake.calls:
            time.sleep(0.02)
        self.assertTrue(self.fake.calls)
        self.assertEqual(self.fake.calls[0]["mode"], "summary")
        self.assertEqual(self.fake.calls[0]["vision"]["mode"], "dsh")
        self.assertIsNone(self.app._screen_frame)

    def test_screen_has_no_content_guard_configuration(self):
        try:
            self.app._screen_guard
            self.fail("LocalScreenGuard should not exist")
        except AttributeError:
            pass
        settings = self.app.store.all_settings()
        for key in list(settings):
            self.assertFalse("guard" in key.lower() or key == "screen.skip_guard", key)
        cfg = self.app.screen_payload()["config"]
        for key in ("skip_guard", "guard_ready"):
            self.assertNotIn(key, cfg)
        ok, err = self.app.update_settings({"screen.guard_url": "http://127.0.0.1:11434/v1"})
        self.assertTrue(ok, err)
        self.assertNotIn("screen.guard_url", self.app.store.all_settings())
        self.assertTrue(self.app.screen_start()[0])
        self.assertTrue(self.app.submit_screen_frame(IMAGE, changed=False)[0])
        deadline = time.time() + 2
        while time.time() < deadline and self.app._screen["frames"] < 1:
            time.sleep(0.02)
        self.assertEqual(self.app._screen["status"], "watching")
        self.assertEqual(self.app._screen["frames"], 1)

    def test_dev_mode_marks_chat_and_screen_requests_no_memory(self):
        ok, err = self.app.update_settings({"dev_mode": True, "screen.proactive": True})
        self.assertTrue(ok, err)
        self.assertTrue(self.fake.no_memory_calls)
        self.assertIs(self.fake.no_memory_calls[-1], True)
        self.assertTrue(self.app._build_turn_request("你好")["no_memory"])
        ok, err = self.app.screen_start()
        self.assertTrue(ok, err)
        self.app._screen["session_started_at"] = self.app._now() - 3000
        self.assertTrue(self.app.submit_screen_frame(IMAGE, changed=True)[0])
        deadline = time.time() + 2
        while time.time() < deadline and not self.fake.calls:
            time.sleep(0.02)
        self.assertTrue(self.fake.calls)
        self.assertTrue(self.fake.calls[0]["no_memory"])
        ok, err = self.app.update_settings({"dev_mode": False})
        self.assertTrue(ok, err)
        self.assertIs(self.fake.no_memory_calls[-1], False)

    def test_dev_mode_sync_failure_is_pending_and_retried(self):
        clock = {"now": 1000}
        app = ChunfengApp(
            db_path=":memory:",
            brain=PlaceholderBrain(),
            device_backend="none",
            scheduler=False,
            now_ms=1000,
            clock=lambda: clock["now"],
        )
        self.addCleanup(app.shutdown)
        fake = FlakySurfCore()
        app.surfcore_client = fake
        ok, err = app.update_settings({"age_confirmed": True, "dev_mode": True})
        self.assertTrue(ok, err)
        status = app.debug_info()["surfcore"]["no_memory"]
        self.assertTrue(status["pending"])
        self.assertFalse(status["in_sync"])
        self.assertEqual(status["desired"], True)
        self.assertEqual(fake.no_memory_calls, [])

        # 同一时刻不重复请求；5 秒后在下一次请求前重试成功。
        app._retry_surfcore_no_memory_if_pending()
        self.assertEqual(fake.no_memory_calls, [])
        clock["now"] = 7000
        app._brain_turn_with_retry({"user_text": "触发一次请求前重试"})
        self.assertEqual(fake.no_memory_calls, [True])
        status = app.debug_info()["surfcore"]["no_memory"]
        self.assertFalse(status["pending"])
        self.assertTrue(status["in_sync"])
        self.assertEqual(status["synced"], True)
        self.assertEqual(status["error"], "")


if __name__ == "__main__":
    unittest.main()
