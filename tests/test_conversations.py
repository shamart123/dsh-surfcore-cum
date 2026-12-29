import json
import os
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")

from chunfeng_core.protocol import validate_inbound
from chunfeng_m5.app import ChunfengApp
from chunfeng_m5.server import LocalServer


class ClearRecorder:
    def __init__(self):
        self.calls = []

    def clear_history(self, carrier="chunfeng", session_id=""):
        self.calls.append((carrier, session_id))
        return {"ok": True}


class ConversationAppTests(unittest.TestCase):
    def setUp(self):
        self.app = ChunfengApp(db_path=":memory:", scheduler=False)
        self.a = self.app.store.conversation_id()

    def tearDown(self):
        self.app.shutdown()

    def _branch(self, title: str) -> int:
        return int(self.app.create_conversation(title)["id"])

    def test_branches_have_isolated_history_and_titles(self):
        b = self._branch("新会话")
        self.assertEqual(int(self.app._active_conversation_id), b)
        self.app.store.add_message("a-u", "user", "第一条消息 A", 1000, self.a)
        self.app.store.add_message("a-a", "assistant", "回复 A", 1001, self.a)
        self.app.store.add_message("b-u", "user", "第一条消息 B", 2000, b)
        self.assertEqual([m["text"] for m in self.app.history(50, self.a)], ["第一条消息 A", "回复 A"])
        self.assertEqual([m["text"] for m in self.app.history(50, b)], ["第一条消息 B"])
        titles = {c["id"]: c["title"] for c in self.app.store.list_conversations()}
        self.assertEqual(titles[self.a], "第一条消息 A")
        self.assertEqual(titles[b], "第一条消息 B")
        self.assertEqual(self.app.rename_conversation(b, "自定义分支")["title"], "自定义分支")
        self.assertIsNone(self.app.select_conversation(99999))

    def test_select_persists_active_branch(self):
        b = self._branch("分支 B")
        self.app.select_conversation(self.a)
        self.assertEqual(self.app.store.get_setting("conversation.active_id"), self.a)
        self.app.select_conversation(b)
        self.assertEqual(self.app.store.get_setting("conversation.active_id"), b)

    def test_clear_history_targets_only_selected_branch_and_session_key(self):
        b = self._branch("分支 B")
        self.app.store.add_message("a-u", "user", "保留 A", 1000, self.a)
        self.app.store.add_message("b-u", "user", "清空 B", 2000, b)
        recorder = ClearRecorder()
        self.app.surfcore_client = recorder
        removed = self.app.clear_history(b)
        self.assertEqual(removed, 1)
        self.assertEqual([m["text"] for m in self.app.history(50, b)], [])
        self.assertEqual([m["text"] for m in self.app.history(50, self.a)], ["保留 A"])
        session_key = self.app.store.session_key_for(b)
        self.assertTrue(session_key)
        self.assertEqual(recorder.calls, [("chunfeng", session_key)])

    def test_delete_branch_clears_its_surfcore_session_and_keeps_other_branch(self):
        b = self._branch("分支 B")
        self.app.store.add_message("a-u", "user", "保留 A", 1000, self.a)
        self.app.store.add_message("b-u", "user", "删除 B", 2000, b)
        first_key = self.app.store.session_key_for(self.a)
        recorder = ClearRecorder()
        self.app.surfcore_client = recorder
        result = self.app.delete_conversation(self.a)
        self.assertEqual(result["deleted_id"], self.a)
        self.assertEqual(result["active_conversation_id"], b)
        self.assertEqual([m["text"] for m in self.app.history(50, b)], ["删除 B"])
        self.assertEqual(recorder.calls, [("chunfeng", first_key)])
        self.assertNotIn("保留 A", [m["text"] for m in self.app.history(50, b)])

    def test_delete_last_branch_creates_replacement_and_clear_missing_raises(self):
        result = self.app.delete_conversation(self.a)
        self.assertIsNotNone(result["replacement"])
        self.assertNotEqual(result["replacement"]["id"], self.a)
        self.assertEqual(result["active_conversation_id"], result["replacement"]["id"])
        with self.assertRaises(KeyError):
            self.app.clear_history(self.a)


class ProtocolConversationTests(unittest.TestCase):
    def test_chat_send_optional_conversation_id_validation(self):
        def message(payload):
            return {"v": 1, "type": "chat.send", "id": "x1", "ts": 1, "payload": payload}

        self.assertEqual(validate_inbound(message({"text": "hi"})), (True, ""))
        self.assertEqual(validate_inbound(message({"text": "hi", "conversation_id": 3})), (True, ""))
        self.assertFalse(validate_inbound(message({"text": "hi", "conversation_id": 0}))[0])
        self.assertFalse(validate_inbound(message({"text": "hi", "conversation_id": "3"}))[0])


