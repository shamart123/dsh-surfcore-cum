import tempfile
import unittest
from pathlib import Path

from chunfeng_m5.store import AppStore


class StoreTests(unittest.TestCase):
    def test_defaults_and_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.db"
            store = AppStore(path)
            store.ensure_defaults(1000)
            settings = store.all_settings()
            self.assertIs(settings["age_confirmed"], False)
            # 正式默认：所有测试/放宽开关都必须关闭；安全上限保持保守值。
            self.assertIs(settings["dev_mode"], False)
            self.assertIs(settings["model.enabled"], False)
            self.assertEqual(settings["brain.provider"], "auto")
            self.assertIs(settings["screen.enabled"], False)
            self.assertNotIn("screen.skip_guard", settings)
            self.assertNotIn("screen.guard_url", settings)
            self.assertNotIn("screen.guard_model", settings)
            self.assertEqual(settings["screen.vision_provider"], "dsh")
            self.assertIs(settings["screen.cloud_consent"], False)
            self.assertEqual(store.get_setting("screen.cloud_consent_for", ""), "")
            self.assertEqual(settings["safe_caps"], {
                "max_level": 20,
                "max_command_ms": 3000,
                "min_interval_ms": 700,
                "session_cap_ms": 1200000,
                "watchdog_ms": 2000,
                "cooldown_ms": 0,
            })
            self.assertEqual(settings["safe_caps"]["cooldown_ms"], 0)
            self.assertEqual(settings["safe_caps"]["max_level"], 20)
            self.assertEqual(store.current_persona()["display_name"], "大肥鱼")
            self.assertGreaterEqual(len(store.list_personas()), 1)
            self.assertEqual(store.device_profiles()[0]["profile_id"], "mock-1")
            tables = {r[0] for r in store.conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            for name in ("users", "session_metrics", "sync_outbox", "sessions", "session_events", "audit_log"):
                self.assertIn(name, tables)
            self.assertIn("device_events", tables)
            store.close()

    def test_session_lifecycle_and_audit(self):
        store = AppStore(":memory:")
        store.ensure_defaults(1000)
        active_payload = {
            "state": "active",
            "control_owner": "ai",
            "session": {"id": "session-1", "started_at": 1000, "cap_ms": 1200000},
            "stop": None,
        }
        store.record_transition(1000, "message", active_payload, ())
        row = store.conn.execute("SELECT * FROM sessions WHERE id='session-1'").fetchone()
        self.assertEqual(row["status"], "active")
        stopped_payload = {
            "state": "stopped",
            "control_owner": None,
            "session": None,
            "stop": {"reason": "button", "at": 1500, "manual_resume_required": True},
        }
        store.record_transition(1500, "message", stopped_payload, (("button", 1500),))
        row = store.conn.execute("SELECT * FROM sessions WHERE id='session-1'").fetchone()
        self.assertEqual(row["status"], "ended")
        self.assertEqual(row["stop_reason"], "button")
        self.assertEqual(row["ended_at"], 1500)
        self.assertEqual(len(store.session_events()), 2)
        self.assertEqual(store.audit_entries()[0]["reason"], "button")
        store.close()

    def test_restart_marks_unfinished_session_system_ended(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "b.db"
            store = AppStore(path)
            store.ensure_defaults(1000)
            store.record_transition(1000, "message", {
                "state": "active",
                "session": {"id": "session-2", "started_at": 1000, "cap_ms": 1200000},
                "stop": None,
            }, ())
            store.close()
            store2 = AppStore(path)
            recovered = store2.recover_interrupted(2000)
            row = store2.conn.execute("SELECT * FROM sessions WHERE id='session-2'").fetchone()
            self.assertEqual(recovered, 1)
            self.assertEqual(row["status"], "ended")
            self.assertEqual(row["stop_reason"], "system")
            self.assertEqual(row["ended_at"], 2000)
            store2.close()

    def test_record_transition_does_not_resurrect_ended_session(self):
        store = AppStore(":memory:")
        store.ensure_defaults(1000)
        active = {
            "state": "active",
            "session": {"id": "session-dup", "started_at": 1000, "cap_ms": 1200000},
            "stop": None,
        }
        store.record_transition(1000, "message", active, ())
        store.record_transition(
            1500,
            "message",
            {
                "state": "stopped",
                "session": None,
                "stop": {"reason": "button", "at": 1500, "manual_resume_required": True},
            },
            (("button", 1500),),
        )
        store.record_transition(2000, "message", active, ())
        row = store.conn.execute("SELECT * FROM sessions WHERE id='session-dup'").fetchone()
        self.assertEqual(row["status"], "ended")
        self.assertEqual(row["stop_reason"], "button")
        self.assertEqual(row["ended_at"], 1500)
        store.close()

    def test_messages_persist_in_order(self):
        store = AppStore(":memory:")
        store.ensure_defaults(1000)
        store.add_message("u-1", "user", "你好", 1000)
        store.add_message("m-1", "assistant", "嗯。", 1100)
        msgs = store.recent_messages(10)
        self.assertEqual([m["message_id"] for m in msgs], ["u-1", "m-1"])
        self.assertEqual(msgs[1]["role"], "assistant")
        store.close()

    def test_device_events_persist_and_return_oldest_first(self):
        store = AppStore(":memory:")
        store.ensure_defaults(1000)
        first = store.add_device_event(1000, "simulated", "connected", {"count": 1})
        second = store.add_device_event(1100, "simulated", "stopped", {"prior_connect_count": 1})
        events = store.device_events(10)
        self.assertEqual([event["id"] for event in events], [first, second])
        self.assertEqual(events[0]["payload"], {"count": 1})
        self.assertEqual(events[1]["kind"], "stopped")
        store.close()


if __name__ == "__main__":
    unittest.main()
