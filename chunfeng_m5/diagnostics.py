"""设备诊断包构建与脱敏工具。

把「协议/事件」整理成一份可以交给 AI 或协作者看的 JSON，同时把
设备地址、用户名、路径、账号、长数字等敏感信息脱敏。这里只做展示，
不改动设备状态机，也不包含聊天内容、记忆或模型密钥。
"""
from __future__ import annotations

import re
from typing import Any

from chunfeng_device.adapters import available_backends

REDACTION_NOTE = (
    "设备地址、名称中的路径/账号、长数字（含整型/浮点）与常见密钥字段已脱敏；"
    "不包含聊天内容、记忆或模型密钥。"
)

_MAC_RE = re.compile(r"(?i)^(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}$")
_SECRET_KEY_RE = re.compile(
    r"(?i)(api[_-]?key|apikey|token|secret|password|passwd|authorization|cookie|auth)"
)


def diagnostic_text(value: Any, limit: int = 400) -> str:
    """截断并把明显敏感文本替换为占位符。"""
    text = str(value or "")[:limit]
    text = re.sub(r"(?i)[A-Za-z]:\\Users\\[^\\\s]+", "<USER>", text)
    text = re.sub(r"(?i)\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", "<BT-ADDR>", text)
    text = re.sub(r"\b\d{7,}\b", "<NUM>", text)
    # 凭据、Bearer token、URL 中的用户信息和查询串也不能带进诊断包。
    text = re.sub(r"(?i)([a-z][a-z0-9+.-]*://)([^/\s:@]+)(?::[^/\s@]*)?@", r"\1<USER>@", text)
    text = re.sub(r"(?i)(https?://[^\s\"'?#]+)[?#][^\s\"']*", r"\1", text)
    text = re.sub(r"(?i)\bsk-[A-Za-z0-9_-]{8,}\b", "<REDACTED>", text)
    text = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", "Bearer <REDACTED>", text)
    text = re.sub(
        r"(?i)\b(api[_-]?key|apikey|token|secret|password|passwd|authorization|cookie)\s*[:=]\s*[^\s,;\"']+",
        r"\1=<REDACTED>",
        text,
    )
    return text


def diagnostic_mask(value: Any) -> str:
    """把标识符变成脱敏遮罩；MAC 地址整体替换，其余保留后 4 位便于排障。"""
    text = str(value or "").strip()
    if not text:
        return ""
    if _MAC_RE.match(text):
        return "<BT-ADDR>"
    return "***" + text[-4:] if len(text) > 4 else "***"


def diagnostic_value(value: Any, key: str = "", depth: int = 0) -> Any:
    """递归脱敏：命中标识符键就遮罩，超深或超长就截断。"""
    lowered = key.lower()
    if _SECRET_KEY_RE.search(lowered):
        return "<REDACTED>"
    if lowered in ("device_id", "id", "address", "mac", "addr", "serial"):
        return diagnostic_mask(value)
    if depth > 4:
        return "<too-deep>"
    if isinstance(value, dict):
        return {
            str(k): diagnostic_value(v, str(k), depth + 1)
            for k, v in list(value.items())[:40]
        }
    if isinstance(value, (list, tuple)):
        return [diagnostic_value(v, "", depth + 1) for v in list(value)[:40]]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        text = str(value)
        return "<NUM>" if re.search(r"\d{7,}", text) else value
    return diagnostic_text(value, 300)


def build_diagnostics_payload(ctx: Any, now_iso: str) -> dict[str, Any]:
    """由 app 上下文组装脱敏诊断包；ctx 只需提供下列属性/方法。"""
    device = ctx.device_state()
    outputs = dict(ctx.machine.actual_fields())
    events = ctx.store.device_events(40)
    devices = [
        {
            "name": diagnostic_text(item.get("name"), 80),
            "id": diagnostic_mask(item.get("id")),
            "backend": diagnostic_text(item.get("backend"), 40),
            "kinds": list(item.get("kinds") or [])[:10],
            "rssi": item.get("rssi"),
        }
        for item in ctx.device_devices[:20]
        if isinstance(item, dict)
    ]
    adapter_diag: dict[str, Any] = {}
    adapter = getattr(ctx.device_client, "adapter", None)
    if adapter is not None and callable(getattr(adapter, "diagnostics", None)):
        try:
            adapter_diag = diagnostic_value(adapter.diagnostics())
        except Exception as exc:  # noqa: BLE001
            adapter_diag = {"error": diagnostic_text(exc, 160)}
    return {
        "schema": 1,
        "generated_at": now_iso,
        "backend": ctx.device_backend,
        "available_backends": available_backends(),
        "connection": {
            "state": ctx.machine.state,
            "connected": bool(ctx.machine.device_connected),
            "device_name": diagnostic_text(device.get("name"), 80),
            "device_id": diagnostic_mask(device.get("id")),
            "kinds": list(device.get("kinds") or [])[:10],
            "battery": device.get("battery"),
            "outputs": diagnostic_value(outputs),
        },
        "caps": dict(ctx.machine.caps),
        "scan": devices,
        "last_error": diagnostic_text(ctx.machine.last_error, 400),
        "adapter_diagnostics": adapter_diag,
        "device_events": [diagnostic_value(item) for item in events],
        "redaction_note": REDACTION_NOTE,
    }
