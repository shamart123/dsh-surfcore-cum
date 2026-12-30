"""核心事件队列（M3 服务层前置）。

SessionMachine 是单事件同步状态机，不负责时间戳排序。本模块提供串行事件队列：
- 同一时间戳的事件按「停止类优先」处理（session-state.md 第 7 节硬性要求）；
- 停止类事件只包括看门狗超时、设备掉线和 message 里的 stop.request（页面停止按钮）；
  会话连续活跃到点由状态机在 timer.tick 中累计并自动停机；热键、界面断开和聊天文本不参与停止判定；
- 同一时间戳的同类事件按提交顺序稳定排序；
- 事件时间戳不早于状态机当前时间（旧时间戳按当前时间处理，不倒退时钟）。
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any, Iterable

from .machine import SessionMachine

STOP_EVENTS = frozenset({
    "watchdog.timeout",
    "device.disconnected",
})


def is_stop_event(event: str, data: Any = None) -> bool:
    """判断一个队列事件是否属于「停止类」，用于同时间戳优先排序。"""
    if event in STOP_EVENTS:
        return True
    if event == "message" and isinstance(data, dict):
        mtype = data.get("type")
        payload = data.get("payload") or {}
        if mtype == "stop.request":
            return True
    return False


@dataclass(frozen=True)
class QueuedEvent:
    ts: int
    seq: int
    event: str
    data: Any = None
    stop_priority: bool = False


class EventQueue:
    """串行事件队列；所有状态变更都经由 drain() 按顺序落入状态机。"""

    def __init__(self, machine: SessionMachine) -> None:
        self.machine = machine
        self._pending: deque[QueuedEvent] = deque()
        self._seq = 0

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    def submit(self, event: str, data: Any = None, *, ts: int | None = None) -> int:
        """提交一个事件；ts 缺省为状态机当前时刻。返回提交序号。"""
        event_ts = self.machine.now if ts is None else int(ts)
        self._seq += 1
        self._pending.append(
            QueuedEvent(
                ts=event_ts,
                seq=self._seq,
                event=event,
                data=data,
                stop_priority=is_stop_event(event, data),
            )
        )
        return self._seq

    def submit_batch(self, events: Iterable[dict[str, Any]]) -> list[int]:
        """批量提交事件；每项形如 {event, data?, ts?}。"""
        seqs: list[int] = []
        for item in events:
            if "event" not in item:
                raise ValueError("队列事件缺少 event 字段")
            seqs.append(
                self.submit(
                    item["event"],
                    item.get("data"),
                    ts=item.get("ts"),
                )
            )
        return seqs

    def drain(self) -> list[QueuedEvent]:
        """按 (ts, 停止类优先, 提交顺序) 串行处理全部待处理事件。"""
        if not self._pending:
            return []
        initial_now = self.machine.now
        items = sorted(
            self._pending,
            key=lambda item: (
                max(item.ts, initial_now),
                0 if item.stop_priority else 1,
                item.seq,
            ),
        )
        self._pending.clear()
        processed: list[QueuedEvent] = []
        for index, item in enumerate(items):
            try:
                if item.ts > self.machine.now:
                    self.machine.advance(item.ts - self.machine.now)
                self.machine.handle_event(item.event, item.data)
                processed.append(item)
            except Exception:
                # 失败事件之后尚未处理的事件（尤其是 stop.request / 看门狗）
                # 不能随着本次异常一起丢失：放回队首，下一次 drain 能继续处理。
                remaining = items[index + 1:]
                for pending in reversed(remaining):
                    self._pending.appendleft(pending)
                raise
        return processed

    def tick(self, now_ms: int) -> list[QueuedEvent]:
        """推进时钟并生成到期的计时事件，再处理全部事件。

        推进时钟并用 timer.tick 驱动到期/活跃计时；连续活跃达到 session_cap_ms 由核心停机。
        """
        now = int(now_ms)
        if now > self.machine.now:
            self.machine.advance(now - self.machine.now)
        machine = self.machine
        if (
            machine.state == "cooldown"
            and machine.cooldown_until is not None
            and machine.now >= machine.cooldown_until
        ):
            self.submit("timer.cooldown_end", ts=machine.now)
        self.submit("timer.tick", ts=machine.now)
        return self.drain()
