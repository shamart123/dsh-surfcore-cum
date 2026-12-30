"""协议与模型输出的入站校验（零第三方依赖）。

这里只校验核心状态机需要的部分：界面信封、客户端消息 payload、模型输出。
返回 (是否合格, 错误说明)，由状态机负责把不合格输入转成 error 消息。
"""
from __future__ import annotations

from typing import Any

KINDS = ("vibration", "suction", "rotation", "linear")
STAGES = ("初起", "靠近", "升温", "沉浸", "回落")
VOICE_CUES = (
    "unit-hm-low",
    "unit-ah-soft", "unit-ah-open", "unit-ah-long",
    "unit-wu-soft",
    "inhale-deep", "inhale-pant",
    "exhale-soft", "exhale-short", "exhale-long", "exhale-hot",
    "fore-01-soft-hum", "fore-02-soft-breath", "mid-07-hm-hm",
    "gasp-01-soft-gasp", "intense-05-pant", "peak-01-release",
    "after-01-satisfied-hm", "after-02-sigh",
)
STOP_REASONS = (
    "button", "watchdog", "device_lost", "system", "session_cap",
)
CONTROL_OWNERS = ("ai", "manual")
INBOUND_MESSAGE_TYPES = (
    "ping", "stop.request", "chat.send", "session.start", "control.set", "session.resume", "manual.command",
)


def _is_int(value: Any) -> bool:
    return type(value) is int


def _check_keys(obj: dict, required: set[str], optional: set[str] | None = None) -> str | None:
    optional = optional or set()
    keys = set(obj)
    missing = required - keys
    if missing:
        return f"缺少字段: {', '.join(sorted(missing))}"
    extra = keys - required - optional
    if extra:
        return f"多出字段: {', '.join(sorted(extra))}"
    return None


def validate_envelope(msg: Any) -> tuple[bool, str]:
    if not isinstance(msg, dict):
        return False, "消息必须是对象"
    err = _check_keys(msg, {"v", "type", "id", "ts", "payload"}, {"reply_to"})
    if err:
        return False, err
    if not _is_int(msg["v"]) or msg["v"] != 1:
        return False, "v 必须为整数 1"
    if not isinstance(msg["type"], str) or not msg["type"]:
        return False, "type 必须是非空字符串"
    if not isinstance(msg["id"], str) or not (1 <= len(msg["id"]) <= 64):
        return False, "id 必须是 1–64 字符字符串"
    if not _is_int(msg["ts"]) or msg["ts"] < 0:
        return False, "ts 必须是非负整数"
    if "reply_to" in msg:
        rt = msg["reply_to"]
        if not isinstance(rt, str) or not (1 <= len(rt) <= 64):
            return False, "reply_to 必须是 1–64 字符字符串"
    if not isinstance(msg["payload"], dict):
        return False, "payload 必须是对象"
    return True, ""


def _validate_source(source: Any) -> str | None:
    if source != "button":
        return "source 只能是 button"
    return None


def validate_inbound(msg: Any) -> tuple[bool, str]:
    """校验一条完整的客户端 → 核心消息（含信封）。"""
    ok, err = validate_envelope(msg)
    if not ok:
        return False, err
    mtype = msg["type"]
    p = msg["payload"]
    if mtype not in INBOUND_MESSAGE_TYPES:
        return False, f"未知或非客户端消息类型: {mtype}"
    if mtype == "ping":
        return (True, "") if not p else (False, "ping payload 必须为空对象")
    if mtype == "stop.request":
        err = _check_keys(p, {"source"})
        if err:
            return False, err
        err = _validate_source(p["source"])
        return (True, "") if err is None else (False, err)
    if mtype == "chat.send":
        err = _check_keys(p, {"text"}, {"conversation_id"})
        if err:
            return False, err
        text = p["text"]
        if not isinstance(text, str) or not (1 <= len(text) <= 2000):
            return False, "text 必须是 1–2000 字符字符串"
        if "conversation_id" in p:
            cid = p["conversation_id"]
            if not _is_int(cid) or cid < 1:
                return False, "conversation_id 必须是正整数"
        return True, ""
    if mtype == "session.start":
        err = _check_keys(p, {"controller"})
        if err:
            return False, err
        if p["controller"] not in CONTROL_OWNERS:
            return False, "controller 必须是 ai 或 manual"
        return True, ""
    if mtype == "control.set":
        err = _check_keys(p, {"owner"})
        if err:
            return False, err
        if p["owner"] not in CONTROL_OWNERS:
            return False, "owner 必须是 ai 或 manual"
        return True, ""
    if mtype == "session.resume":
        return (True, "") if not p else (False, "session.resume payload 必须为空对象")
    if mtype == "manual.command":
        err = _check_keys(p, {"kind", "level", "duration_ms"})
        if err:
            return False, err
        if p["kind"] not in KINDS:
            return False, "kind 不在允许的种类里"
        if not _is_int(p["level"]) or not (0 <= p["level"] <= 100):
            return False, "level 必须是 0–100 整数"
        if not _is_int(p["duration_ms"]) or not (1 <= p["duration_ms"] <= 600000):
            return False, "duration_ms 必须是 1–600000 整数"
        return True, ""
    return False, "未处理的消息类型"


def validate_model_output(payload: Any) -> tuple[bool, str]:
    """校验 turn.reply 的模型输出；不合格时整条不采用。"""
    if not isinstance(payload, dict):
        return False, "模型输出必须是对象"
    err = _check_keys(payload, {"reply", "device_intents"}, {"stage", "voice_cue"})
    if err:
        return False, err
    if "stage" in payload and payload["stage"] not in STAGES:
        return False, "stage 必须是 初起/靠近/升温/沉浸/回落 之一"
    if "voice_cue" in payload and payload["voice_cue"] is not None:
        cue = payload["voice_cue"]
        if not isinstance(cue, str) or cue not in VOICE_CUES:
            return False, "voice_cue 不在允许的本地声音列表里"
    reply = payload["reply"]
    if not isinstance(reply, str) or not (1 <= len(reply) <= 2000):
        return False, "reply 必须是 1–2000 字符字符串"
    intents = payload["device_intents"]
    if not isinstance(intents, list):
        return False, "device_intents 必须是数组"
    if len(intents) > 8:
        return False, "device_intents 最多 8 条"
    for idx, item in enumerate(intents):
        if not isinstance(item, dict):
            return False, f"device_intents[{idx}] 必须是对象"
        err = _check_keys(item, {"kind", "level", "duration_ms"})
        if err:
            return False, f"device_intents[{idx}]: {err}"
        if item["kind"] not in KINDS:
            return False, f"device_intents[{idx}].kind 不在允许的种类里"
        if not _is_int(item["level"]) or not (0 <= item["level"] <= 100):
            return False, f"device_intents[{idx}].level 必须是 0–100 整数"
        if not _is_int(item["duration_ms"]) or not (1 <= item["duration_ms"] <= 600000):
            return False, f"device_intents[{idx}].duration_ms 必须是 1–600000 整数"
    return True, ""
