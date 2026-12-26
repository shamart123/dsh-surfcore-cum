"""设备守护协议的最小信封工具（标准库实现，无第三方依赖）。"""

from __future__ import annotations

from typing import Any

PROTOCOL_VERSION = 1
_ENVELOPE_REQUIRED = ("v", "type", "id", "ts", "payload")
_ENVELOPE_ALLOWED = set(_ENVELOPE_REQUIRED) | {"reply_to"}


def make_envelope(
    type_: str,
    payload: dict[str, Any],
    msg_id: str,
    ts: int,
    reply_to: str | None = None,
) -> dict[str, Any]:
    """构造一条守护 → 核心的消息信封。失败直接抛 ValueError。"""
    if not isinstance(type_, str) or not type_:
        raise ValueError("type must be a non-empty string")
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    if not isinstance(msg_id, str) or not msg_id:
        raise ValueError("id must be a non-empty string")
    if len(msg_id) > 64:
        raise ValueError("id must be at most 64 characters")
    if isinstance(ts, bool) or not isinstance(ts, int) or ts < 0:
        raise ValueError("ts must be a non-negative integer")
    msg: dict[str, Any] = {
        "v": PROTOCOL_VERSION,
        "type": type_,
        "id": msg_id,
        "ts": ts,
        "payload": payload,
    }
    if reply_to is not None:
        if not isinstance(reply_to, str) or not reply_to:
            raise ValueError("reply_to must be a non-empty string")
        if len(reply_to) > 64:
            raise ValueError("reply_to must be at most 64 characters")
        msg["reply_to"] = reply_to
    return msg


def validate_incoming(obj: Any) -> tuple[dict[str, Any] | None, str | None]:
    """校验核心 → 守护的消息信封。返回 (消息, 错误说明)。"""
    if not isinstance(obj, dict):
        return None, "message must be a JSON object"
    unknown = set(obj) - _ENVELOPE_ALLOWED
    if unknown:
        return None, f"unknown envelope fields: {sorted(unknown)}"
    for key in _ENVELOPE_REQUIRED:
        if key not in obj:
            return None, f"missing envelope field: {key}"
    if (
        isinstance(obj["v"], bool)
        or not isinstance(obj["v"], int)
        or obj["v"] != PROTOCOL_VERSION
    ):
        return None, f"unsupported protocol version: {obj['v']!r}"
    if not isinstance(obj["type"], str) or not obj["type"]:
        return None, "type must be a non-empty string"
    if not isinstance(obj["id"], str) or not obj["id"]:
        return None, "id must be a non-empty string"
    if len(obj["id"]) > 64:
        return None, "id must be at most 64 characters"
    ts = obj["ts"]
    if isinstance(ts, bool) or not isinstance(ts, int) or ts < 0:
        return None, "ts must be a non-negative integer"
    if not isinstance(obj["payload"], dict):
        return None, "payload must be an object"
    if "reply_to" in obj and (
        not isinstance(obj["reply_to"], str) or not obj["reply_to"]
    ):
        return None, "reply_to must be a non-empty string"
    if "reply_to" in obj and len(obj["reply_to"]) > 64:
        return None, "reply_to must be at most 64 characters"
    return obj, None
