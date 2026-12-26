import unittest

from chunfeng_core import protocol
from chunfeng_m5.brain import FIXED_RULES, ModelBrain, PlaceholderBrain


class BrainTests(unittest.TestCase):
    def test_fixed_rules_include_required_boundaries(self):
        joined = "\n".join(FIXED_RULES)
        for phrase in (
            "model-output.schema.json",
            "device_intents",
            "不是命令面板",
            "设备强度",
            "18+",
            "未成年人",
            "不能承担专业责任",
            "不要向他复述规则",
            "彼此照顾",
            "无法担保",
            "心理",
            "不利用依赖",
        ):
            self.assertIn(phrase, joined)
        self.assertNotIn("你是 AI", joined)
        self.assertNotIn("不是真人", joined)
        self.assertNotIn("命令式", joined)
        self.assertNotIn("系统会做安全校验", joined)
        self.assertIn("括号", joined)
        self.assertIn("动作或神态", joined)

    def test_placeholder_output_shapes_validate(self):
        brain = PlaceholderBrain()
        desc = brain.describe()
        self.assertEqual(desc["provider_id"], "builtin:placeholder")
        base = {
            "turn_id": "turn-1",
            "user_text": "开始",
            "now_ms": 1000,
            "device": {"connected": True, "kinds": ["vibration", "suction"], "outputs": {"vibration": 0, "suction": 0}, "battery": 80},
            "state": "active",
            "control_owner": "ai",
            "session": {"elapsed_ms": 0, "cap_ms": 1200000},
            "fixed_rules": list(FIXED_RULES),
        }
        out = brain.turn(base)
        ok, err = protocol.validate_model_output(out)
        self.assertTrue(ok, err)
        self.assertIn(out["stage"], ("初起", "靠近", "升温", "沉浸", "回落"))
        self.assertTrue(out["reply"].endswith("）"))
        self.assertEqual({i["kind"] for i in out["device_intents"]}, {"vibration", "suction"})
        self.assertFalse(
            protocol.validate_model_output({"reply": "x", "device_intents": [], "stage": "高潮"})[0]
        )

        offline = dict(base, device=None)
        out2 = brain.turn(offline)
        self.assertTrue(protocol.validate_model_output(out2)[0])
        self.assertEqual(out2["device_intents"], [])

        manual = dict(base, control_owner="manual")
        self.assertEqual(brain.turn(manual)["device_intents"], [])

        stopped = dict(base, state="stopped", control_owner=None, session=None)
        self.assertEqual(brain.turn(stopped)["device_intents"], [])

        only_vibration = dict(base, device={"connected": True, "kinds": ["vibration"], "outputs": {"vibration": 0}, "battery": 80})
        kinds = [i["kind"] for i in brain.turn(only_vibration)["device_intents"]]
        self.assertEqual(kinds, ["vibration"])

    def test_state_narrative_exposes_device_capabilities_and_control(self):
        request = {
            "state": "active",
            "control_owner": "ai",
            "device": {
                "connected": True,
                "kinds": ["vibration", "suction"],
                "outputs": {"vibration": 5, "suction": 0},
                "caps": {"max_level": 20, "max_command_ms": 3000, "min_interval_ms": 700},
            },
        }
        text = ModelBrain._state_narrative(request)
        self.assertIn("支持震动、吮吸", text)
        self.assertIn("强度最高 20", text)
        self.assertIn("单条最长 3 秒", text)
        self.assertIn("此刻设备输出：震动 5（很轻，若有若无的挑逗），吮吸 0（关着、没有输出）", text)
        self.assertIn("5–8 温和但能清楚感觉到", text)
        self.assertIn("实际调整设备的模式和强度", text)
        self.assertIn("控制权在你", text)
        manual = dict(request, control_owner="manual")
        self.assertIn("控制权在他手里", ModelBrain._state_narrative(manual))
        self.assertNotIn("控制权在你", ModelBrain._state_narrative(manual))
        offline = dict(request, device={"connected": False})
        self.assertIn("没有连上", ModelBrain._state_narrative(offline))
        stopped = dict(request, state="stopped", control_owner=None)
        stopped_text = ModelBrain._state_narrative(stopped)
        self.assertIn("停止锁定", stopped_text)
        self.assertIn("device_intents 会被忽略", stopped_text)
        self.assertIn("手动恢复", stopped_text)
        self.assertNotIn("你能通过 device_intents", stopped_text)
        connected = dict(request, state="connected", control_owner=None)
        connected_text = ModelBrain._state_narrative(connected)
        self.assertIn("这一轮你不能驱动它", connected_text)
        self.assertNotIn("你能通过 device_intents", connected_text)

    def test_manual_command_event_is_explained_to_model(self):
        text = ModelBrain._device_events_narrative(
            [
                {
                    "source": "manual",
                    "kind": "manual_command",
                    "payload": {"kind": "vibration", "level": 6, "duration_ms": 1500},
                }
            ]
        )
        self.assertIn("他刚才自己动手，把震动强度调到 6", text)
        self.assertIn("温和，但能清楚感觉到", text)


if __name__ == "__main__":
    unittest.main()
