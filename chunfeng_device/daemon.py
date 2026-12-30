"""设备守护核心：协议分发 + 适配器 + 设备侧安全总督。

同步、可注入逻辑时钟；stdio 读写循环在 __main__.py。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from .adapters import AdapterError, DeviceAdapter, create_adapter
from .protocol import PROTOCOL_VERSION, make_envelope, validate_incoming
from .safety import Limits, SafetyGovernor

STOP_ALL_REASONS = {
    "button",
    "watchdog",
    "device_lost",
    "system",
    "session_cap",
}
KINDS = {"vibration", "suction", "rotation", "linear"}


class Clock(Protocol):
    def now_ms(self) -> int: ...


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True)
class ConnectPayload:
    device_id: str


@dataclass(frozen=True)
class SetPayload:
    kind: str
    level: int
    duration_ms: int


class DeviceDaemon:
    def __init__(
        self,
        clock: Clock,
        backend: str = "mock",
        limits: Limits | None = None,
        watchdog_ms: int = 2000,
    ) -> None:
        self.clock = clock
        self.adapter: DeviceAdapter = create_adapter(backend)
        self.governor = SafetyGovernor(limits or Limits(), watchdog_ms)
        self.connected_device: dict[str, Any] | None = None
        self.ready_sent = False
        self.running = True
        self.last_error: str | None = None
        self._id_counter = 0

    # ---------- 输出信封 ----------

    def _now(self) -> int:
        return int(self.clock.now_ms())

    def _emit(
        self,
        type_: str,
        payload: dict[str, Any],
        reply_to: str | None = None,
    ) -> dict[str, Any]:
        self._id_counter += 1
        return make_envelope(
            type_,
            payload,
            msg_id=f"daemon-{self._id_counter:06d}",
            ts=self._now(),
            reply_to=reply_to,
        )

    def _set_last_error(self, code: str | None) -> None:
        """last_error 的唯一写入口。"""
        self.last_error = code

    def _error(
        self,
        code: str,
        message: str,
        reply_to: str | None = None,
    ) -> dict[str, Any]:
        self._set_last_error(code)
        if not isinstance(message, str) or not message:
            message = "error"
        message = message[:500]
        return self._emit("error", {"code": code, "message": message}, reply_to)

    def error_response(
        self,
        code: str,
        message: str,
        reply_to: str | None = None,
    ) -> dict[str, Any]:
        """给 runner 在 JSON 解析失败等场景用。"""
        return self._error(code, message, reply_to)

    def _safe_stop_all(self) -> bool:
        try:
            self.adapter.stop_all()
            return True
        except Exception:
            return False

    def _abort_device_after_failure(
        self,
        now: int,
        message: str,
        reply_to: str | None = None,
    ) -> dict[str, Any]:
        """归零/写入失败后不让逻辑连接停在假安全态：断开设备并如实报错。"""
        try:
            self.adapter.disconnect()
        except Exception:
            pass
        self.governor.stop(now)
        self.governor.detach()
        self.connected_device = None
        self._set_last_error("internal_error")
        return self._error("internal_error", message, reply_to)

    def _handle_adapter_lost(self, now: int) -> list[dict[str, Any]]:
        """适配器报告失联（BLE 心跳写失败、Intiface DeviceRemoved 等）。"""
        if self.connected_device is None:
            return []
        reason = self.adapter.loss_reason() or "设备连接已断开"
        self._safe_stop_all()
        try:
            self.adapter.disconnect()
        except Exception:
            pass
        self.governor.stop(now)
        self.governor.detach()
        self.connected_device = None
        error = self._error("device_not_connected", reason)
        return [error, self._state_message()]

    def _state_payload(self) -> dict[str, Any]:
        device = self.connected_device
        if device is None:
            return {
                "connected": False,
                "id": None,
                "name": None,
                "kinds": [],
                "battery": None,
                "outputs": {},
                "armed": False,
                "last_error": self.last_error,
            }
        kinds = list(device.get("kinds", []))
        # 设备状态只读适配器：适配器是硬件输出的唯一状态所有者。
        hardware_outputs = self.adapter.get_outputs()
        return {
            "connected": True,
            "id": device["id"],
            "name": device["name"],
            "kinds": kinds,
            "battery": device.get("battery"),
            "outputs": {kind: int(hardware_outputs.get(kind, 0)) for kind in kinds},
            "armed": self.governor.armed,
            "last_error": self.last_error,
        }

    def _state_message(self, reply_to: str | None = None) -> dict[str, Any]:
        return self._emit("device.state", self._state_payload(), reply_to)

    # ---------- 时钟推进 ----------

    def _advance(self, now: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if self.connected_device is not None and not self.adapter.is_alive():
            out.extend(self._handle_adapter_lost(now))
        result = self.governor.tick(now)
        if result.watchdog:
            if not self._safe_stop_all():
                out.append(
                    self._abort_device_after_failure(now, "看门狗归零失败，已断开设备")
                )
                out.append(self._state_message())
                return out
            self._set_last_error("watchdog")
            return out + [
                self._emit("stopped", {"reason": "watchdog", "at": now}),
                self._state_message(),
            ]
        if result.expired_kinds:
            for kind in result.expired_kinds:
                try:
                    self.adapter.zero(kind)
                except Exception:
                    out.append(
                        self._abort_device_after_failure(now, "命令到期归零失败，已断开设备")
                    )
                    out.append(self._state_message())
                    return out
            out.append(self._state_message())
        return out

    def tick(self) -> list[dict[str, Any]]:
        if not self.running:
            return []
        return self._advance(self._now())

    # ---------- 入站 payload 校验（唯一一层） ----------

    def _payload_error(self, type_: str, payload: dict[str, Any]) -> str | None:
        """按 device.schema.json 校验核心 → 守护消息的 payload。

        handler 只接收这里已经校验过的 typed payload，不再重复校验。
        """
        keys = set(payload)
        if type_ in ("hello", "heartbeat", "disconnect", "arm", "shutdown"):
            return "payload must be empty" if keys else None
        if type_ == "scan":
            if keys - {"duration_ms"}:
                return "unknown scan payload fields"
            if "duration_ms" in payload:
                value = payload["duration_ms"]
                if not _is_int(value) or not 100 <= value <= 60000:
                    return "duration_ms must be an integer in [100, 60000]"
            return None
        if type_ == "connect":
            if keys != {"device_id"}:
                return "connect payload must contain only device_id"
            value = payload["device_id"]
            if not isinstance(value, str) or not value:
                return "device_id must be a non-empty string"
            return None
        if type_ == "set":
            if keys != {"kind", "level", "duration_ms"}:
                return "set payload must contain only kind, level, duration_ms"
            if payload["kind"] not in KINDS:
                return "invalid or missing kind"
            level = payload["level"]
            if not _is_int(level) or not 0 <= level <= 100:
                return "level must be an integer in [0, 100]"
            duration_ms = payload["duration_ms"]
            if not _is_int(duration_ms) or not 1 <= duration_ms <= 600000:
                return "duration_ms must be an integer in [1, 600000]"
            return None
        if type_ == "stop_all":
            if keys != {"reason"}:
                return "stop_all payload must contain only reason"
            if payload["reason"] not in STOP_ALL_REASONS:
                return "invalid stop_all reason"
            return None
        return None

    # ---------- 主分发 ----------

    def handle(self, obj: Any) -> list[dict[str, Any]]:
        if not self.running:
            return []
        now = self._now()
        # 安全优先：任何消息处理前，先用当前时钟推进一次到期/看门狗。
        out = self._advance(now)

        original = obj if isinstance(obj, dict) else {}
        original_id = original.get("id")
        reply_to = (
            original_id
            if isinstance(original_id, str) and 1 <= len(original_id) <= 64
            else None
        )
        msg, err = validate_incoming(obj)
        if err is not None:
            out.append(self._error("invalid_command", err, reply_to))
            return out
        assert msg is not None

        type_ = msg["type"]
        payload = msg["payload"]
        mid = msg["id"]

        if not self.ready_sent and type_ != "hello":
            out.append(
                self._error("invalid_command", "handshake required: send hello first", mid)
            )
            return out
        payload_error = self._payload_error(type_, payload)
        if payload_error is not None:
            out.append(self._error("invalid_command", payload_error, mid))
            return out

        if type_ == "hello":
            if self.ready_sent:
                out.append(self._error("invalid_command", "hello already received", mid))
                return out
            self.ready_sent = True
            out.append(
                self._emit(
                    "ready",
                    {
                        "protocol": PROTOCOL_VERSION,
                        "backend": self.adapter.backend,
                        "watchdog_ms": self.governor.watchdog_ms,
                        "limits": self.governor.limits.to_payload(),
                    },
                    mid,
                )
            )
            return out

        if type_ == "heartbeat":
            self.governor.heartbeat(now)
            return out
        if type_ == "scan":
            if self.connected_device is not None:
                return [self._error("invalid_command", "先断开当前设备，再扫描新的设备", mid)]
            try:
                devices = self.adapter.scan()
            except AdapterError as exc:
                out.append(self._error(exc.code, str(exc), mid))
                return out
            except Exception as exc:  # 适配器故障也不能让守护退出
                out.append(self._error("internal_error", str(exc), mid))
                return out
            out.append(self._emit("device.list", {"devices": devices}, mid))
            return out
        if type_ == "connect":
            # _payload_error 已保证 device_id 存在且是非空字符串。
            return out + self._handle_connect(ConnectPayload(payload["device_id"]), mid)
        if type_ == "disconnect":
            return out + self._handle_disconnect(now, mid)
        if type_ == "arm":
            return out + self._handle_arm(now, mid)
        if type_ == "set":
            return out + self._handle_set(
                SetPayload(payload["kind"], payload["level"], payload["duration_ms"]),
                now,
                mid,
            )
        if type_ == "stop_all":
            # _payload_error 已保证 reason 在枚举内。
            return out + self._do_stop(payload["reason"], now, mid)
        if type_ == "shutdown":
            messages = self._do_stop("shutdown", now)
            try:
                self.adapter.close()
            except Exception:
                pass
            self.running = False
            return out + messages
        out.append(
            self._error("invalid_command", f"unknown message type: {type_}", mid)
        )
        return out

    # ---------- 各消息处理（payload 已经过 _payload_error 校验） ----------

    def _handle_connect(self, payload: ConnectPayload, mid: str) -> list[dict[str, Any]]:
        device_id = payload.device_id
        if self.connected_device is not None:
            if self.connected_device["id"] == device_id:
                return [self._state_message(mid)]
            return [self._error("invalid_command", "already connected to another device", mid)]
        try:
            info = self.adapter.connect(device_id)
        except AdapterError as exc:
            return [self._error(exc.code, str(exc), mid)]
        except Exception as exc:
            return [self._error("internal_error", str(exc), mid)]
        self.connected_device = info
        self.governor.attach_kinds(list(info.get("kinds", [])))
        self._set_last_error(None)
        return [self._state_message(mid)]

    def _handle_disconnect(self, now: int, mid: str) -> list[dict[str, Any]]:
        if self.connected_device is not None:
            self.governor.stop(now)
            stop_ok = self._safe_stop_all()
            try:
                self.adapter.disconnect()
            except Exception as exc:
                # 即使适配器断开报错，也清掉逻辑连接，避免留下半状态。
                self.connected_device = None
                self.governor.detach()
                return [self._error("internal_error", str(exc), mid), self._state_message(mid)]
            self.connected_device = None
            self.governor.detach()
            if not stop_ok:
                self._set_last_error("internal_error")
                return [
                    self._error("internal_error", "断开设备前归零失败，已清除逻辑连接", mid),
                    self._state_message(mid),
                ]
            self._set_last_error(None)
        return [self._state_message(mid)]

    def _handle_arm(self, now: int, mid: str) -> list[dict[str, Any]]:
        if self.connected_device is None:
            return [self._error("device_not_connected", "no device connected", mid)]
        ok, err = self.governor.arm(now)
        if not ok:
            assert err is not None
            if err == "lease_expired":
                # 通常是预处理 tick 已经做了归零；这里再兜一次硬件兜底。
                if not self._safe_stop_all():
                    return [
                        self._abort_device_after_failure(now, "租约失效归零失败，已断开设备", mid),
                        self._state_message(),
                    ]
            return [self._error(err, "cannot arm: fresh heartbeat required", mid)]
        self._set_last_error(None)
        return [self._state_message(mid)]

    def _handle_set(
        self,
        command: SetPayload,
        now: int,
        mid: str,
    ) -> list[dict[str, Any]]:
        if self.connected_device is None:
            return [self._error("device_not_connected", "no device connected", mid)]
        supported = set(self.connected_device.get("kinds", []))
        applied, err = self.governor.validate_set(
            command.kind,
            command.level,
            command.duration_ms,
            supported,
            now,
        )
        if err is not None:
            if err == "lease_expired":
                # 预处理 tick 负责上报 stopped/device.state；这里只保证硬件归零。
                if not self._safe_stop_all():
                    return [
                        self._abort_device_after_failure(now, "租约失效归零失败，已断开设备", mid),
                        self._state_message(),
                    ]
            return [self._error(err, f"set rejected: {err}", mid)]
        assert applied is not None
        try:
            self.adapter.apply(applied.kind, applied.level, applied.duration_ms)
        except Exception as exc:
            self.governor.stop(now)
            code = exc.code if isinstance(exc, AdapterError) else "internal_error"
            stop_ok = self._safe_stop_all()
            if not stop_ok or not self.adapter.is_alive():
                return [
                    self._abort_device_after_failure(
                        now, f"设备写入失败且无法安全归零：{exc}", mid
                    ),
                    self._state_message(),
                ]
            self._set_last_error(code)
            return [
                self._error(code, str(exc), mid),
                self._state_message(),
            ]
        self._set_last_error(None)
        return [
            self._emit("command.result", {"applied": applied.to_payload()}, mid),
            self._state_message(),
        ]

    def _do_stop(self, reason: str, now: int, reply_to: str | None = None) -> list[dict[str, Any]]:
        self.governor.stop(now, reason)
        if not self._safe_stop_all():
            return [
                self._abort_device_after_failure(now, "停止时归零失败，已断开设备", reply_to),
                self._state_message(),
            ]
        self._set_last_error("watchdog" if reason == "watchdog" else None)
        return [
            self._emit("stopped", {"reason": reason, "at": now}),
            self._state_message(),
        ]

    def next_deadline_ms(self) -> int | None:
        return self.governor.next_deadline_ms()

    def emergency_close(self) -> None:
        """stdin EOF / 管道断开 / 异常退出：立即归零并关闭，不再尝试写消息。"""
        if not self.running:
            return
        now = self._now()
        self.governor.stop(now)
        self._safe_stop_all()
        try:
            self.adapter.close()
        except Exception:
            pass
        self.running = False
