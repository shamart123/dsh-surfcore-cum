"""M5 SurfCore 第三载体：真实本机 HTTP 假宿主验证发现、对话、记忆/人格来源与路由。"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")

from chunfeng_m5.app import ChunfengApp
from chunfeng_m5.surfcore import SurfCoreBrain, SurfCoreClient, SurfCoreError, salvage_raw_json_reply


class FakeSurfCoreHandler(BaseHTTPRequestHandler):
    token = "test-token"
    requests: list[tuple[str, str, dict]] = []
    reply_text = "SurfCore 的回复：先坐稳，别逞强。"

    def log_message(self, *args):  # noqa: D401
        return

    def _json(self, status: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        type(self).requests.append(("GET", self.path, {}))
        if self.headers.get("x-pet-token") != self.token:
            self._json(401, {"ok": False, "error": "bad token"})
            return
        if self.path.startswith("/dsh-surfcore/pet-api/status"):
            self._json(
                200,
                {
                    "ok": True,
                    "carrier": "chunfeng",
                    "role": {"id": "dfy", "name": "大肥鱼"},
                    "presence": {"online": True},
                    "chat": {"enabled": True},
                },
            )
            return
        if self.path.startswith("/dsh-surfcore/pet-api/events"):
            if "since=" in self.path:
                self._json(
                    200,
                    {
                        "ok": True,
                        "cursor": 5,
                        "events": [
                            {
                                "id": "evt-1",
                                "type": "proactive",
                                "carrier": "chunfeng",
                                "text": "主动来一句：别老盯着屏幕，抬头。",
                                "modality": "text",
                            }
                        ],
                    },
                )
            else:
                self._json(200, {"ok": True, "cursor": 5, "events": []})
            return
        self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            body = {}
        type(self).requests.append(("POST", self.path, body))
        if self.headers.get("x-pet-token") != self.token:
            self._json(401, {"ok": False, "error": "bad token"})
            return
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            self._json(415, {"ok": False, "error": "bad content type"})
            return
        if self.path == "/dsh-surfcore/pet-api/chat":
            if body.get("carrier") != "chunfeng" or body.get("structured") is not True:
                self._json(400, {"ok": False, "error": "bad carrier/structured"})
                return
            self._json(
                200,
                {
                    "ok": True,
                    "carrier": "chunfeng",
                    "reply": {"id": "m-1", "role": "assistant", "text": self.reply_text},
                    "device_intents": [
                        {"kind": "vibration", "level": 6, "duration_ms": 500}
                    ],
                },
            )
            return
        if self.path == "/dsh-surfcore/pet-api/memory/import":
            if body.get("carrier") != "chunfeng" or not isinstance(body.get("messages"), list):
                self._json(400, {"ok": False, "error": "bad import payload"})
                return
            messages = body["messages"]
            self._json(
                200,
                {
                    "ok": True,
                    "messages": len(messages),
                    "skipped": 0,
                    "events": len(messages) * 2,
                    "added": len(messages),
                    "noMemory": True,
                },
            )
            return
        self._json(404, {"ok": False, "error": "not found"})


class _StubBrain:
    def describe(self) -> dict:
        return {"provider_id": "builtin", "display_name": "stub", "available": True, "detail": "stub"}

    def turn(self, request: dict) -> dict:
        return {"reply": "stub", "device_intents": []}


class SurfCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeSurfCoreHandler.requests = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeSurfCoreHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.host_path = Path(self.tmp.name) / "host.json"
        self.host_path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "baseUrl": f"http://127.0.0.1:{self.server.server_port}",
                    "api": "/dsh-surfcore/pet-api",
                    "token": FakeSurfCoreHandler.token,
                    "pluginVersion": "0.8.9",
                }
            ),
            encoding="utf-8",
        )
        self.client = SurfCoreClient(self.host_path, timeout=5, status_timeout=2, status_ttl_s=0)

    def _write_host(self, **changes) -> None:
        data = {
            "version": 1,
            "baseUrl": f"http://127.0.0.1:{self.server.server_port}",
            "api": "/dsh-surfcore/pet-api",
            "token": FakeSurfCoreHandler.token,
            "pluginVersion": "0.8.9",
        }
        data.update(changes)
        self.host_path.write_text(json.dumps(data), encoding="utf-8")

    def test_host_contract_rejects_old_or_unknown_plugin_version(self) -> None:
        self._write_host(pluginVersion="0.7.9")
        host, error = self.client.resolve_host()
        self.assertIsNone(host)
        self.assertIn("插件版本过旧", error)
        status = self.client.status(fresh=True)
        self.assertFalse(status.get("ok"))
        self.assertIn("插件版本过旧", status.get("error", ""))
        self._write_host(pluginVersion="0.9.0")
        host, error = self.client.resolve_host()
        self.assertIsNone(host)
        self.assertIn("超出已验证范围", error)
        self._write_host(version=2)
        host, error = self.client.resolve_host()
        self.assertIsNone(host)
        self.assertIn("宿主协议版本不兼容", error)
        self._write_host(pluginVersion=None)
        host, error = self.client.resolve_host()
        self.assertIsNone(host)
        self.assertIn("缺少可识别的 pluginVersion", error)

    def test_brain_degrades_explicitly_on_incompatible_host(self) -> None:
        self._write_host(pluginVersion="0.10.0")
        brain = SurfCoreBrain(
            self.client,
            fallback=_StubBrain(),
            setting_getter=lambda key, default=None: "auto" if key == "brain.provider" else default,
        )
        desc = brain.describe()
        self.assertEqual(desc["source"], "builtin")
        self.assertIn("不兼容", desc["detail"])
        with self.assertRaises(SurfCoreError) as ctx:
            SurfCoreBrain(
                self.client,
                fallback=_StubBrain(),
                setting_getter=lambda key, default=None: "surfcore" if key == "brain.provider" else default,
            ).turn({"user_text": "hi"})
        self.assertIn("超出已验证范围", str(ctx.exception))

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def test_client_discovers_host_status_and_chat(self) -> None:
        host = self.client.host()
        self.assertIsNotNone(host)
        status = self.client.status(fresh=True)
        self.assertTrue(status.get("ok"))
        self.assertEqual(status["role"]["name"], "大肥鱼")
        result = self.client.chat({"user_text": "陪我一下", "state": "active", "control_owner": "ai"})
        self.assertEqual(result["reply"], FakeSurfCoreHandler.reply_text)
        self.assertEqual(result["device_intents"][0]["kind"], "vibration")
        posts = [item for item in FakeSurfCoreHandler.requests if item[0] == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][2]["carrier"], "chunfeng")
        self.assertEqual(posts[0][2]["text"], "陪我一下")
        self.assertFalse(posts[0][2].get("transient"))
        self.client.chat({"user_text": "测试事件", "simulation_kind": "connect"})
        self.assertTrue(
            [item for item in FakeSurfCoreHandler.requests if item[0] == "POST"][-1][2].get("transient")
        )
        self.client.chat({"user_text": "开发模式测试", "no_memory": True})
        self.assertTrue(
            [item for item in FakeSurfCoreHandler.requests if item[0] == "POST"][-1][2].get("noMemory")
        )

    def test_raw_json_reply_salvage_for_truncated_structured_output(self) -> None:
        raw = (
            '{"reply":"行，不急。（往椅背上靠回去）\\n\\n'
            '这是一段被截断前的正文。","stage":"回落","device_intents":'
        )
        self.assertEqual(
            salvage_raw_json_reply(raw),
            "行，不急。（往椅背上靠回去）\n\n这是一段被截断前的正文。",
        )
        self.assertEqual(salvage_raw_json_reply('{"stage":"回落"}'), "")

    def test_chat_preserves_dsh_vision_mode_for_screen(self) -> None:
        self.client.chat({
            "user_text": "一起看",
            "state": "connected",
            "screen": {"image": "data:image/png;base64,AAAA"},
            "screen_mode": "reply",
            "vision": {
                "mode": "dsh",
                "base_url": "",
                "model": "",
                "api_key": "",
            },
            "cloud_consent": True,
        })
        post = [item for item in FakeSurfCoreHandler.requests if item[0] == "POST"][-1][2]
        self.assertEqual(post["vision"]["mode"], "dsh")
        self.assertEqual(post["vision"]["base_url"], "")
        self.assertEqual(post["vision"]["model"], "")
        self.assertEqual(post["screenMode"], "reply")
        self.assertEqual(post["cloudConsent"], True)

    def test_auto_routes_brain_and_context_to_surfcore(self) -> None:
        app = ChunfengApp(
            db_path=":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: 1000,
            surfcore_client=self.client,
        )
        try:
            deadline = time.time() + 2
            while time.time() < deadline and not app.brain.describe()["available"]:
                time.sleep(0.02)
            self.assertTrue(app.brain.describe()["available"])
            self.assertEqual(app.brain.describe()["provider_id"], "surfcore")
            context = app.context.describe()
            self.assertEqual(context["persona_source"], "surfcore")
            self.assertEqual(context["memory_source"], "surfcore")
            self.assertIn("大肥鱼", context.get("persona_name", "") or "")

            app.update_settings({"age_confirmed": True})
            app.handle_envelope({"v": 1, "type": "session.start", "id": "s1", "ts": 1000, "payload": {"controller": "ai"}})
            self.assertEqual(app.machine.state, "active")
            app.handle_envelope({"v": 1, "type": "chat.send", "id": "c1", "ts": 1000, "payload": {"text": "开始吧"}})
            deadline = time.time() + 3
            while time.time() < deadline and not any(
                m["role"] == "assistant" and m["text"] == FakeSurfCoreHandler.reply_text
                for m in app.history(50)
            ):
                time.sleep(0.02)
            replies = [m for m in app.history(50) if m["role"] == "assistant"]
            self.assertTrue(replies)
            self.assertEqual(replies[-1]["text"], FakeSurfCoreHandler.reply_text)
        finally:
            app.shutdown()

    def test_only_surfcore_mode_fails_without_silent_fallback(self) -> None:
        missing = SurfCoreClient(Path(self.tmp.name) / "missing.json")
        app = ChunfengApp(
            db_path=":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: 1000,
            surfcore_client=missing,
        )
        try:
            app.update_settings({"brain.provider": "surfcore"})
            self.assertFalse(app.brain.describe()["available"])
            with self.assertRaises(SurfCoreError):
                app.brain.turn({"user_text": "在吗", "device": {}, "state": "idle"})
            app.update_settings({"brain.provider": "builtin"})
            self.assertTrue(app.brain.describe()["available"])
        finally:
            app.shutdown()

    def test_surfcore_idle_proactive_and_empty_followup_payload(self) -> None:
        now = {"t": 1000}
        app = ChunfengApp(
            db_path=":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: now["t"],
            surfcore_client=self.client,
        )
        try:
            deadline = time.time() + 2
            while time.time() < deadline and not app.brain.describe()["available"]:
                time.sleep(0.02)
            self.assertTrue(app.brain.describe()["available"])
            self.assertTrue(app.update_settings({"age_confirmed": True})[0])
            app._idle_delay_ms = 1000
            app._idle_min_gap_ms = 0
            app._idle_quiet_start_min = 0
            app._idle_quiet_end_min = 0
            app.handle_envelope({"v": 1, "type": "session.start", "id": "s1", "ts": 1000, "payload": {"controller": "ai"}})
            app.handle_envelope({"v": 1, "type": "chat.send", "id": "c1", "ts": 1000, "payload": {"text": "开始吧"}})
            deadline = time.time() + 3
            while time.time() < deadline and not any(m["role"] == "assistant" for m in app.history(50)):
                time.sleep(0.02)

            def chat_posts():
                return [
                    item[2]
                    for item in FakeSurfCoreHandler.requests
                    if item[0] == "POST" and item[1].endswith("/chat")
                ]

            first = chat_posts()[-1]
            self.assertFalse(first.get("followup"))
            self.assertEqual(first.get("followupMode"), "")
            self.assertEqual(first.get("text"), "开始吧")

            now["t"] = 3000
            app.tick(3000)
            deadline = time.time() + 3
            while time.time() < deadline and len(
                [m for m in app.history(50) if m["role"] == "assistant"]
            ) < 2:
                time.sleep(0.02)
            second = chat_posts()[-1]
            self.assertTrue(second.get("followup"))
            self.assertEqual(second.get("followupMode"), "idle")
            self.assertEqual(second.get("text"), "")
            roles = [m["role"] for m in app.history(50)]
            self.assertEqual(roles, ["user", "assistant", "assistant"])
            idle = app.debug_info()["idle_proactive"]
            self.assertIsNone(idle["due_ms"])
            self.assertEqual(idle["count_today"], 1)
        finally:
            app.shutdown()

    def test_client_events_and_app_proactive_display(self) -> None:
        first = self.client.events(wait_ms=0)
        self.assertTrue(first.get("ok"))
        self.assertEqual(first.get("cursor"), 5)
        self.assertEqual(first.get("events"), [])
        second = self.client.events(since=5, wait_ms=1)
        self.assertEqual(second["events"][0]["type"], "proactive")
        self.assertEqual(second["events"][0]["text"], "主动来一句：别老盯着屏幕，抬头。")
        paths = [item[1] for item in FakeSurfCoreHandler.requests if item[0] == "GET"]
        self.assertTrue(any("/events?" in p and "carrier=chunfeng" in p and "since=5" in p for p in paths))

        app = ChunfengApp(
            db_path=":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: 1000,
            surfcore_client=self.client,
        )
        try:
            app.poll_surfcore_events_once()
            self.assertEqual(app._proactive_cursor, 5)
            self.assertEqual(app.history(10), [])
            app.poll_surfcore_events_once()
            messages = app.history(10)
            self.assertEqual(len(messages), 1)
            self.assertEqual(messages[0]["message_id"], "sc-evt-1")
            self.assertEqual(messages[0]["role"], "assistant")
            self.assertIn("主动来一句", messages[0]["text"])
        finally:
            app.shutdown()

    def test_blocked_status_does_not_block_settings_debug_or_stop(self) -> None:
        release = threading.Event()
        entered = threading.Event()
        host = {"base_url": "http://127.0.0.1:1", "api": "/dsh-surfcore/pet-api", "token": "t", "host_file": "x"}

        class BlockingClient:
            def host(self):
                return host

            def status(self, fresh=False):
                entered.set()
                release.wait(3)
                return {"ok": True, "role": {"name": "大肥鱼"}, "persona": "p", "memoryPrompt": "", "purpose": {}}

            def chat(self, payload):
                return {"reply": "x", "device_intents": []}

        app = ChunfengApp(
            db_path=":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: 1000,
            surfcore_client=BlockingClient(),
        )
        try:
            self.assertTrue(entered.wait(1))
            app.update_settings({"age_confirmed": True})
            app.handle_envelope({"v": 1, "type": "session.start", "id": "s1", "ts": 1000, "payload": {"controller": "ai"}})
            self.assertEqual(app.machine.state, "active")
            started = time.time()
            app.settings_payload()
            app.debug_info()
            app.handle_envelope({"v": 1, "type": "stop.request", "id": "st1", "ts": 1001, "payload": {"source": "button"}})
            elapsed = time.time() - started
            self.assertEqual(app.machine.state, "stopped")
            self.assertLess(elapsed, 0.5)
        finally:
            release.set()
            app.shutdown()

    def test_client_and_app_import_full_current_branch_memory_keeps_dev_mode(self) -> None:
        app = ChunfengApp(
            db_path=":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: 1000,
            surfcore_client=self.client,
        )
        try:
            app.store.set_setting("dev_mode", True)
            first = app.create_conversation("导入分支")
            first_id = int(first["id"])
            app.select_conversation(first_id)
            app.store.add_message("u1", "user", "第一句", 1001, first_id)
            app.store.add_message("a1", "assistant", "回你一句", 1002, first_id)
            app.store.add_message("s1", "system", "系统提示不进记忆", 1003, first_id)
            second = app.create_conversation("不要导入")
            second_id = int(second["id"])
            app.store.add_message("u2", "user", "别的分支", 1004, second_id)

            result = app.import_conversation_memory(first_id)
            self.assertTrue(result["ok"])
            self.assertEqual(result["messages"], 2)
            self.assertEqual(result["skipped"], 1)
            self.assertEqual(result["added"], 2)
            self.assertTrue(result["no_memory"])
            self.assertTrue(app.store.get_setting("dev_mode", True))
            imports = [
                item[2] for item in FakeSurfCoreHandler.requests
                if item[0] == "POST" and item[1].endswith("/memory/import")
            ]
            self.assertEqual(len(imports), 1)
            self.assertEqual(imports[0]["carrier"], "chunfeng")
            self.assertEqual(
                imports[0]["messages"],
                [
                    {"role": "user", "text": "第一句", "at": 1001},
                    {"role": "assistant", "text": "回你一句", "at": 1002},
                ],
            )
        finally:
            app.shutdown()

    def test_client_import_memory_reports_surfcore_error(self) -> None:
        with self.assertRaises(SurfCoreError):
            self.client.import_memory([{"role": "user", "text": "x", "at": 1}], "pet")


if __name__ == "__main__":
    unittest.main()
