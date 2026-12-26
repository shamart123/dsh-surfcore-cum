"""设备侧安全总督：armed 租约、独立上限、节拍、超时归零。

这里是 M1 的设备守护内部安全逻辑，不代替 M2 的核心会话状态机。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Limits:
    max_level: int = 20
    max_command_ms: int = 3000
    min_interval_ms: int = 700

    def __post_init__(self) -> None:
        if (
            isinstance(self.max_level, bool)
            or not isinstance(self.max_level, int)
            or not 0 <= self.max_level <= 100
        ):
            raise ValueError("max_level must be in [0, 100]")
        if (
            isinstance(self.max_command_ms, bool)
            or not isinstance(self.max_command_ms, int)
            or self.max_command_ms < 1
        ):
            raise ValueError("max_command_ms must be >= 1")
        if (
            isinstance(self.min_interval_ms, bool)
            or not isinstance(self.min_interval_ms, int)
            or self.min_interval_ms < 0
        ):
            raise ValueError("min_interval_ms must be >= 0")

    def to_payload(self) -> dict[str, int]:
        return {
            "max_level": self.max_level,
            "max_command_ms": self.max_command_ms,
            "min_interval_ms": self.min_interval_ms,
        }


@dataclass(frozen=True)
class AppliedCommand:
    kind: str
    level: int
    duration_ms: int

    def to_payload(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "level": self.level,
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True)
class TickResult:
    """一次时钟推进的结果；不持有任何硬件输出状态。"""

    watchdog: bool = False
    expired_kinds: tuple[str, ...] = ()


class SafetyGovernor:
    """纯逻辑、可注入逻辑时钟的安全守卫。

    关键约束：
    - arm 之前必须收到过心跳，且心跳不得已达到 watchdog_ms；
    - set 前必须 armed，且距离上一条已接受命令 >= min_interval_ms；
    - 强度/时长按守护自身绝对上限再钳一次；
    - arm 状态下心跳达到 watchdog_ms 没更新 → 立即归零并解除 armed；
    - 任何 stop 都清空到期表和节拍基点。

    这里只保存策略状态（武装、心跳、到期时刻）；硬件各通道的当前输出只由
    DeviceAdapter 持有，由 DeviceDaemon 协调“策略事件 → 硬件归零”。
    """

    def __init__(self, limits: Limits, watchdog_ms: int) -> None:
        if isinstance(watchdog_ms, bool) or not isinstance(watchdog_ms, int) or watchdog_ms < 1:
            raise ValueError("watchdog_ms must be >= 1")
        self.limits = limits
        self.watchdog_ms = watchdog_ms
        self.armed = False
        self.last_heartbeat_ms: int | None = None
        self.last_set_ms: int | None = None
        self.deadlines: dict[str, int] = {}

    # ---------- 连接生命周期 ----------

    def attach_kinds(self, kinds: list[str]) -> None:
        """新设备连接：清掉上一台设备的武装/节拍/心跳租约。"""
        self.deadlines.clear()
        self.armed = False
        self.last_set_ms = None
        self.last_heartbeat_ms = None

    def detach(self) -> None:
        """设备断开：清空策略状态与心跳租约。"""
        self.deadlines.clear()
        self.armed = False
        self.last_set_ms = None
        self.last_heartbeat_ms = None

    # ---------- 心跳与武装 ----------

    def heartbeat(self, now_ms: int) -> None:
        self.last_heartbeat_ms = now_ms

    def _lease_error(self, now_ms: int) -> str | None:
        if self.last_heartbeat_ms is None:
            return "not_armed"
        if now_ms - self.last_heartbeat_ms >= self.watchdog_ms:
            return "lease_expired"
        return None

    def arm(self, now_ms: int) -> tuple[bool, str | None]:
        err = self._lease_error(now_ms)
        if err is not None:
            if err == "lease_expired":
                self.stop(now_ms, "watchdog")
            return False, err
        self.armed = True
        return True, None

    # ---------- 输出命令 ----------

    def validate_set(
        self,
        kind: str,
        level: int,
        duration_ms: int,
        supported_kinds: set[str],
        now_ms: int,
    ) -> tuple[AppliedCommand | None, str | None]:
        lease_err = self._lease_error(now_ms)
        if lease_err is not None:
            if lease_err == "lease_expired":
                self.stop(now_ms, "watchdog")
            return None, lease_err
        if not self.armed:
            return None, "not_armed"
        if kind not in supported_kinds:
            return None, "unsupported_capability"
        if (
            self.last_set_ms is not None
            and now_ms - self.last_set_ms < self.limits.min_interval_ms
        ):
            return None, "invalid_command"

        clamped_level = max(0, min(level, self.limits.max_level))
        clamped_duration = max(1, min(duration_ms, self.limits.max_command_ms))
        if clamped_level == 0:
            self.deadlines.pop(kind, None)
        else:
            self.deadlines[kind] = now_ms + clamped_duration
        self.last_set_ms = now_ms
        return AppliedCommand(kind, clamped_level, clamped_duration), None

    # ---------- 停止与计时 ----------

    def stop(self, now_ms: int, reason: str | None = None) -> None:
        self.deadlines.clear()
        self.armed = False
        self.last_set_ms = None

    def tick(self, now_ms: int) -> TickResult:
        """推进到期与看门狗；返回需要守护去执行的策略事件。"""
        if self.armed and self._lease_error(now_ms) is not None:
            self.stop(now_ms, "watchdog")
            return TickResult(watchdog=True)
        expired = tuple(
            kind
            for kind, deadline in self.deadlines.items()
            if now_ms >= deadline
        )
        for kind in expired:
            del self.deadlines[kind]
        return TickResult(expired_kinds=expired)

    def next_deadline_ms(self) -> int | None:
        """下一次需要 tick 的逻辑时刻（到期或看门狗），没有则 None。"""
        candidates: list[int] = []
        if self.armed and self.last_heartbeat_ms is not None:
            candidates.append(self.last_heartbeat_ms + self.watchdog_ms)
        candidates.extend(self.deadlines.values())
        return min(candidates) if candidates else None
