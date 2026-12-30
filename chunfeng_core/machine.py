"""核心会话状态机（M2）。

按 `contracts/session-state.md` 实现五个状态、停止、冷却、上限、队列与节拍。
不依赖第三方库，也不直接操作硬件或网络；时钟由调用方通过 advance() 推进。
"""
from __future__ import annotations

import uuid
from collections import deque
from typing import TYPE_CHECKING, Any

from . import protocol

if TYPE_CHECKING:
    from .store import Store

DEFAULT_CAPS: dict[str, int] = {
    "max_level": 20,
    "max_command_ms": 3000,
    "min_interval_ms": 700,
    "session_cap_ms": 1_200_000,
    "watchdog_ms": 2000,
    "cooldown_ms": 0,
}
DEFAULT_DEVICE_KINDS = ("vibration", "suction")
# 聊天文本不在这里做任何停词/关键词判断：自然语言的含义由模型结合上下文理解。
# 停止设备有两条确定性路径：用户停止按钮、设备连续活跃达到 session_cap_ms；
# 硬件掉线/看门狗只做归零兜底，任何停止路径都必须由用户手动恢复后重新开始。


class SessionMachine:
    def __init__(
        self,
        *,
        state: str = "idle",
        device_connected: bool = False,
        control_owner: str | None = None,
        stop_reason: str | None = None,
        stop_at: int = 0,
        elapsed_ms: int = 0,
        device_id: str = "mock-1",
        device_name: str = "Mock",
        kinds: tuple[str, ...] | list[str] = DEFAULT_DEVICE_KINDS,
        caps: dict[str, int] | None = None,
        now: int = 0,
        session_id: str | None = None,
        store: "Store | None" = None,
        hold_ai_intents: bool = False,
    ) -> None:
        if state not in ("idle", "connected", "active", "stopped", "cooldown"):
            raise ValueError(f"unknown state: {state}")
        if device_connected and state == "idle":
            raise ValueError("idle 状态不能同时标记设备在线")
        # cooldown 起始态允许设备离线：契约向量用它验证 resume 的优先级
        # （设备离线 → device_not_connected，先于 not_stopped）。
        if not device_connected and state in ("connected", "active"):
            raise ValueError(f"{state} 状态需要设备在线")
        if state == "active" and control_owner not in ("ai", "manual"):
            raise ValueError("active 状态必须指定 control_owner 为 ai 或 manual")

        self.state = state
        self.device_connected = bool(device_connected)
        self.control_owner = control_owner if state == "active" else None
        self.device_id = device_id
        self.device_name = device_name
        self.device_kinds = tuple(kinds)
        self.caps = dict(DEFAULT_CAPS)
        if caps:
            self.caps.update(caps)
        self.now = int(now)
        self.store = store
        self.hold_ai_intents = bool(hold_ai_intents)
        self.held_intents: dict[str, dict[str, Any]] = {}

        self.stop: dict[str, Any] | None = None
        if state == "stopped":
            self.stop = {
                "reason": stop_reason or "button",
                "at": int(stop_at),
                "manual_resume_required": True,
            }
        self.session: dict[str, Any] | None = None
        self._instance = uuid.uuid4().hex[:8]
        self._session_seq = 0
        if state == "active":
            self.session = {
                "id": session_id or self._new_session_id(),
                "started_at": max(0, self.now - int(elapsed_ms)),
                "cap_ms": self.caps["session_cap_ms"],
            }
        self.elapsed_ms = int(elapsed_ms) if state == "active" else 0
        self.cooldown_until: int | None = (
            self.now + int(self.caps["cooldown_ms"]) if state == "cooldown" else None
        )

        self.outputs: dict[str, int] = {k: 0 for k in self.device_kinds}
        self.active_until: dict[str, int] = {}
        self._active_from: dict[str, int] = {}
        self._timer_last_at = self.now
        self._idle_since: int | None = self.now if state == "active" else None
        self.queue: deque[dict[str, Any]] = deque()
        self.last_command: dict[str, Any] | None = None
        self.last_dispatch_at: int | None = None
        self.audit: list[dict[str, Any]] = []
        self.model_calls = 0
        self.last_error: str | None = None
        self.ignored_intents = 0
        self.outbox: list[dict[str, Any]] = []
        self.effects: list[dict[str, Any]] = []
        self._msg_seq = 0
        self._err_seq = 0
        self._error_count = 0
        self._pending_audits: list[tuple[str, int]] = []

    # ------------------------------------------------------------------ 时钟
    def advance(self, ms: int) -> int:
        if ms < 0:
            raise ValueError("时间只能往前走")
        self.now += int(ms)
        return self.now

    # ------------------------------------------------------------------ 对外事件入口
    def handle_event(self, event: str, data: Any = None) -> None:
        before = self._state_key()
        if event == "device.connected":
            self._device_connected()
        elif event == "device.disconnected":
            self._device_disconnected()
        elif event == "message":
            self._handle_message(data)
        elif event == "turn.reply":
            self._handle_turn_reply(data)
        elif event == "ui.disconnected":
            pass
        elif event == "watchdog.timeout":
            self._stop("watchdog")
        elif event == "timer.session_cap":
            if self.state == "active":
                self.elapsed_ms = self.caps["session_cap_ms"]
                self._stop("session_cap")
        elif event == "timer.cooldown_end":
            self._cooldown_end()
        elif event == "timer.tick":
            self._tick()
        elif event == "stop.hotkey":
            pass
        elif event == "stop.system":
            self._stop("system")
        else:
            self._emit_error("internal_error", f"未知事件: {event}")
        changed = self._state_key() != before
        audits = self._pending_audits
        self._pending_audits = []
        if changed:
            self._emit_snapshot()
        if self.store is not None and (changed or audits):
            payload = self.snapshot()
            payload["evidence"] = self._evidence()
            self.store.record_transition(self.now, event, payload, audits)

    # ------------------------------------------------------------------ 设备连接
    def _device_connected(self) -> None:
        self.device_connected = True
        if self.state == "idle":
            self.state = "connected"
            self.control_owner = None
            self.stop = None
            self.session = None
            self.cooldown_until = None
            self._zero_all()
            self.queue.clear()

    def _device_disconnected(self) -> None:
        self.device_connected = False
        if self.state == "connected":
            self.state = "idle"
            self.control_owner = None
            self.stop = None
            self.session = None
            self.cooldown_until = None
            self._zero_all()
            self.queue.clear()
        elif self.state in ("active", "cooldown"):
            self._stop("device_lost")
        else:
            # idle / stopped：只更新在线标志，不绕过停机锁
            self._zero_all()
            self.queue.clear()

    # ------------------------------------------------------------------ 停止
    def _stop(self, reason: str) -> None:
        if self.state != "stopped":
            self.state = "stopped"
            self.stop = {
                "reason": reason,
                "at": self.now,
                "manual_resume_required": True,
            }
            self.control_owner = None
            self.session = None
        # 幂等：已在 stopped 时保留原 stop.reason / stop.at，只补一次归零与审计
        self.queue.clear()
        self._zero_all()
        self.elapsed_ms = 0
        self.audit.append({"reason": reason, "at": self.now})
        self.effects.append({"type": "stop_all", "reason": reason, "at": self.now})
        self._pending_audits.append((reason, self.now))

    def _zero_all(self) -> None:
        for kind in self.outputs:
            self.outputs[kind] = 0
        self.active_until.clear()
        self._active_from.clear()
        self.held_intents.clear()
        self._timer_last_at = self.now
        self._idle_since = None

    # ------------------------------------------------------------------ 消息分发
    def _handle_message(self, msg: Any) -> None:
        ok, err = protocol.validate_inbound(msg)
        if not ok:
            self._emit_error("internal_error", f"消息格式不合格: {err}")
            return
        mtype = msg["type"]
        p = msg["payload"]
        if mtype == "ping":
            self._emit("pong", {}, reply_to=msg["id"])
        elif mtype == "stop.request":
            self._stop("button")
        elif mtype == "chat.send":
            self._handle_chat_send(p["text"])
        elif mtype == "session.start":
            self._handle_start(p["controller"])
        elif mtype == "session.resume":
            self._handle_resume()
        elif mtype == "control.set":
            self._handle_control_set(p["owner"])
        elif mtype == "manual.command":
            self._handle_manual(p)

    def _handle_chat_send(self, text: str) -> None:
        # 模型端口尚未接入；状态机只负责计数，表示“这条消息会交给模型”
        self.model_calls += 1

    def _handle_start(self, controller: str) -> None:
        if not self.device_connected:
            self._emit_error("device_not_connected", "设备还没连上")
            return
        if self.state == "stopped":
            self._emit_error("must_resume_first", "已停止，请先手动恢复")
            return
        if self.state != "connected":
            self._emit_error("invalid_state", "当前状态不能开始")
            return
        self.state = "active"
        self.control_owner = controller
        self.stop = None
        self.session = {
            "id": self._new_session_id(),
            "started_at": self.now,
            "cap_ms": self.caps["session_cap_ms"],
        }
        self.elapsed_ms = 0
        self.queue.clear()
        self._zero_all()
        self._idle_since = self.now

    def _handle_resume(self) -> None:
        if not self.device_connected:
            self._emit_error("device_not_connected", "设备不在线")
            return
        if self.state != "stopped":
            self._emit_error("not_stopped", "当前不在停止状态")
            return
        self.stop = None
        self.control_owner = None
        self.session = None
        self.queue.clear()
        self._zero_all()
        self.state = "connected"
        self.cooldown_until = None

    def _cooldown_end(self) -> None:
        if self.state != "cooldown":
            return
        if not self.device_connected:
            # 初始/恢复期离线冷却态：冷却到点也不能凭空变成"设备在线可开"，
            # 按设备丢失进 stopped，等设备回来后由用户手动 resume。
            self._stop("device_lost")
            return
        self.state = "connected"
        self.control_owner = None
        self.stop = None
        self.session = None
        self.cooldown_until = None
        self.queue.clear()

    def _handle_control_set(self, owner: str) -> None:
        if self.state != "active":
            self._emit_error("not_active", "当前不在运行状态")
            return
        if owner == self.control_owner:
            return  # 与当前控制权相同：no-op，不清队列
        self.control_owner = owner
        self.held_intents.clear()
        self.queue.clear()  # 只清未下发的待发命令，当前执行中的那条不受影响

    # ------------------------------------------------------------------ 手动命令
    def _handle_manual(self, payload: dict[str, Any]) -> None:
        if self.state != "active" or self.control_owner != "manual":
            self._emit_error("not_manual_control", "当前不是手动控制")
            return
        kind = payload["kind"]
        if kind not in self.device_kinds:
            self._emit_error("unsupported_capability", f"设备不支持 {kind}")
            return
        cmd = self._clamp_intent(payload)
        if not self.queue and self._pace_allowed():
            self._dispatch(cmd)
        elif len(self.queue) >= 8:
            self._emit_error("queue_full", "待发队列已满")
        else:
            self.queue.append(cmd)

    # ------------------------------------------------------------------ 模型回合
    def _handle_turn_reply(self, payload: Any) -> None:
        ok, err = protocol.validate_model_output(payload)
        if not ok:
            self._emit_error("invalid_model_output", f"模型输出格式不合格: {err}")
            return
        self._emit_message("assistant", payload["reply"], voice_cue=payload.get("voice_cue"))
        self.apply_ai_intents(payload["device_intents"])

    def apply_ai_intents(self, intents: list[dict[str, Any]]) -> bool:
        """向处于 AI 控制中的会话提交一组意图（不产生聊天消息）。

        模型回合和节拍导演共用同一套上限、节流、队列与 held_intents 逻辑；
        手动接管或停止后调用方会收到 False，不会偷偷夺回控制权。
        """
        if self.state != "active" or self.control_owner != "ai":
            self.ignored_intents += len(intents)
            return False
        immediate = True
        for intent in intents:
            kind = intent["kind"]
            if kind not in self.device_kinds:
                self._emit_error("unsupported_capability", f"设备不支持 {kind}")
                continue
            cmd = self._clamp_intent(intent)
            if cmd["level"] > 0:
                self.held_intents[kind] = cmd
            else:
                self.held_intents.pop(kind, None)
            if immediate and not self.queue and self._pace_allowed():
                self._dispatch(cmd)
            elif len(self.queue) >= 8:
                self._emit_error("queue_full", "待发队列已满")
            else:
                self.queue.append(cmd)
            immediate = False
        return True

    def _clamp_intent(self, intent: dict[str, Any]) -> dict[str, Any]:
        return {
            "kind": intent["kind"],
            "level": max(0, min(intent["level"], self.caps["max_level"])),
            "duration_ms": max(1, min(intent["duration_ms"], self.caps["max_command_ms"])),
        }

    # ------------------------------------------------------------------ 队列与节拍
    def _pace_allowed(self) -> bool:
        if self.last_dispatch_at is None:
            return True
        return (self.now - self.last_dispatch_at) >= self.caps["min_interval_ms"]

    def _dispatch(self, cmd: dict[str, Any]) -> None:
        kind = cmd["kind"]
        if (
            cmd["level"] > 0
            and self._idle_since is not None
            and self.now - self._idle_since >= self.IDLE_RESET_MS
            and self.elapsed_ms > 0
        ):
            self.elapsed_ms = 0
        self.outputs[kind] = cmd["level"]
        if cmd["level"] > 0:
            self.active_until[kind] = self.now + cmd["duration_ms"]
            self._active_from[kind] = self.now
            self._idle_since = None
        else:
            self.active_until.pop(kind, None)
            self._active_from.pop(kind, None)
        self.last_command = dict(cmd)
        self.last_dispatch_at = self.now
        self.effects.append({
            "type": "set",
            "kind": cmd["kind"],
            "level": cmd["level"],
            "duration_ms": cmd["duration_ms"],
            "at": self.now,
        })

    def _expire(self) -> None:
        for kind in list(self.active_until):
            if self.now >= self.active_until[kind]:
                self.outputs[kind] = 0
                del self.active_until[kind]
                self._active_from.pop(kind, None)

    IDLE_RESET_MS = 120_000

    def _active_duration_between(self, start: int, end: int) -> int:
        """计算 [start, end) 内设备实际有输出（或正在执行命令）的毫秒数。"""
        if end <= start:
            return 0
        intervals: list[tuple[int, int]] = []
        for kind, until in self.active_until.items():
            if self.outputs.get(kind, 0) <= 0:
                continue
            begin = self._active_from.get(kind, start)
            lo = max(start, begin)
            hi = min(end, until)
            if hi > lo:
                intervals.append((lo, hi))
        if not intervals:
            return 0
        intervals.sort()
        total = 0
        cur_lo, cur_hi = intervals[0]
        for lo, hi in intervals[1:]:
            if lo <= cur_hi:
                cur_hi = max(cur_hi, hi)
            else:
                total += cur_hi - cur_lo
                cur_lo, cur_hi = lo, hi
        total += cur_hi - cur_lo
        return total

    def _advance_usage_timer(self) -> None:
        """按设备活跃输出累计使用时长；空闲超过 IDLE_RESET_MS 归零。"""
        previous_until = list(self.active_until.values())
        delta = self._active_duration_between(self._timer_last_at, self.now)
        if delta > 0:
            self.elapsed_ms = min(
                self.caps["session_cap_ms"], self.elapsed_ms + delta
            )
        self._timer_last_at = self.now
        self._expire()
        if self.active_until:
            self._idle_since = None
        else:
            if previous_until:
                idle_at = min(self.now, max(previous_until))
                if self._idle_since is None or idle_at > self._idle_since:
                    self._idle_since = idle_at
            elif self._idle_since is None:
                self._idle_since = self.now
            if (
                self._idle_since is not None
                and self.now - self._idle_since >= self.IDLE_RESET_MS
                and self.elapsed_ms > 0
            ):
                self.elapsed_ms = 0

    def _tick(self) -> None:
        if self.state != "active":
            return
        self._advance_usage_timer()
        if self.elapsed_ms >= self.caps["session_cap_ms"]:
            self._stop("session_cap")
            return
        if self.queue and self._pace_allowed():
            self._dispatch(self.queue.popleft())
        elif self.hold_ai_intents and self.control_owner == "ai" and not self.queue:
            margin = max(1000, self.caps["min_interval_ms"] + 300)
            for kind, cmd in list(self.held_intents.items()):
                if kind not in self.device_kinds:
                    self.held_intents.pop(kind, None)
                    continue
                until = self.active_until.get(kind)
                if until is not None and until - self.now > margin:
                    continue
                if self._pace_allowed():
                    self._dispatch({
                        "kind": kind,
                        "level": cmd["level"],
                        "duration_ms": self.caps["max_command_ms"],
                    })
                    # 一个 tick 只下发一条节拍命令，避免 min_interval_ms=0 时
                    # 同一时刻把多个 kind 的命令一起放出去。
                    break

    # ------------------------------------------------------------------ 对外状态
    def actual_fields(self) -> dict[str, Any]:
        """测试向量与验收要看的字段；与 protocol.state.snapshot 内部状态对应。"""
        return {
            "state": self.state,
            "control_owner": self.control_owner,
            "stop_reason": self.stop["reason"] if self.stop else None,
            "stop_at": self.stop["at"] if self.stop else None,
            "manual_resume_required": bool(self.stop and self.stop.get("manual_resume_required")),
            "device_levels": {k: self.outputs.get(k, 0) for k in self.device_kinds},
            "last_command": dict(self.last_command) if self.last_command else None,
            "queue_empty": len(self.queue) == 0,
            "model_calls": self.model_calls,
            "error_code": self.last_error,
            "audit": [entry["reason"] for entry in self.audit],
            "session_started": self.session is not None,
        }

    def snapshot(self) -> dict[str, Any]:
        """协议 state.snapshot 的 payload（不含信封）。"""
        session = None
        if self.session:
            session = dict(self.session)
            session["elapsed_ms"] = max(0, int(self.elapsed_ms))
        return {
            "state": self.state,
            "control_owner": self.control_owner,
            "stop": dict(self.stop) if self.stop else None,
            "session": session,
            "device": {
                "connected": self.device_connected,
                "id": self.device_id,
                "name": self.device_name,
                "kinds": list(self.device_kinds),
            },
            "caps": dict(self.caps),
        }

    def _state_key(self) -> tuple[Any, ...]:
        return (
            self.state,
            self.control_owner,
            self.stop["reason"] if self.stop else None,
            self.stop["at"] if self.stop else None,
            self.session["id"] if self.session else None,
            tuple(sorted(self.outputs.items())),
            tuple((c["kind"], c["level"], c["duration_ms"]) for c in self.queue),
            self.last_command["kind"] if self.last_command else None,
            self.last_command["level"] if self.last_command else None,
            self.last_command["duration_ms"] if self.last_command else None,
            self.last_dispatch_at,
            self.cooldown_until,
            self.device_connected,
            self.model_calls,
            self.ignored_intents,
            self.last_error,
            self._error_count,
        )

    # ------------------------------------------------------------------ 出站小工具
    def _evidence(self) -> dict[str, Any]:
        """随 session_events 落库的证据：模型调用 / 忽略意图 / 错误。"""
        return {
            "model_calls": self.model_calls,
            "ignored_intents": self.ignored_intents,
            "last_error": self.last_error,
            "error_count": self._error_count,
        }

    def _emit_snapshot(self) -> None:
        """state.snapshot 的唯一出口：每次状态真的变了就进 outbox。"""
        self._emit("state.snapshot", self.snapshot())

    def _emit(self, mtype: str, payload: dict[str, Any], *, reply_to: str | None = None) -> None:
        self._msg_seq += 1
        msg: dict[str, Any] = {
            "v": 1,
            "type": mtype,
            "id": f"out-{self._instance}-{self._msg_seq}",
            "ts": self.now,
            "payload": payload,
        }
        if reply_to is not None:
            msg["reply_to"] = reply_to
        self.outbox.append(msg)

    def _emit_error(self, code: str, message: str) -> None:
        self.last_error = code
        self._error_count += 1
        self._emit("error", {"code": code, "message": message[:500]})

    def _emit_message(self, role: str, text: str, *, voice_cue: str | None = None) -> None:
        self._msg_seq += 1
        payload: dict[str, Any] = {
            "message_id": f"msg-{self._instance}-{self._msg_seq}",
            "role": role,
            "text": text,
            "final": True,
            "at": self.now,
        }
        if voice_cue:
            payload["voice_cue"] = voice_cue
        self._emit("message", payload)

    def _new_session_id(self) -> str:
        self._session_seq += 1
        return f"session-{self._instance}-{self._session_seq}"
