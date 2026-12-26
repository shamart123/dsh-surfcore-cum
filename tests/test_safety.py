import unittest

from chunfeng_device.safety import Limits, SafetyGovernor, TickResult


class TestSafetyGovernor(unittest.TestCase):
    def make(self, watchdog_ms=10000):
        limits = Limits(max_level=20, max_command_ms=3000, min_interval_ms=700)
        return SafetyGovernor(limits, watchdog_ms)

    def test_arm_requires_fresh_heartbeat(self):
        g = self.make()
        self.assertEqual(g.arm(0), (False, "not_armed"))
        g.heartbeat(1000)
        self.assertEqual(g.arm(2000), (True, None))
        # 心跳刚好达到 watchdog_ms 视为过期
        g.heartbeat(10000)
        self.assertEqual(g.arm(20000), (False, "lease_expired"))
        g.heartbeat(20000)
        self.assertEqual(g.arm(20000), (True, None))

    def test_lease_does_not_carry_across_connection(self):
        g = self.make(watchdog_ms=10000)
        g.attach_kinds(["vibration"])
        g.heartbeat(0)
        self.assertEqual(g.arm(0), (True, None))
        g.detach()
        self.assertIsNone(g.last_heartbeat_ms)
        self.assertFalse(g.armed)
        g.attach_kinds(["vibration"])
        self.assertEqual(g.arm(1000), (False, "not_armed"))

    def test_clamps_level_and_duration_then_expires(self):
        g = self.make(watchdog_ms=100000)
        g.heartbeat(0)
        self.assertEqual(g.arm(0), (True, None))
        applied, err = g.validate_set("vibration", 99, 5000, {"vibration", "suction"}, 0)
        self.assertIsNone(err)
        self.assertEqual(applied.level, 20)
        self.assertEqual(applied.duration_ms, 3000)
        self.assertEqual(g.tick(2999), TickResult())
        self.assertIn("vibration", g.deadlines)
        self.assertEqual(g.tick(3000), TickResult(expired_kinds=("vibration",)))
        self.assertNotIn("vibration", g.deadlines)
        self.assertTrue(g.armed)

    def test_min_interval_and_zero_level(self):
        g = self.make(watchdog_ms=100000)
        g.heartbeat(0)
        g.arm(0)
        applied, err = g.validate_set("vibration", 10, 1000, {"vibration"}, 0)
        self.assertIsNone(err)
        self.assertEqual(applied.level, 10)
        applied, err = g.validate_set("vibration", 5, 1000, {"vibration"}, 699)
        self.assertIsNone(applied)
        self.assertEqual(err, "invalid_command")
        self.assertIn("vibration", g.deadlines)
        applied, err = g.validate_set("vibration", 0, 500, {"vibration"}, 700)
        self.assertIsNone(err)
        self.assertEqual(applied.level, 0)
        self.assertNotIn("vibration", g.deadlines)

    def test_watchdog_stops_and_requires_new_heartbeat(self):
        g = self.make(watchdog_ms=2000)
        g.heartbeat(0)
        g.arm(0)
        g.validate_set("vibration", 10, 3000, {"vibration"}, 0)
        self.assertEqual(g.tick(1999), TickResult())
        self.assertTrue(g.armed)
        self.assertEqual(g.tick(2000), TickResult(watchdog=True))
        self.assertFalse(g.armed)
        self.assertEqual(g.deadlines, {})
        self.assertEqual(g.arm(2000), (False, "lease_expired"))
        g.heartbeat(2000)
        self.assertEqual(g.arm(2000), (True, None))

    def test_lease_expired_set_stops(self):
        g = self.make(watchdog_ms=2000)
        g.heartbeat(0)
        g.arm(0)
        g.validate_set("vibration", 10, 3000, {"vibration"}, 0)
        applied, err = g.validate_set("suction", 5, 1000, {"vibration", "suction"}, 2500)
        self.assertIsNone(applied)
        self.assertEqual(err, "lease_expired")
        self.assertFalse(g.armed)
        self.assertEqual(g.deadlines, {})
        self.assertEqual(g.tick(2500), TickResult())

    def test_unsupported_kind_and_not_armed(self):
        g = self.make(watchdog_ms=100000)
        g.heartbeat(0)
        _, err = g.validate_set("vibration", 10, 1000, {"vibration"}, 0)
        self.assertEqual(err, "not_armed")
        g.arm(0)
        applied, err = g.validate_set("rotation", 10, 1000, {"vibration"}, 700)
        self.assertIsNone(applied)
        self.assertEqual(err, "unsupported_capability")

    def test_stop_zeroes_and_resets_interval(self):
        g = self.make(watchdog_ms=100000)
        g.heartbeat(0)
        g.arm(0)
        g.validate_set("vibration", 10, 1000, {"vibration"}, 0)
        g.stop(100, "button")
        self.assertFalse(g.armed)
        self.assertIsNone(g.last_set_ms)
        self.assertEqual(g.deadlines, {})


if __name__ == "__main__":
    unittest.main()
