import sqlite3
import tempfile
import unittest
from pathlib import Path

from chunfeng_core.machine import SessionMachine
from chunfeng_core.store import SqliteStore


class TestSqliteStore(unittest.TestCase):
    def test_state_changes_and_stop_audit_are_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "chunfeng.db"
            store = SqliteStore(db)
            m = SessionMachine(store=store)
            m.handle_event("device.connected")
            m.handle_event("message", {
                "v": 1, "type": "session.start", "id": "c1", "ts": m.now,
                "payload": {"controller": "ai"},
            })
            m.handle_event("message", {
                "v": 1, "type": "turn.reply", "id": "c2", "ts": m.now,
                "payload": {"reply": "好", "device_intents": [
                    {"kind": "vibration", "level": 10, "duration_ms": 1000}
                ]},
            })
            m.handle_event("message", {
                "v": 1, "type": "stop.request", "id": "c3", "ts": m.now,
                "payload": {"source": "button"},
            })
            self.assertGreaterEqual(len(store.session_events()), 3)
            audits = store.audit_entries()
            self.assertEqual(len(audits), 1)
            self.assertEqual(audits[0]["reason"], "button")
            self.assertEqual(audits[0]["at_ms"], 0)
            event_types = [e["event_type"] for e in store.session_events()]
            self.assertIn("device.connected", event_types)
            self.assertIn("message", event_types)
            store.close()

            reopened = SqliteStore(db)
            self.assertEqual(len(reopened.session_events()), len(event_types))
            self.assertEqual(len(reopened.audit_entries()), 1)
            reopened.close()

    def test_idempotent_stop_still_writes_audit_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteStore(Path(tmp) / "chunfeng.db")
            m = SessionMachine(store=store)
            stop = {"v": 1, "type": "stop.request", "id": "c1", "ts": 0, "payload": {"source": "button"}}
            m.handle_event("message", stop)
            stop["id"] = "c2"
            m.handle_event("message", stop)
            audits = store.audit_entries()
            self.assertEqual([a["reason"] for a in audits], ["button", "button"])
            self.assertEqual(m.stop["reason"], "button")
            store.close()

    def test_restart_starts_idle_and_does_not_auto_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "chunfeng.db"
            store = SqliteStore(db)
            m = SessionMachine(store=store)
            m.handle_event("device.connected")
            m.handle_event("message", {
                "v": 1, "type": "session.start", "id": "c1", "ts": 0,
                "payload": {"controller": "ai"},
            })
            self.assertEqual(m.state, "active")
            store.close()

            store2 = SqliteStore(db)
            restarted = SessionMachine(store=store2)
            self.assertEqual(restarted.state, "idle")
            self.assertIsNone(restarted.session)
            store2.close()

    def test_stop_session_event_and_audit_commit_or_roll_back_together(self):
        store = SqliteStore(":memory:")
        m = SessionMachine(store=store)
        m.handle_event("message", {"v": 1, "type": "stop.request", "id": "c1", "ts": 0, "payload": {"source": "button"}})
        events = store.session_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_type"], "message")
        self.assertEqual(events[0]["payload"]["state"], "stopped")
        self.assertEqual([a["reason"] for a in store.audit_entries()], ["button"])
        store.close()

    def test_audit_write_failure_rolls_back_session_event_too(self):
        store = SqliteStore(":memory:")
        m = SessionMachine(store=store)
        store.conn.execute("DROP TABLE audit_log")
        store.conn.commit()
        with self.assertRaises(sqlite3.OperationalError):
            m.handle_event("message", {"v": 1, "type": "stop.request", "id": "c1", "ts": 0, "payload": {"source": "button"}})
        self.assertEqual(store.session_events(), [])
        store.close()

    def test_session_events_carry_evidence_for_chat_ignored_intents_and_errors(self):
        store = SqliteStore(":memory:")
        m = SessionMachine(store=store)
        m.handle_event("device.connected")
        m.handle_event("message", {"v": 1, "type": "session.start", "id": "c1", "ts": 0,
                                   "payload": {"controller": "ai"}})
        m.handle_event("message", {"v": 1, "type": "chat.send", "id": "c2", "ts": 0,
                                   "payload": {"text": "来"}})
        self.assertEqual(store.session_events()[-1]["event_type"], "message")
        self.assertEqual(store.session_events()[-1]["payload"]["evidence"]["model_calls"], 1)

        m.handle_event("message", {"v": 1, "type": "control.set", "id": "c3", "ts": 0,
                                   "payload": {"owner": "manual"}})
        m.handle_event("turn.reply", {"reply": "好", "device_intents": [
            {"kind": "vibration", "level": 10, "duration_ms": 500}]})
        self.assertEqual(store.session_events()[-1]["event_type"], "turn.reply")
        self.assertEqual(store.session_events()[-1]["payload"]["evidence"]["ignored_intents"], 1)

        m.handle_event("message", {"v": 1, "type": "chat.send", "id": "c4", "ts": 0,
                                   "payload": {"text": "x", "bogus": 1}})
        evidence = store.session_events()[-1]["payload"]["evidence"]
        self.assertEqual(evidence["last_error"], "internal_error")
        self.assertEqual(evidence["error_count"], 1)

        m.handle_event("message", {"v": 1, "type": "stop.request", "id": "c5", "ts": 0, "payload": {"source": "button"}})
        self.assertEqual(store.audit_entries()[-1]["reason"], "button")
        self.assertEqual(store.session_events()[-1]["payload"]["state"], "stopped")
        store.close()


if __name__ == "__main__":
    unittest.main()
