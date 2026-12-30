#!/usr/bin/env python3
"""春风第三阶段 M0 契约自检（零外部依赖）。

用法： python contracts/tools/check_contracts.py

检查内容：
1. 所有契约 JSON 能解析；test-vectors.json 符合 test-vectors.schema.json。
2. protocol.schema.json / device.schema.json / model-output.schema.json 本身能加载，
   且各类代表性样例消息能过对应 schema。
3. 每条向量的 message（补全信封后）符合 protocol.schema.json；
   turn.reply 的 payload 符合 model-output.schema.json；
   error_code / stop_reason 取值合法；checks.after_step 不越界；
   state="active" 的 initial 必须写 control_owner。
4. 向量 ID 唯一。
5. 核心测试快照副本（随包 core_tests/data/ 或开发期 chunfeng-core/tests/data/）
   与本目录逐字节一致（防止改契约忘改副本）。

本脚本只做契约自检，不实现核心状态机、不运行 vector 语义（语义测试留给 M1 harness）。
"""
from __future__ import annotations

import json
import sys
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_PACKAGED_CORE_DATA = ROOT.parent / "core_tests" / "data"
_WORKSPACE_CORE_DATA = ROOT.parent.parent / "chunfeng-core" / "tests" / "data"
CORE_DATA = _PACKAGED_CORE_DATA if _PACKAGED_CORE_DATA.is_dir() else _WORKSPACE_CORE_DATA
MIRRORED_FILES = (
    "test-vectors.json",
    "m3-event-queue-vectors.json",
    "protocol.schema.json",
    "device.schema.json",
    "model-output.schema.json",
)
KINDS = {"vibration", "suction", "rotation", "linear"}
CORE_STOP_REASONS = {
    "button", "watchdog", "device_lost", "session_cap", "system",
}
EVENTS = {
    "device.connected", "device.disconnected", "message", "turn.reply",
    "ui.disconnected", "watchdog.timeout", "timer.session_cap",
    "timer.cooldown_end", "timer.tick", "stop.hotkey",
}


