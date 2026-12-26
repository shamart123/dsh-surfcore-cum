"""用契约快照 contracts/device.schema.json 校验守护发出的代表消息。

零第三方依赖：实现本 schema 用到的 JSON Schema 子集
（type/const/enum/required/properties/additionalProperties/items/
 uniqueItems/oneOf/minLength/maxLength/minimum/maximum/maxProperties）。
"""

import json
import unittest
from pathlib import Path

from chunfeng_device.daemon import DeviceDaemon
from chunfeng_device.safety import Limits

SCHEMA = json.loads(Path(__file__).with_name("device.schema.json").read_text(encoding="utf-8"))


def _type_ok(value, type_name):
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "null":
        return value is None
    return True


def _json_eq(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_eq(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(_json_eq(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def validate(instance, schema):
    """返回错误列表；空列表表示通过。"""
    errors = []
    if "const" in schema and not _json_eq(instance, schema["const"]):
        errors.append(f"const mismatch: {instance!r} != {schema['const']!r}")
    if "enum" in schema and not any(_json_eq(instance, item) for item in schema["enum"]):
        errors.append(f"enum mismatch: {instance!r}")
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(instance, item) for item in types):
            errors.append(f"type mismatch: {instance!r} not in {types}")
            return errors
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"missing required: {key}")
        properties = schema.get("properties", {})
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in properties:
                errors.extend(validate(value, properties[key]))
            elif additional is False:
                errors.append(f"additional property: {key}")
            elif isinstance(additional, dict):
                errors.extend(validate(value, additional))
        if "maxProperties" in schema and len(instance) > schema["maxProperties"]:
            errors.append("too many properties")
    if isinstance(instance, list):
        if "items" in schema:
            for index, item in enumerate(instance):
                errors.extend(validate(item, schema["items"]))
        if schema.get("uniqueItems"):
            for i in range(len(instance)):
                for j in range(i + 1, len(instance)):
                    if _json_eq(instance[i], instance[j]):
                        errors.append("duplicate items")
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append("string too short")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append("string too long")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append("number below minimum")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append("number above maximum")
    if "oneOf" in schema:
        matches = 0
        for branch in schema["oneOf"]:
            if not validate(instance, branch):
                matches += 1
        if matches != 1:
            errors.append(f"oneOf matched {matches} branches")
    return errors


class FakeClock:
    def __init__(self):
        self.t = 0

    def now_ms(self):
        return self.t

    def advance(self, ms):
        self.t += ms


class TestSchema(unittest.TestCase):
    def test_representative_outbound_messages_match_contract_schema(self):
        clock = FakeClock()
        daemon = DeviceDaemon(
            backend="mock",
            clock=clock,
            limits=Limits(max_level=20, max_command_ms=3000, min_interval_ms=700),
            watchdog_ms=2000,
        )
        counter = [0]

        def send(type_, payload=None):
            counter[0] += 1
            return daemon.handle(
                {
                    "v": 1,
                    "type": type_,
                    "id": f"c{counter[0]}",
                    "ts": clock.t,
                    "payload": payload or {},
                }
            )

        outbound = []
        outbound += send("hello")
        outbound += send("scan")
        outbound += send("connect", {"device_id": "mock-1"})
        outbound += send("heartbeat")
        outbound += send("arm")
        outbound += send("set", {"kind": "vibration", "level": 10, "duration_ms": 1000})
        outbound += send("stop_all", {"reason": "button"})
        outbound += send("disconnect")
        outbound += send("set", {"kind": "vibration", "level": 1, "duration_ms": 100})
        outbound += send("connect", {"device_id": "mock-1"})
        outbound += send("shutdown")

        self.assertTrue(outbound)
        for message in outbound:
            self.assertEqual(validate(message, SCHEMA), [], message)
        self.assertIn("ready", [m["type"] for m in outbound])
        self.assertIn("device.list", [m["type"] for m in outbound])
        self.assertIn("device.state", [m["type"] for m in outbound])
        self.assertIn("command.result", [m["type"] for m in outbound])
        self.assertIn("stopped", [m["type"] for m in outbound])
        self.assertIn("error", [m["type"] for m in outbound])

    def test_schema_rejects_boolean_v_and_daemon_too(self):
        bad = {"v": True, "type": "hello", "id": "c1", "ts": 0, "payload": {}}
        self.assertTrue(validate(bad, SCHEMA))
        clock = FakeClock()
        daemon = DeviceDaemon(backend="mock", clock=clock, watchdog_ms=2000)
        response = daemon.handle(bad)[0]
        self.assertEqual(response["type"], "error")
        self.assertEqual(response["payload"]["code"], "invalid_command")

    def test_error_message_length_limit_in_schema(self):
        message = {
            "v": 1,
            "type": "error",
            "id": "daemon-000001",
            "ts": 0,
            "reply_to": "c1",
            "payload": {"code": "invalid_command", "message": "x" * 501},
        }
        self.assertTrue(validate(message, SCHEMA))


if __name__ == "__main__":
    unittest.main()
