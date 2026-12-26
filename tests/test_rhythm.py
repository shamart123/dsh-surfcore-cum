import os
import unittest

os.environ.setdefault("CHUNFENG_SURFCORE_DISABLE", "1")

from chunfeng_m5.app import ChunfengApp
from chunfeng_m5.rhythm import RhythmDirector


def envelope(mtype, payload, mid="rhythm-1", ts=1000):
    return {"v": 1, "type": mtype, "id": mid, "ts": ts, "payload": payload}


class RhythmDirectorTests(unittest.TestCase):
    def test_motion_maps_to_bounded_smooth_intensity(self):
        director = RhythmDirector()
        snap = director.update(5.0, True, 1000, max_level=20)
        self.assertEqual(snap["motion"], 1.0)
        self.assertTrue(1 <= snap["intensity"] <= 20)
        self.assertEqual(snap["stage"], "急促")
        first = snap["intensity"]
        for step in range(1, 6):
            snap = director.update(1.0, True, 1000 + step * 800, max_level=20)
        self.assertGreater(snap["intensity"], first)
        self.assertLessEqual(snap["intensity"], 20)

    def test_silent_motion_stays_at_gentle_floor_while_playing(self):
        director = RhythmDirector()
        snap = director.update(0.0, True, 1000, max_level=20)
        self.assertEqual(snap["intensity"], 1)
        self.assertEqual(snap["stage"], "轻缓")

    def test_paused_resets_preview_without_output(self):
        director = RhythmDirector()
        director.update(0.8, True, 1000, max_level=20)
        snap = director.update(0.8, False, 1800, max_level=20)
        self.assertEqual(snap["intensity"], 0)
        self.assertEqual(snap["stage"], "暂停")
        self.assertFalse(snap["playing"])

    def test_invalid_motion_is_rejected(self):
        director = RhythmDirector()
        for bad in (True, "0.5", float("nan"), None):
            with self.assertRaises(ValueError):
                director.update(bad, True, 1000)


class AppRhythmTests(unittest.TestCase):
    def make_app(self):
        clock = {"now": 1000}
        app = ChunfengApp(
            db_path=":memory:",
            scheduler=False,
            now_ms=1000,
            clock=lambda: clock["now"],
        )
        self.addCleanup(app.shutdown)
        ok, err = app.update_settings({"age_confirmed": True})
        self.assertTrue(ok, err)
        return app, clock

    def test_rhythm_waits_for_ai_control_then_drives_vibration(self):
        app, clock = self.make_app()
        self.assertEqual(app.machine.state, "connected")
        ok, state = app.submit_rhythm(0.6, True)
        self.assertTrue(ok)
        self.assertFalse(state["applied"])
        self.assertEqual(state["reason"], "not_started")
        self.assertEqual(app.machine.outputs.get("vibration", 0), 0)

        app.handle_envelope(envelope("session.start", {"controller": "ai"}, "start-1", ts=clock["now"]))
        self.assertEqual(app.machine.control_owner, "ai")
        clock["now"] += 800
        ok, state = app.submit_rhythm(1.0, True)
        self.assertTrue(ok)
        self.assertTrue(state["applied"])
        self.assertEqual(state["reason"], "ok")
        self.assertEqual(state["kind"], "vibration")
        self.assertGreater(app.machine.outputs["vibration"], 0)
        self.assertLessEqual(app.machine.outputs["vibration"], app.machine.caps["max_level"])

        # 第二次节奏更新必须等过最小间隔
        ok, state = app.submit_rhythm(1.0, True)
        self.assertTrue(ok)
        self.assertFalse(state["applied"])
        self.assertEqual(state["reason"], "pacing")

    def test_manual_takeover_invalidates_rhythm_without_any_extra_stop(self):
        app, clock = self.make_app()
        app.handle_envelope(envelope("session.start", {"controller": "ai"}, "start-2", ts=clock["now"]))
        clock["now"] += 800
        ok, state = app.submit_rhythm(0.7, True)
        self.assertTrue(ok and state["applied"])
        app.handle_envelope(envelope("control.set", {"owner": "manual"}, "manual-1", ts=clock["now"]))
        self.assertEqual(app.machine.control_owner, "manual")
        clock["now"] += 800
        ok, state = app.submit_rhythm(0.9, True)
        self.assertTrue(ok)
        self.assertFalse(state["applied"])
        self.assertEqual(state["reason"], "manual")

    def test_stop_button_state_blocks_rhythm_and_pause_does_not_send_zero_intent(self):
        app, clock = self.make_app()
        app.handle_envelope(envelope("session.start", {"controller": "ai"}, "start-3", ts=clock["now"]))
        clock["now"] += 800
        app.submit_rhythm(0.8, True)
        held_before = dict(app.machine.held_intents)
        ok, state = app.submit_rhythm(0.0, False)
        self.assertTrue(ok)
        self.assertFalse(state["applied"])
        self.assertEqual(state["reason"], "paused")
        self.assertEqual(app.machine.held_intents, held_before)
        app.handle_envelope(envelope("stop.request", {"source": "button"}, "stop-1", ts=clock["now"]))
        self.assertEqual(app.machine.state, "stopped")
        clock["now"] += 800
        ok, state = app.submit_rhythm(0.8, True)
        self.assertTrue(ok)
        self.assertFalse(state["applied"])
        self.assertEqual(state["reason"], "stopped")

    def test_invalid_rhythm_payload_is_rejected(self):
        app, _ = self.make_app()
        ok, error = app.submit_rhythm("loud", True)
        self.assertFalse(ok)
        self.assertIn("motion", error)
        self.assertEqual(app.machine.outputs.get("vibration", 0), 0)


if __name__ == "__main__":
    unittest.main()