def load(name: str):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def json_type_ok(value, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


class SchemaValidator:
    """只实现本目录 schema 用到的 JSON Schema 子集。"""

    def __init__(self, root: dict):
        self.root = root

    def resolve(self, ref: str):
        if not ref.startswith("#/"):
            raise ValueError(f"unsupported $ref: {ref}")
        node = self.root
        for part in ref[2:].split("/"):
            node = node[part.replace("~1", "/").replace("~0", "~")]
        return node

    def errors(self, value, schema: dict, path: str = "$") -> list[str]:
        if "$ref" in schema:
            return self.errors(value, self.resolve(schema["$ref"]), path)

        out: list[str] = []

        if "oneOf" in schema:
            matches = [
                i for i, sub in enumerate(schema["oneOf"])
                if not self.errors(value, sub, path)
            ]
            if len(matches) != 1:
                out.append(f"{path}: oneOf 命中了 {len(matches)} 个分支（需要恰好 1 个）")
            return out

        if "const" in schema and value != schema["const"]:
            out.append(f"{path}: 应为常量 {schema['const']!r}，实际 {value!r}")
        if "enum" in schema and value not in schema["enum"]:
            out.append(f"{path}: {value!r} 不在枚举 {schema['enum']!r} 中")

        if "type" in schema:
            types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
            if not any(json_type_ok(value, t) for t in types):
                out.append(f"{path}: 类型应为 {schema['type']!r}，实际 {type(value).__name__}")
                return out

        if isinstance(value, str):
            if "minLength" in schema and len(value) < schema["minLength"]:
                out.append(f"{path}: 字符串太短（至少 {schema['minLength']}）")
            if "maxLength" in schema and len(value) > schema["maxLength"]:
                out.append(f"{path}: 字符串太长（最多 {schema['maxLength']}）")

        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in schema and value < schema["minimum"]:
                out.append(f"{path}: 小于最小值 {schema['minimum']}")
            if "maximum" in schema and value > schema["maximum"]:
                out.append(f"{path}: 大于最大值 {schema['maximum']}")

        if isinstance(value, list):
            if "minItems" in schema and len(value) < schema["minItems"]:
                out.append(f"{path}: 至少需要 {schema['minItems']} 项")
            if "maxItems" in schema and len(value) > schema["maxItems"]:
                out.append(f"{path}: 最多 {schema['maxItems']} 项")
            if schema.get("uniqueItems"):
                canonical = [json.dumps(x, sort_keys=True, ensure_ascii=False) for x in value]
                if len(set(canonical)) != len(canonical):
                    out.append(f"{path}: 数组项应互不重复")
            if "items" in schema:
                for i, item in enumerate(value):
                    out += self.errors(item, schema["items"], f"{path}[{i}]")

        if isinstance(value, dict):
            if "minProperties" in schema and len(value) < schema["minProperties"]:
                out.append(f"{path}: 至少需要 {schema['minProperties']} 个字段")
            if "maxProperties" in schema and len(value) > schema["maxProperties"]:
                out.append(f"{path}: 最多 {schema['maxProperties']} 个字段")
            for key in schema.get("required", []):
                if key not in value:
                    out.append(f"{path}: 缺少必需字段 {key!r}")
            props = schema.get("properties", {})
            for key, item in value.items():
                if key in props:
                    out += self.errors(item, props[key], f"{path}.{key}")
                    continue
                extra = schema.get("additionalProperties", True)
                if extra is False:
                    out.append(f"{path}: 出现未定义字段 {key!r}")
                elif isinstance(extra, dict):
                    out += self.errors(item, extra, f"{path}.{key}")

        return out


def envelope(msg_type: str, payload: dict, msg_id: str = "sample-1") -> dict:
    return {"v": 1, "type": msg_type, "id": msg_id, "ts": 0, "payload": payload}


def build_samples(protocol_caps: dict) -> tuple[list[dict], list[dict]]:
    stop = None
    session = None
    device_state = {
        "connected": True, "id": "mock-1", "name": "Mock",
        "kinds": ["vibration"], "battery": 80,
        "outputs": {"vibration": 0}, "armed": True, "last_error": None,
    }
    snapshot = {
        "state": "idle", "control_owner": None, "stop": stop,
        "session": session, "device": None, "caps": protocol_caps,
    }
    protocol_samples = [
        envelope("ping", {}),
        envelope("pong", {}),
        envelope("stop.request", {"source": "button"}),
        envelope("chat.send", {"text": "你好"}),
        envelope("session.start", {"controller": "ai"}),
        envelope("control.set", {"owner": "manual"}),
        envelope("session.resume", {}),
        envelope("manual.command", {"kind": "vibration", "level": 10, "duration_ms": 500}),
        envelope("state.snapshot", snapshot),
        envelope("device.state", device_state),
        envelope("message", {
            "message_id": "m1", "role": "assistant", "text": "嗯。",
            "final": True, "at": 0,
        }),
        envelope("error", {"code": "device_not_connected", "message": "设备不在线"}),
    ]
    device_samples = [
        envelope("hello", {}),
        envelope("ready", {
            "protocol": 1, "backend": "mock", "watchdog_ms": 2000,
            "limits": {"max_level": 20, "max_command_ms": 3000, "min_interval_ms": 700},
        }),
        envelope("scan", {"duration_ms": 5000}),
        envelope("device.list", {"devices": [{
            "id": "mock-1", "name": "Mock", "backend": "mock",
            "kinds": ["vibration"], "battery": None,
        }]}),
        envelope("connect", {"device_id": "mock-1"}),
        envelope("disconnect", {}),
        envelope("arm", {}),
        envelope("set", {"kind": "vibration", "level": 10, "duration_ms": 500}),
        envelope("stop_all", {"reason": "button"}),
        envelope("heartbeat", {}),
        envelope("shutdown", {}),
        envelope("device.state", device_state),
        envelope("command.result", {"applied": {"kind": "vibration", "level": 10, "duration_ms": 500}}),
        envelope("stopped", {"reason": "watchdog", "at": 0}),
        envelope("error", {"code": "not_armed", "message": "未允许输出"}),
    ]
    return protocol_samples, device_samples


def main() -> int:
    errors: list[str] = []

    try:
        protocol = load("protocol.schema.json")
        device = load("device.schema.json")
        model = load("model-output.schema.json")
        vectors = load("test-vectors.json")
        vectors_schema_doc = load("test-vectors.schema.json")
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: 读取/解析契约 JSON 失败：{exc}")
        return 1

    protocol_validator = SchemaValidator(protocol)
    device_validator = SchemaValidator(device)
    model_validator = SchemaValidator(model)
    vectors_validator = SchemaValidator(vectors_schema_doc)

    errors += [f"vectors 结构: {e}" for e in vectors_validator.errors(vectors, vectors_schema_doc)]

    for name in MIRRORED_FILES:
        mirror = CORE_DATA / name
        if not mirror.is_file():
            errors.append(f"快照副本缺失: {mirror}")
        elif mirror.read_bytes() != (ROOT / name).read_bytes():
            errors.append(f"快照副本不一致: {mirror} 与 {ROOT / name} 内容不同（改契约须同步副本）")

    for mirror in (ROOT.parent / "tests" / "device.schema.json",):
        if mirror.is_file() and mirror.read_bytes() != (ROOT / "device.schema.json").read_bytes():
            errors.append(f"快照副本不一致: {mirror} 与 {ROOT / 'device.schema.json'} 内容不同（改契约须同步副本）")

    def _collect_stop_enums(node):
        found = set()
        if isinstance(node, dict):
            enum = node.get("enum")
            if isinstance(enum, list) and "button" in enum and "watchdog" in enum:
                found.add(frozenset(enum))
            for value in node.values():
                found |= _collect_stop_enums(value)
        elif isinstance(node, list):
            for value in node:
                found |= _collect_stop_enums(value)
        return found

    for label, doc in (
        ("protocol.schema.json stop.reason", protocol),
        ("device.schema.json stop_all.reason", device),
        ("device.schema.json stopped.reason", device),
    ):
        found = _collect_stop_enums(doc)
        if label.endswith("stop.reason") and frozenset(CORE_STOP_REASONS) not in found:
            errors.append(f"{label}: 枚举与核心 STOP_REASONS/自检常量不一致")
        if label.endswith("stop_all.reason") and frozenset(CORE_STOP_REASONS) not in found:
            errors.append(f"{label}: 枚举与核心 STOP_REASONS/自检常量不一致")
        if label.endswith("stopped.reason") and frozenset(CORE_STOP_REASONS | {"shutdown"}) not in found:
            errors.append(f"{label}: 枚举与核心 STOP_REASONS + shutdown 不一致")

    protocol_code = ROOT.parent / "chunfeng_core" / "protocol.py"
    if protocol_code.is_file():
        try:
            tree = ast.parse(protocol_code.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == "STOP_REASONS" for t in node.targets
                ):
                    code_reasons = set(ast.literal_eval(node.value))
                    if code_reasons != CORE_STOP_REASONS:
                        errors.append(
                            f"chunfeng_core/protocol.py STOP_REASONS={sorted(code_reasons)} "
                            f"与契约自检常量 {sorted(CORE_STOP_REASONS)} 不一致"
                        )
                    break
            else:
                errors.append("chunfeng_core/protocol.py: 找不到 STOP_REASONS")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"chunfeng_core/protocol.py STOP_REASONS 解析失败：{exc}")

    caps_default = vectors.get("defaults", {}).get("caps", {})
    protocol_samples, device_samples = build_samples(caps_default)
    for i, sample in enumerate(protocol_samples):
        errors += [f"协议样例 #{i} ({sample['type']}): {e}" for e in protocol_validator.errors(sample, protocol)]
    for i, sample in enumerate(device_samples):
        errors += [f"设备样例 #{i} ({sample['type']}): {e}" for e in device_validator.errors(sample, device)]

    good_model = {
        "reply": "好。",
        "device_intents": [{"kind": "vibration", "level": 10, "duration_ms": 500}],
    }
    errors += [f"模型样例(合法): {e}" for e in model_validator.errors(good_model, model)]
    for label, bad in [
        ("缺 device_intents", {"reply": "好。"}),
        ("level 超 100", {"reply": "好。", "device_intents": [{"kind": "vibration", "level": 150, "duration_ms": 500}]}),
    ]:
        if not model_validator.errors(bad, model):
            errors.append(f"模型样例({label}): 应被拒绝却通过了")

    error_codes = None
    for branch in protocol.get("oneOf", []):
        props = branch.get("properties", {})
        if props.get("type", {}).get("const") == "error":
            error_codes = set(props["payload"].get("properties", {}).get("code", {}).get("enum", []))
    if not error_codes:
        errors.append("protocol.schema.json: 找不到 error.payload.code 枚举")

    cases = vectors.get("cases", [])
    ids = [c.get("id") for c in cases]
    if len(set(ids)) != len(ids):
        errors.append("向量 ID 有重复")

    for case in cases:
        cid = case.get("id", "<no-id>")
        initial = case.get("initial", {})
        if initial.get("state") == "active" and initial.get("control_owner") not in ("ai", "manual"):
            errors.append(f"{cid}: initial 是 active 但没有写 control_owner")

        expect_blocks = [case.get("expect", {})] + [c.get("expect", {}) for c in case.get("checks", [])]
        checks = case.get("checks", [])

        def observed_invalid_after(step_no: int) -> bool:
            if case.get("expect", {}).get("error_code") == "invalid_model_output":
                return True
            return any(
                c.get("after_step", 0) >= step_no
                and c.get("expect", {}).get("error_code") == "invalid_model_output"
                for c in checks
            )

        for idx, step in enumerate(case.get("steps", []), start=1):
            event = step.get("event")
            if event not in EVENTS:
                errors.append(f"{cid} step {idx}: 未知事件 {event!r}")
            if event == "message":
                msg = step.get("message", {})
                full = envelope(msg.get("type", ""), msg.get("payload", {}), f"vec-{cid}-{idx}")
                errors += [f"{cid} step {idx} 协议消息: {e}" for e in protocol_validator.errors(full, protocol)]
            if event == "turn.reply":
                payload = step.get("payload", {})
                model_errors = model_validator.errors(payload, model)
                if model_errors and not observed_invalid_after(idx):
                    errors.append(f"{cid} step {idx}: 模型输出不合法，但后续没有任何预期节点写明 error_code=invalid_model_output：{model_errors[0]}")

        for check in case.get("checks", []):
            if check.get("after_step", 0) > len(case.get("steps", [])):
                errors.append(f"{cid}: checks.after_step={check.get('after_step')} 超出步骤数")

        for exp in expect_blocks:
            code = exp.get("error_code")
            if code is not None and error_codes is not None and code not in error_codes:
                errors.append(f"{cid}: error_code {code!r} 不在 protocol.schema.json 的枚举中")
            reason = exp.get("stop_reason")
            if reason is not None and reason not in CORE_STOP_REASONS:
                errors.append(f"{cid}: stop_reason {reason!r} 不是核心停机原因")
            for reason in exp.get("audit_contains", []):
                if reason not in CORE_STOP_REASONS:
                    errors.append(f"{cid}: audit_contains 里有非法原因 {reason!r}")
            for kind in exp.get("device_levels", {}):
                if kind not in KINDS:
                    errors.append(f"{cid}: device_levels 有未知种类 {kind!r}")

    if errors:
        print(f"FAIL: {len(errors)} 个问题")
        for err in errors:
            print(f"  - {err}")
        return 1

    print(f"OK: 契约 JSON 均可解析；向量结构合法；{len(cases)} 条向量、{len(protocol_samples)} 条协议样例、"
          f"{len(device_samples)} 条设备样例通过自检。")
    print("注意：自检只验格式/引用/枚举，不运行状态机语义；语义是否正确由 M1 harness 跑向量验证。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
