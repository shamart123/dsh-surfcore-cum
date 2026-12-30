import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")

from chunfeng_m5.app import ChunfengApp


class FakeClient:
    def __init__(self):
        self.sent = []
        self.closed = False

    def send_json(self, obj):
        self.sent.append(obj)

    def close(self):
        self.closed = True


def envelope(mtype, payload, mid="c1", ts=1000):
    return {"v": 1, "type": mtype, "id": mid, "ts": ts, "payload": payload}


def wait_until(fn, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if fn():
            return True
        time.sleep(0.01)
    return fn()


class AppTests(unittest.TestCase):
    def make_app(self, confirm_age=True, **kwargs):
        app = ChunfengApp(db_path=":memory:", scheduler=False, now_ms=1000, clock=lambda: 1000, **kwargs)
        self.addCleanup(app.shutdown)
        if confirm_age:
            ok, err = app.update_settings({"age_confirmed": True})
            self.assertTrue(ok, err)
        return app

    def test_mock_connects_and_settings(self):
        app = self.make_app()
        self.assertEqual(app.machine.state, "connected")
        self.assertTrue(app.device_state()["connected"])
        ok, err = app.update_settings({"age_confirmed": True})
        self.assertTrue(ok, err)
        self.assertIs(app.store.get_setting("age_confirmed"), True)
        ok, err = app.update_settings({"age_confirmed": "yes"})
        self.assertFalse(ok)
        ok, err = app.update_settings({"brain.provider": "bad"})
        self.assertFalse(ok)
        theme = {"preset": "custom", "bg": "#0b0a0f", "accent": "#82b7ff", "text": "#f3ebe4"}
        ok, err = app.update_settings({"theme": theme})
        self.assertTrue(ok, err)
        self.assertEqual(json.loads(app.store.get_setting("theme")), theme)
        ok, err = app.update_settings({"theme": "night"})
        self.assertTrue(ok, err)
        self.assertEqual(app.store.get_setting("theme"), "night")
        self.assertEqual(app.settings_payload()["settings"]["portrait"], "placeholder")
        ok, err = app.update_settings({"portrait": "deepseek-maid"})
        self.assertTrue(ok, err)
        self.assertEqual(app.store.get_setting("portrait"), "deepseek-maid")
        ok, err = app.update_settings({"portrait": "fish-2"})
        self.assertFalse(ok)
        ok, err = app.update_settings({"dev_mode": True})
        self.assertTrue(ok, err)
        self.assertIs(app.store.get_setting("dev_mode"), True)
        self.assertIs(app.settings_payload()["settings"]["dev_mode"], True)
        for bad in (
            {"theme": {"preset": "custom", "bg": "red", "accent": "#82b7ff", "text": "#f3ebe4"}},
            {"theme": {"preset": "neon", "bg": "#0b0a0f", "accent": "#82b7ff", "text": "#f3ebe4"}},
            {"theme": {"preset": "custom", "extra": 1}},
            {"theme": 123},
        ):
            ok, err = app.update_settings(bad)
            self.assertFalse(ok)
        info = app.debug_info()
        self.assertEqual(info["snapshot"]["state"], "connected")
        self.assertIn("audit", info)
        self.assertIn("pending_events", info)

    def test_update_settings_is_atomic_on_validation_failure(self):
        app = self.make_app()
        app.update_settings({"theme": "night", "portrait": "deepseek-maid"})
        ok, err = app.update_settings({
            "theme": "ocean",
            "portrait": "deepseek-maid",
            "dev_mode": True,
            "model.base_url": "ftp://invalid",
        })
        self.assertFalse(ok)
        self.assertIn("model.base_url", err)
        self.assertEqual(app.store.get_setting("theme"), "night")
        self.assertEqual(app.store.get_setting("portrait"), "deepseek-maid")
        self.assertIsNot(app.store.get_setting("dev_mode"), True)

    def test_chat_text_reaches_brain_and_never_stops_device(self):
        app = self.make_app()
        client = FakeClient()
        app.add_client(client)
        app.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1"))
        self.assertEqual(app.machine.state, "active")
        app.handle_envelope(envelope("chat.send", {"text": "开始"}, "c2", ts=1001))
        self.assertTrue(wait_until(lambda: any(m["role"] == "assistant" for m in app.history())))
        self.assertEqual(app.machine.state, "active")
        self.assertEqual(app.machine.outputs["vibration"], 12)
        roles = [m["role"] for m in app.history()]
        self.assertEqual(roles, ["user", "assistant"])

        app.handle_envelope(envelope("chat.send", {"text": "停"}, "c3", ts=1002))
        self.assertTrue(wait_until(lambda: len(app.history()) == 4))
        self.assertEqual(app.machine.state, "active")
        self.assertEqual(app.machine.outputs["vibration"], 12)
        self.assertEqual(app.machine.outputs["suction"], 0)
        self.assertEqual(app.history()[-2]["text"], "停")
        self.assertIn("我在呢", app.history()[-1]["text"])

    def test_resume_returns_connected_without_cooldown(self):
        app = self.make_app(caps={"cooldown_ms": 1200000})
        app.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1"))
        app.handle_envelope(envelope("stop.request", {"source": "button"}, "c2", ts=1001))
        self.assertEqual(app.machine.state, "stopped")
        app.handle_envelope(envelope("session.resume", {}, "c3", ts=1002))
        self.assertEqual(app.machine.state, "connected")
        app.handle_envelope(envelope("chat.send", {"text": "还在吗"}, "c4", ts=1003))
        self.assertTrue(
            wait_until(
                lambda: any(
                    m["role"] == "assistant" and "接上了" in m["text"]
                    for m in app.history()
                )
            )
        )
        self.assertEqual(app.machine.state, "connected")
        app.tick(1202000)  # stop.at=1001, cooldown 20 分钟 → 1201001 到点
        self.assertEqual(app.machine.state, "connected")

    def test_ui_disconnect_does_not_stop_active(self):
        app = self.make_app()
        client = FakeClient()
        app.add_client(client)
        app.handle_envelope(envelope("session.start", {"controller": "manual"}, "s1"))
        self.assertEqual(app.machine.state, "active")
        app.remove_client(client)
        self.assertEqual(app.machine.state, "active")
        self.assertIsNone(app.machine.stop)

    def test_hotkey_is_disabled(self):
        app = self.make_app(mock=False)
        self.assertEqual(app.machine.state, "idle")
        self.assertFalse(app.post_mock("connect"))
        self.assertFalse(app.post_mock("hotkey"))
        self.assertEqual(app.machine.state, "idle")
        self.assertEqual(app.machine.audit, [])

    def test_tick_without_output_does_not_stop_for_session_cap(self):
        app = self.make_app(caps={"session_cap_ms": 1000, "cooldown_ms": 500})
        app.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1"))
        app.tick(2000)
        self.assertEqual(app.machine.state, "active")
        self.assertIsNone(app.machine.stop)

    def test_session_cap_stops_active_output_and_requires_manual_resume(self):
        app = self.make_app(caps={"session_cap_ms": 1000, "cooldown_ms": 0})
        app.handle_envelope(envelope("session.start", {"controller": "manual"}, "s1"))
        app.machine.queue.append({"kind": "vibration", "level": 10, "duration_ms": 1000})
        app.tick(1000)
        app.tick(2000)
        self.assertEqual(app.machine.state, "stopped")
        self.assertEqual(app.machine.stop["reason"], "session_cap")
        self.assertEqual(app.machine.outputs, {"vibration": 0, "suction": 0})
        self.assertEqual(app.machine.last_error, None)
        app.handle_envelope(envelope("session.start", {"controller": "ai"}, "s2"))
        self.assertEqual(app.machine.state, "stopped")
        self.assertEqual(app.machine.last_error, "must_resume_first")
        app.handle_envelope(envelope("session.resume", {}, "r1"))
        self.assertEqual(app.machine.state, "connected")

    def test_session_usage_timer_broadcast_uses_machine_elapsed(self):
        app = self.make_app(caps={"session_cap_ms": 10000, "cooldown_ms": 0})
        client = FakeClient()
        app.clients.add(client)
        app.handle_envelope(envelope("session.start", {"controller": "manual"}, "s1", ts=1000))
        app.machine.queue.append({"kind": "vibration", "level": 10, "duration_ms": 5000})
        app.tick(2000)
        snapshots = [m for m in client.sent if m.get("type") == "state.snapshot"]
        self.assertTrue(snapshots)
        self.assertIn("elapsed_ms", snapshots[-1]["payload"]["session"])

    def test_same_timestamp_button_stop_priority_through_app_queue(self):
        app = self.make_app()
        app.queue.submit_batch([
            {"event": "message", "data": envelope("session.start", {"controller": "ai"}, "s1", ts=1000), "ts": 1000},
            {"event": "message", "data": envelope("stop.request", {"source": "button"}, "stop", ts=1000), "ts": 1000},
        ])
        app.queue.drain()
        app._flush_locked()
        self.assertEqual(app.machine.state, "stopped")
        self.assertEqual(app.machine.stop["reason"], "button")
        self.assertTrue(any(e["payload"].get("state") == "stopped" for e in app.store.session_events()))

    def test_persistence_across_instances(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "m3.db")
            app1 = ChunfengApp(db_path=db, scheduler=False, now_ms=1000, clock=lambda: 1000)
            self.addCleanup(app1.shutdown)
            app1.update_settings({"age_confirmed": True})
            app1.handle_envelope(envelope("chat.send", {"text": "第一轮"}, "c1"))
            self.assertTrue(wait_until(lambda: any(m["role"] == "assistant" for m in app1.history())))
            app1.shutdown()
            app2 = ChunfengApp(db_path=db, scheduler=False, now_ms=2000, clock=lambda: 2000)
            self.addCleanup(app2.shutdown)
            self.assertEqual(app2.machine.state, "connected")  # Mock 重连后回到连接态
            self.assertIs(app2.store.get_setting("age_confirmed"), True)
            app2.handle_envelope(envelope("chat.send", {"text": "第二轮"}, "c2"))
            self.assertTrue(wait_until(lambda: any(m["text"] == "第二轮" for m in app2.history())))
            self.assertTrue(wait_until(lambda: len(app2.history()) == 4))
            self.assertEqual(len(app2.history()), 4)
            ids = [m["message_id"] for m in app2.history()]
            self.assertEqual(len(ids), len(set(ids)))
            app2.shutdown()
            con = sqlite3.connect(db)
            try:
                count = con.execute("select count(*) from messages").fetchone()[0]
            finally:
                con.close()
            self.assertEqual(count, 4)

    def test_session_ids_do_not_repeat_across_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "restart-session.db")
            app1 = ChunfengApp(db_path=db, scheduler=False, now_ms=1000, clock=lambda: 1000)
            self.addCleanup(app1.shutdown)
            app1.update_settings({"age_confirmed": True})
            app1.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1", ts=1000))
            self.assertEqual(app1.machine.state, "active")
            first_id = app1.machine.session["id"]
            app1.shutdown()

            con = sqlite3.connect(db)
            con.row_factory = sqlite3.Row
            try:
                first_row = dict(con.execute("SELECT * FROM sessions WHERE id=?", (first_id,)).fetchone())
            finally:
                con.close()
            self.assertEqual(first_row["status"], "ended")
            self.assertEqual(first_row["stop_reason"], "system")

            app2 = ChunfengApp(db_path=db, scheduler=False, now_ms=2000, clock=lambda: 2000)
            self.addCleanup(app2.shutdown)
            self.assertEqual(app2.machine.state, "stopped")
            app2.handle_envelope(envelope("session.resume", {}, "r1", ts=2000))
            self.assertEqual(app2.machine.state, "connected")
            app2.handle_envelope(envelope("session.start", {"controller": "ai"}, "s2", ts=2000))
            self.assertEqual(app2.machine.state, "active")
            second_id = app2.machine.session["id"]
            self.assertNotEqual(second_id, first_id)
            app2.shutdown()

            con = sqlite3.connect(db)
            con.row_factory = sqlite3.Row
            try:
                rows = [dict(row) for row in con.execute("SELECT * FROM sessions ORDER BY id")]
                old = dict(con.execute("SELECT * FROM sessions WHERE id=?", (first_id,)).fetchone())
                new = dict(con.execute("SELECT * FROM sessions WHERE id=?", (second_id,)).fetchone())
            finally:
                con.close()
            self.assertEqual(len(rows), 2)
            self.assertEqual(old, first_row)
            self.assertEqual(new["status"], "ended")
            self.assertEqual(new["stop_reason"], "system")

    def test_age_gate_is_enforced_by_backend(self):
        app = self.make_app(confirm_age=False)
        client = FakeClient()
        app.add_client(client)
        app.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1"))
        self.assertEqual(app.machine.state, "connected")
        app.handle_envelope(envelope("chat.send", {"text": "你好"}, "c2"))
        self.assertEqual(app.history(), [])
        errors = [m for m in client.sent if m.get("type") == "error"]
        self.assertTrue(errors)
        self.assertEqual(errors[-1]["payload"]["code"], "invalid_state")
        app.update_settings({"age_confirmed": True})
        app.handle_envelope(envelope("session.start", {"controller": "ai"}, "s3"))
        self.assertEqual(app.machine.state, "active")

    def test_stopped_persists_and_resume_goes_connected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "state.db")
            app1 = ChunfengApp(
                db_path=db, caps={"cooldown_ms": 1200000}, scheduler=False, now_ms=1000, clock=lambda: 1000
            )
            self.addCleanup(app1.shutdown)
            app1.update_settings({"age_confirmed": True})
            app1.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1", ts=1000))
            app1.handle_envelope(envelope("stop.request", {"source": "button"}, "c2", ts=1001))
            app1.shutdown()

            app2 = ChunfengApp(db_path=db, scheduler=False, now_ms=61001, clock=lambda: 61001)
            self.addCleanup(app2.shutdown)
            self.assertEqual(app2.machine.state, "stopped")
            self.assertEqual(app2.machine.stop["reason"], "button")
            app2.handle_envelope(envelope("session.start", {"controller": "ai"}, "s2", ts=61001))
            self.assertEqual(app2.machine.state, "stopped")
            app2.handle_envelope(envelope("session.resume", {}, "s3", ts=61001))
            self.assertEqual(app2.machine.state, "connected")
            app2.shutdown()

    def test_stopped_state_and_reason_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "stopped.db")
            app1 = ChunfengApp(db_path=db, scheduler=False, now_ms=1000, clock=lambda: 1000)
            self.addCleanup(app1.shutdown)
            app1.update_settings({"age_confirmed": True})
            app1.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1", ts=1000))
            app1.handle_envelope(envelope("stop.request", {"source": "button"}, "c2", ts=1001))
            app1.shutdown()
            app2 = ChunfengApp(db_path=db, scheduler=False, now_ms=5000, clock=lambda: 5000)
            self.addCleanup(app2.shutdown)
            self.assertEqual(app2.machine.state, "stopped")
            self.assertEqual(app2.machine.stop["reason"], "button")
            self.assertEqual(app2.machine.stop["at"], 1000)
            app2.handle_envelope(envelope("session.start", {"controller": "ai"}, "s2", ts=5000))
            self.assertEqual(app2.machine.state, "stopped")
            app2.handle_envelope(envelope("session.resume", {}, "s3", ts=5000))
            self.assertEqual(app2.machine.state, "connected")
            app2.shutdown()

    def test_ambiguous_phrases_reach_brain_without_keyword_stop(self):
        app = self.make_app()
        client = FakeClient()
        app.add_client(client)
        app.handle_envelope(envelope("session.start", {"controller": "ai"}, "s1"))
        for idx, text in enumerate(("别, 我想全射给你", "不要拔", "不要停"), start=1):
            before = len(app.history())
            app.handle_envelope(envelope("chat.send", {"text": text}, f"c{idx}", ts=1000 + idx))
            self.assertTrue(
                wait_until(lambda: len(app.history()) >= before + 2),
                f"text was swallowed: {text}",
            )
            self.assertEqual(app.machine.state, "active", text)

    def test_shutdown_active_stops_with_system_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "shutdown.db")
            app1 = ChunfengApp(db_path=db, scheduler=False, now_ms=1000, clock=lambda: 1000)
            self.addCleanup(app1.shutdown)
            app1.update_settings({"age_confirmed": True})
            app1.handle_envelope(envelope("session.start", {"controller": "manual"}, "s1", ts=1000))
            app1.shutdown()
            self.assertEqual(app1.machine.state, "stopped")
            self.assertEqual(app1.machine.stop["reason"], "system")
            con = sqlite3.connect(db)
            try:
                row = con.execute("select status, stop_reason from sessions").fetchone()
                audits = con.execute("select count(*) from audit_log where reason='system'").fetchone()[0]
            finally:
                con.close()
            self.assertEqual(row, ("ended", "system"))
            self.assertEqual(audits, 1)
            app2 = ChunfengApp(db_path=db, scheduler=False, now_ms=2000, clock=lambda: 2000)
            self.addCleanup(app2.shutdown)
            self.assertEqual(app2.machine.state, "stopped")
            self.assertEqual(app2.machine.stop["reason"], "system")
            con = sqlite3.connect(db)
            try:
                audits2 = con.execute("select count(*) from audit_log where reason='system'").fetchone()[0]
            finally:
                con.close()
            self.assertEqual(audits2, 1)
            app2.shutdown()

    def test_crash_active_state_is_recovered_as_system_stop(self):
        from chunfeng_m5.store import AppStore

        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "crash.db")
            store = AppStore(db)
            store.ensure_defaults(1000)
            store.record_transition(
                1000,
                "session.start",
                {
                    "state": "active",
                    "session": {"id": "session-crash-1", "started_at": 1000, "cap_ms": 1200000},
                    "control_owner": "ai",
                    "stop": None,
                    "cooldown_until": None,
                    "device_connected": True,
                },
                (),
            )
            store.set_setting("runtime.session", {"state": "active", "stop": None, "cooldown_until": None})
            store.close()
            app = ChunfengApp(db_path=db, scheduler=False, now_ms=2000, clock=lambda: 2000)
            self.addCleanup(app.shutdown)
            self.assertEqual(app.machine.state, "stopped")
            self.assertEqual(app.machine.stop["reason"], "system")
            self.assertEqual(app.store.audit_entries(10)[0]["reason"], "system")
            events = app.store.session_events(10)
            self.assertTrue(any(e["payload"].get("state") == "stopped" for e in events))
            con = sqlite3.connect(db)
            try:
                row = con.execute("select status, stop_reason from sessions where id='session-crash-1'").fetchone()
            finally:
                con.close()
            self.assertEqual(row, ("ended", "system"))
            app.shutdown()


if __name__ == "__main__":
    unittest.main()