class ConversationServerTests(unittest.TestCase):
    def setUp(self):
        self.app = ChunfengApp(db_path=":memory:", scheduler=False)
        self.app.update_settings({"age_confirmed": True})
        self.server = LocalServer(self.app, host="127.0.0.1", port=0).start()
        self.base = f"http://127.0.0.1:{self.server.port}"

    def tearDown(self):
        self.server.stop()
        self.app.shutdown()

    def get(self, path):
        with urlopen(self.base + path, timeout=4) as res:
            return res.status, json.loads(res.read().decode("utf-8"))

    def post(self, path, obj):
        req = Request(
            self.base + path,
            data=json.dumps(obj).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=4) as res:
            return res.status, json.loads(res.read().decode("utf-8"))

    def test_conversation_api_create_select_history_clear_delete(self):
        status, initial = self.get("/api/conversations")
        self.assertEqual(status, 200)
        first_id = initial["active_conversation_id"]
        self.app.store.add_message("m1", "user", "第一分支", 1000, first_id)

        status, created = self.post("/api/conversations", {"action": "create", "title": "第二分支"})
        self.assertEqual(status, 200)
        second_id = created["conversation"]["id"]
        self.assertEqual(created["active_conversation_id"], second_id)
        self.app.store.add_message("m2", "user", "第二分支消息", 2000, second_id)

        status, hist_first = self.get(f"/api/history?limit=50&conversation_id={first_id}")
        self.assertEqual(status, 200)
        self.assertEqual([m["text"] for m in hist_first["messages"]], ["第一分支"])
        self.assertEqual(hist_first["conversation_id"], first_id)
        status, hist_second = self.get("/api/history?limit=50")
        self.assertEqual([m["text"] for m in hist_second["messages"]], ["第二分支消息"])

        status, selected = self.post("/api/conversations", {"action": "select", "conversation_id": first_id})
        self.assertEqual(status, 200)
        self.assertEqual(selected["active_conversation_id"], first_id)

        status, renamed = self.post(
            "/api/conversations", {"action": "rename", "conversation_id": first_id, "title": "改名分支"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(renamed["conversation"]["title"], "改名分支")

        status, cleared = self.post("/api/history/clear", {"conversation_id": first_id})
        self.assertEqual(status, 200)
        self.assertEqual(cleared["count"], 1)
        _, first_after = self.get(f"/api/history?limit=50&conversation_id={first_id}")
        _, second_after = self.get(f"/api/history?limit=50&conversation_id={second_id}")
        self.assertEqual(first_after["messages"], [])
        self.assertEqual([m["text"] for m in second_after["messages"]], ["第二分支消息"])

        status, deleted = self.post("/api/conversations", {"action": "delete", "conversation_id": first_id})
        self.assertEqual(status, 200)
        self.assertEqual(deleted["deleted_id"], first_id)
        self.assertNotIn(first_id, [c["id"] for c in deleted["conversations"]])
        self.assertIn(second_id, [c["id"] for c in deleted["conversations"]])

    def test_state_and_page_expose_conversation_ui(self):
        status, state = self.get("/api/state")
        self.assertEqual(status, 200)
        self.assertIn("conversations", state)
        with urlopen(self.base + "/", timeout=4) as res:
            html = res.read().decode("utf-8")
        self.assertIn("conversationSidebar", html)
        self.assertIn("newConversationBtn", html)
        self.assertIn("exportConversationTxt", html)
        self.assertIn("exportConversationJson", html)
        with urlopen(self.base + "/static/app.js", timeout=4) as res:
            js = res.read().decode("utf-8")
        self.assertIn("loadConversations", js)
        self.assertIn("conversation_id", js)
        self.assertIn("exportCurrentConversation", js)

    def test_export_current_conversation_txt_and_json(self):
        self.app.store.add_message("e1", "user", "导出测试用户消息", 1000, self.app._active_conversation_id)
        self.app.store.add_message("e2", "assistant", "导出测试助手回复", 2000, self.app._active_conversation_id)
        with urlopen(self.base + "/api/conversation/export?format=json", timeout=4) as res:
            self.assertEqual(res.status, 200)
            self.assertIn("application/json", res.headers.get("Content-Type"))
            self.assertIn("chunfeng-conversation-", res.headers.get("Content-Disposition", ""))
            payload = json.loads(res.read().decode("utf-8"))
        self.assertEqual(payload["conversation"]["message_count"], 2)
        self.assertEqual([m["role"] for m in payload["messages"]], ["user", "assistant"])
        self.assertEqual(payload["messages"][0]["text"], "导出测试用户消息")
        with urlopen(self.base + "/api/conversation/export?format=txt", timeout=4) as res:
            self.assertEqual(res.status, 200)
            self.assertIn("text/plain", res.headers.get("Content-Type"))
            body = res.read().decode("utf-8")
        self.assertIn("春风·伴侣 · 对话导出", body)
        self.assertIn("用户", body)
        self.assertIn("导出测试助手回复", body)

    def test_export_rejects_bad_format_and_missing_conversation(self):
        with self.assertRaises(HTTPError) as bad_format:
            urlopen(self.base + "/api/conversation/export?format=html", timeout=4)
        self.assertEqual(bad_format.exception.code, 400)
        bad_format.exception.close()
        with self.assertRaises(HTTPError) as missing:
            urlopen(self.base + "/api/conversation/export?conversation_id=99999", timeout=4)
        self.assertEqual(missing.exception.code, 404)
        missing.exception.close()


if __name__ == "__main__":
    unittest.main()
