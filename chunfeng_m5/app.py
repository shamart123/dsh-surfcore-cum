"""M3 本机核心服务：事件队列、SQLite、WebSocket 广播、Mock 设备与占位 Brain 编排。"""
from __future__ import annotations

import base64
import json
import queue
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlsplit

from chunfeng_core import DEFAULT_CAPS, EventQueue, SessionMachine
from chunfeng_core import protocol
from chunfeng_device.adapters import available_backends

from .brain import BEIJING_TZ, FIXED_RULES, MODEL_STAGES, BrainProvider, ModelBrain, PlaceholderBrain, beijing_time_text
from .diagnostics import build_diagnostics_payload
from .guard import guard_user_text
from .persona import (
    DEFAULT_MEMORY_CARD,
    DEFAULT_PERSONA_CARD,
    DEFAULT_PERSONA_NAME,
    ContextProvider,
    MEMORY_KINDS,
)
from .rhythm import RhythmDirector
from .secret_store import SecretStoreError, protect_secret, unprotect_secret
from .screen import ScreenError, is_loopback_url, parse_image_data_url
from .store import AppStore
from .surfcore import SurfCoreBrain, SurfCoreClient

DEFAULT_KINDS = ("vibration", "suction")
BUILTIN_PORTRAITS = (
    ("placeholder", "表情占位", "占位立绘 · 随状态切换表情", None),
    ("deepseek-maid", "DeepSeek 娘原图", "绘师 ZipZipPipe · CC BY-NC-SA 4.0（非商用）", "/static/assets/portraits/deepseek-maid.jpg"),
)
PORTRAIT_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
MAX_PORTRAIT_BYTES = 8 * 1024 * 1024


def _url_origin(url: Any) -> tuple[str, str, int | None]:
    """Return a credential-binding origin key (scheme, host, port)."""
    try:
        parsed = urlsplit(str(url or "").strip())
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower()
        if scheme not in ("http", "https") or not host:
            return ("", "", None)
        default_port = 443 if scheme == "https" else 80
        return (scheme, host, parsed.port or default_port)
    except ValueError:
        return ("", "", None)

# 沉默后的可选续句：点到为止，一次用户消息最多一次，每会话有上限与最小间隔。
FOLLOWUP_DELAY_MS = 25_000
FOLLOWUP_MIN_GAP_MS = 90_000
FOLLOWUP_MAX_PER_SESSION = 3

# 聊天静默一段时间后的挂机主动：只对页面内对话，不占用 SurfCore 的 QQ 主动目的排程。
IDLE_PROACTIVE_DELAY_MS = 10 * 60_000
IDLE_PROACTIVE_MIN_GAP_MS = 30 * 60_000
IDLE_PROACTIVE_DAILY_MAX = 6
IDLE_QUIET_START_MINUTE = 60      # 北京时间 01:00 起
IDLE_QUIET_END_MINUTE = 8 * 60    # 到 08:00 止

# 屏幕主动搭话的最短防刷屏间隔（兜底，不是到点必须说话的闹钟）。
SCREEN_PROACTIVE_MIN_MS = 4_500
SCREEN_CHAT_QUIET_MS = 4_000

# AI 控制灵敏度（百分比）：只放大/缩小 AI 对话下发的设备档位，最终仍受安全上限约束。
AI_SENSITIVITY_MIN = 50
AI_SENSITIVITY_MAX = 200
AI_SENSITIVITY_DEFAULT = 100

# 连续通话模式下，模型回复在服务端按小块流式广播；普通聊天仍一次广播全文。
# 默认按接近真人的中文打字节奏逐字出现（约 10 字/秒，标点后自然停顿）。
CALL_STREAM_BASE_MS = 68


class ChunfengApp:
    def __init__(
        self,
        db_path: str = ":memory:",
        caps: dict[str, int] | None = None,
        mock: bool = True,
        brain: BrainProvider | None = None,
        now_ms: int | None = None,
        scheduler: bool = True,
        clock: Callable[[], int] | None = None,
        device_id: str = "mock-1",
        device_name: str = "Mock 按摩器",
        kinds: tuple[str, ...] = DEFAULT_KINDS,
        battery: int | None = 82,
        device_backend: str | None = None,
        device_client: Any = None,
        model_post: Any = None,
        surfcore_client: Any = None,
        portraits_dir: str | Path | None = None,
        auto_connect: bool = False,
    ) -> None:
        self.lock = threading.RLock()
        self._model_lock = threading.Lock()
        self._closed = False
        self._exit_requested = threading.Event()
        self._clock = clock or (lambda: int(time.time() * 1000))
        now = int(now_ms if now_ms is not None else self._clock())
        self.store = AppStore(db_path)
        self.store.ensure_defaults(now)
        saved_conversation = self.store.get_setting("conversation.active_id")
        if isinstance(saved_conversation, int) and self.store.get_conversation(saved_conversation) is not None:
            self._active_conversation_id = int(saved_conversation)
        else:
            self._active_conversation_id = int(self.store.conversation_id())
            self.store.set_setting("conversation.active_id", self._active_conversation_id)
        self._pending_reply_conversation_id: int | None = None
        if portraits_dir is not None:
            self.portraits_dir = Path(portraits_dir).expanduser().resolve()
        elif db_path != ":memory:":
            self.portraits_dir = Path(db_path).expanduser().resolve().parent / "portraits"
        else:
            from .paths import user_data_dir

            self.portraits_dir = user_data_dir() / "portraits"
        self.known_devices: list[dict[str, Any]] = []
        self._known_devices_path = self._resolve_known_devices_path()
        self._load_known_devices()
        self._migrate_model_secret()
        saved_runtime = self.store.get_setting("runtime.session")
        recovered = self.store.recover_interrupted(now)
        merged_caps = dict(DEFAULT_CAPS)
        if caps:
            merged_caps.update(caps)
        self.machine = SessionMachine(
            state="idle",
            device_connected=False,
            device_id=device_id,
            device_name=device_name,
            kinds=kinds,
            caps=merged_caps,
            now=now,
            store=self.store,
            hold_ai_intents=True,
        )
        self.queue = EventQueue(self.machine)
        self.surfcore_client = surfcore_client or SurfCoreClient()
        self._surfcore_sync_lock = threading.Lock()
        self._surfcore_no_memory_synced: bool | None = False
        self._surfcore_no_memory_pending = False
        self._surfcore_no_memory_error = ""
        self._surfcore_no_memory_last_attempt = 0
        self._surfcore_no_memory_retry_ms = 5_000
        if bool(self.store.get_setting("dev_mode", False)):
            self._sync_surfcore_no_memory(True)
        self.context = ContextProvider(self.store, surfcore=self.surfcore_client)
        self.context.prefetch()
        self.local_brain = ModelBrain(
            self._model_config,
            PlaceholderBrain(),
            post=model_post,
        )
        self.brain: BrainProvider = brain or SurfCoreBrain(
            self.surfcore_client,
            self.local_brain,
            lambda key, default=None: self.store.get_setting(key, default),
        )
        self.kinds = tuple(kinds)
        self.battery = int(battery) if battery is not None else None
        if device_backend is None:
            saved_backend = self.store.get_setting("device_backend")
            if mock and saved_backend in available_backends():
                backend = str(saved_backend)
            else:
                backend = "mock" if mock else "none"
        else:
            backend = str(device_backend)
        if backend not in available_backends() and backend != "none":
            backend = "mock" if mock else "none"
        self.device_backend = backend
        self.mock = backend == "mock"
        self.device_client = device_client
        self.device_devices: list[dict[str, Any]] = []
        self.device_start_error: str | None = None
        self._armed_session: str | None = None
        self.auto_connect = bool(auto_connect)
        self._auto_connect_paused = False
        self._manual_scan_active = False
        self._suppress_connect_awareness = False
        self._auto_connect_thread: threading.Thread | None = None
        self.hotkey_status = "停止只用页面按钮"
        self.clients: set[Any] = set()
        self._clients_lock = threading.RLock()
        self._device_sig: str | None = None
        self._instance = uuid.uuid4().hex[:8]
        self._persist_enabled = False
        self._runtime_sig: str | None = None
        self._user_seq = 0
        self._system_seq = 0
        self._service_seq = 0
        self._turn_seq = 0
        self._timer_broadcast_second = -1
        # ---- 连续通话：服务端流式输出与“用户开口即硬打断”
        self._call_mode = False
        self._active_stream: dict[str, Any] | None = None
        self._stream_threads: list[threading.Thread] = []
        self._pending_interrupts: dict[int, dict[str, Any]] = {}
        self._generating_turn: dict[str, Any] | None = None
        self._interrupted_turns: set[int] = set()
        self.call_stream_base_ms = CALL_STREAM_BASE_MS
        self._sim_seq = 0
        self._real_connect_seq = 0
        self._sim_connect_count = 0
        self._followup_seq = 0
        self._turn_gen = 0
        self._followup_due_ms: int | None = None
        self._followup_gen: int | None = None
        self._followup_conversation_id: int | None = None
        self._followup_session_id: str | None = None
        self._followup_count = 0
        self._last_followup_at: int | None = None
        self._idle_seq = 0
        self._idle_due_ms: int | None = None
        self._idle_gen: int | None = None
        self._idle_conversation_id: int | None = None
        self._idle_last_at: int | None = None
        self._idle_day = ""
        self._idle_count = 0
        self._idle_delay_ms = IDLE_PROACTIVE_DELAY_MS
        self._idle_min_gap_ms = IDLE_PROACTIVE_MIN_GAP_MS
        self._idle_daily_max = IDLE_PROACTIVE_DAILY_MAX
        self._idle_quiet_start_min = IDLE_QUIET_START_MINUTE
        self._idle_quiet_end_min = IDLE_QUIET_END_MINUTE
        saved_stage = str(self.store.get_setting("app.stage", "初起") or "初起")
        self.stage = saved_stage if saved_stage in MODEL_STAGES else "初起"
        self._turn_q: "queue.Queue[tuple[str, str, str | None, int | None, int | None] | None]" = queue.Queue(maxsize=32)
        self._worker = threading.Thread(target=self._brain_loop, name="chunfeng-brain", daemon=True)
        self._worker.start()
        self._stop_event = threading.Event()
        self._scheduler: threading.Thread | None = None
        self._events_thread: threading.Thread | None = None
        self._proactive_cursor: int | None = None
        self._last_device_connected: bool | None = None
        self._last_machine_state: str | None = None
        # ---- M7 视频节奏（快层运动量 → 既有 AI 设备意图；无画面落盘）
        self.rhythm = RhythmDirector()
        self._rhythm_applied = False
        self._rhythm_reason = "idle"
        self._rhythm_kind: str | None = None
        self._rhythm_last_apply_ms: int | None = None
        self._rhythm_updated_at: int | None = None
        # ---- M5.5 屏幕共看（画面只保存在进程内存里）
        self._screen_sig: str | None = None
        self._screen = {
            "status": "off",
            "reason": "",
            "session_started_at": None,
            "last_frame_at": None,
            "last_proactive_at": None,
            "last_offer_at": None,
            "frames": 0,
            "summary": "",
            "session_id": None,
        }
        self._screen_frame: str | None = None
        self._screen_frame_mime = "image/jpeg"
        self._screen_frame_at = 0
        self._screen_session_id: str | None = None
        self._screen_stop_seq = 0
        self._screen_q: "queue.Queue[tuple[str, Any] | None]" = queue.Queue(maxsize=2)
        self._screen_worker = threading.Thread(target=self._screen_loop, name="chunfeng-screen", daemon=True)
        self._screen_worker.start()

        if self.mock:
            self._submit_and_flush("device.connected", ts=now)
        else:
            self._flush_locked()
        self._restore_runtime_locked(saved_runtime, recovered, now)
        self._persist_enabled = True
        self._persist_runtime_locked(force=True)
        if self.device_client is None and self.device_backend not in ("mock", "none"):
            from .device_client import DeviceClient

            self.device_client = DeviceClient(
                self.device_backend,
                on_event=self._on_device_event,
                cwd=Path(__file__).resolve().parents[1],
            )
        if self.device_client is not None and self.device_backend not in ("mock", "none"):
            try:
                self.device_client.start()
            except Exception as exc:  # noqa: BLE001 - 设备后台失败不能让界面服务起不来
                self.device_start_error = str(exc)

        if self.auto_connect:
            self._auto_connect_thread = threading.Thread(
                target=self._auto_connect_loop, name="chunfeng-auto-connect", daemon=True
            )
            self._auto_connect_thread.start()

        if scheduler:
            self._scheduler = threading.Thread(target=self._scheduler_loop, name="chunfeng-scheduler", daemon=True)
            self._scheduler.start()
            self._events_thread = threading.Thread(
                target=self._surfcore_events_loop, name="chunfeng-surfcore-events", daemon=True
            )
            self._events_thread.start()

    # ------------------------------------------------------------------ 时间与主循环
    def _now(self) -> int:
        return max(int(self._clock()), int(self.machine.now))

    def _scheduler_loop(self) -> None:
        while not self._stop_event.wait(0.1):
            try:
                self.tick()
            except Exception:
                # 调度线程不能因为一次异常停掉；下一个周期会重试。
                continue

    # ------------------------------------------------------------------ SurfCore 事件（主动搭话）
    def _surfcore_events_loop(self) -> None:
        while not self._stop_event.wait(0.5):
            try:
                self.poll_surfcore_events_once()
            except Exception:
                # 事件通道异常不能让主服务退出；下一轮重试。
                continue

    def poll_surfcore_events_once(self) -> None:
        """拉取一次 SurfCore 春风载体事件，把主动搭话写入对话并广播。"""
        self._retry_surfcore_no_memory_if_pending()
        brain = getattr(self, "brain", None)
        client = getattr(brain, "client", None)
        if client is None:
            return
        try:
            if client.host() is None:
                return
            result = client.events(since=self._proactive_cursor, wait_ms=10000)
        except Exception:
            return
        if not isinstance(result, dict) or result.get("ok") is False:
            return
        cursor = result.get("cursor")
        if isinstance(cursor, int):
            self._proactive_cursor = cursor
        events = result.get("events")
        if not isinstance(events, list):
            return
        for event in events:
            if isinstance(event, dict) and event.get("type") == "proactive":
                self._receive_proactive_event(event)

    def _receive_proactive_event(self, event: dict[str, Any]) -> None:
        text = str(event.get("text") or "").strip()
        if not text:
            return
        raw_id = str(event.get("id") or event.get("messageId") or uuid.uuid4().hex[:8])
        local_id = ("sc-" + raw_id)[:64]
        now = self._now()
        with self.lock:
            if self._closed:
                return
            conv_id = self.store.conversation_by_session_key(str(event.get("sessionId") or ""))
            if conv_id is None:
                conv_id = int(self._active_conversation_id)
            try:
                self.store.add_message(local_id, "assistant", text, now, conv_id)
            except Exception:
                return
            self._broadcast(
                self._envelope(
                    "message",
                    {
                        "message_id": local_id,
                        "conversation_id": conv_id,
                        "role": "assistant",
                        "text": text,
                        "final": True,
                        "at": now,
                    },
                    msg_id="sc-msg-" + local_id[:32],
                    ts=now,
                )
            )

    def tick(self, now_ms: int | None = None) -> None:
        with self.lock:
            if self._closed:
                return
            now = int(now_ms) if now_ms is not None else self._now()
            self.queue.tick(now)
            self._flush_locked()
            if self.machine.state == "active":
                second = int(self.machine.elapsed_ms // 1000)
                if second != self._timer_broadcast_second:
                    self._timer_broadcast_second = second
                    self._broadcast(self._envelope("state.snapshot", self._state_payload_locked()))
            else:
                self._timer_broadcast_second = -1
            self._maybe_followup_locked(now)
            self._maybe_idle_proactive_locked(now)

    # ------------------------------------------------------------------ M7 视频节奏
    def _rhythm_reason_locked(self) -> str:
        machine = self.machine
        if not self.store.get_setting("age_confirmed", False):
            return "age_required"
        if machine.state != "active":
            return "stopped" if machine.state in ("stopped", "cooldown") else "not_started"
        if machine.control_owner == "manual":
            return "manual"
        if machine.control_owner != "ai":
            return "not_ai"
        if not machine.device_connected:
            return "disconnected"
        if not machine.device_kinds:
            return "no_device"
        return "ok"

    def _rhythm_payload_locked(self) -> dict[str, Any]:
        machine = self.machine
        caps = machine.caps
        return {
            **self.rhythm.snapshot(),
            "applied": bool(self._rhythm_applied),
            "reason": self._rhythm_reason,
            "kind": self._rhythm_kind,
            "last_apply_at": self._rhythm_last_apply_ms,
            "max_level": int(caps.get("max_level", 20)),
            "min_interval_ms": int(caps.get("min_interval_ms", 700)),
            "max_command_ms": int(caps.get("max_command_ms", 3000)),
            "device_state": machine.state,
            "control_owner": machine.control_owner,
            "device_connected": bool(machine.device_connected),
        }

    def rhythm_payload(self) -> dict[str, Any]:
        with self.lock:
            return self._rhythm_payload_locked()

    def submit_rhythm(self, motion: Any, playing: Any = True) -> tuple[bool, dict[str, Any] | str]:
        """接收一帧运动量并把它映射为设备意图。

        只向 AI 控制中的会话下发；手动接管、已停止、未连接时只更新本地节奏显示，
        不会改控制权，也不会为了“节奏”产生第二条停止入口。
        """
        with self.lock:
            if self._closed:
                return False, "服务未运行"
            if not self.store.get_setting("age_confirmed", False):
                return False, "请先完成 18+ 年龄确认"
            now = self._now()
            max_level = int(self.machine.caps.get("max_level", 20))
            try:
                snap = self.rhythm.update(motion, bool(playing), now, max_level=max_level)
            except ValueError as exc:
                return False, str(exc)
            self._rhythm_updated_at = now
            if not bool(playing):
                self._rhythm_applied = False
                self._rhythm_reason = "paused"
                return True, self._rhythm_payload_locked()
            reason = self._rhythm_reason_locked()
            if reason != "ok":
                self._rhythm_applied = False
                self._rhythm_reason = reason
                return True, self._rhythm_payload_locked()
            machine = self.machine
            kinds = list(machine.device_kinds)
            kind = "vibration" if "vibration" in kinds else kinds[0]
            min_interval = int(machine.caps.get("min_interval_ms", 700))
            if (
                self._rhythm_last_apply_ms is not None
                and now - self._rhythm_last_apply_ms < min_interval
            ):
                self._rhythm_applied = False
                self._rhythm_reason = "pacing"
                return True, self._rhythm_payload_locked()
            duration_ms = int(machine.caps.get("max_command_ms", 3000))
            applied = machine.apply_ai_intents([
                {"kind": kind, "level": int(snap["intensity"]), "duration_ms": duration_ms}
            ])
            if not applied:
                self._rhythm_applied = False
                self._rhythm_reason = self._rhythm_reason_locked()
                return True, self._rhythm_payload_locked()
            self._rhythm_applied = True
            self._rhythm_reason = "ok"
            self._rhythm_kind = kind
            self._rhythm_last_apply_ms = now
            self._flush_locked()
            return True, self._rhythm_payload_locked()

    def _session_id_locked(self) -> str | None:
        session = self.machine.session
        if isinstance(session, dict) and session.get("id"):
            return str(session["id"])
        return None

    def _followup_allowed_locked(self) -> bool:
        """SurfCore 宿主可用，或本机自带模型可用时，才允许沉默续句。"""
        mode = str(self.store.get_setting("brain.provider", "auto") or "auto")
        host = self.surfcore_client.host()
        if mode == "surfcore":
            return host is not None
        if mode == "auto" and host is not None:
            return True
        cfg = self._model_config()
        if not (cfg["enabled"] and cfg["base_url"] and cfg["name"]):
            return False
        return True

    def _beijing_now_parts(self, now: int) -> tuple[str, int]:
        stamp = datetime.fromtimestamp(float(now) / 1000.0, BEIJING_TZ)
        return stamp.strftime("%Y-%m-%d"), stamp.hour * 60 + stamp.minute

    def _idle_allowed_locked(self, now: int) -> bool:
        if self.machine.state not in ("active", "connected", "stopped", "cooldown"):
            return False
        if not self._followup_allowed_locked():
            return False
        day, minute = self._beijing_now_parts(now)
        if day != self._idle_day:
            self._idle_day = day
            self._idle_count = 0
        start, end = int(self._idle_quiet_start_min), int(self._idle_quiet_end_min)
        if start != end:
            if start < end:
                quiet = start <= minute < end
            else:
                quiet = minute >= start or minute < end
            if quiet:
                return False
        if self._idle_count >= self._idle_daily_max:
            return False
        if self._idle_last_at is not None and now - self._idle_last_at < self._idle_min_gap_ms:
            return False
        return True

    def _schedule_followup_locked(
        self,
        now: int,
        turn_gen: int | None,
        conversation_id: int | None = None,
    ) -> None:
        if turn_gen is None or turn_gen != self._turn_gen or self._closed:
            return
        if self.machine.state not in ("active", "connected", "stopped", "cooldown"):
            return
        if not self._followup_allowed_locked():
            return
        session_id = self._session_id_locked() or "no-session"
        if session_id != self._followup_session_id:
            self._followup_session_id = session_id
            self._followup_count = 0
            self._last_followup_at = None
        if self._followup_count >= FOLLOWUP_MAX_PER_SESSION:
            return
        due = now + FOLLOWUP_DELAY_MS
        if self._last_followup_at is not None:
            due = max(due, self._last_followup_at + FOLLOWUP_MIN_GAP_MS)
        self._followup_due_ms = due
        self._followup_gen = turn_gen
        self._followup_conversation_id = int(conversation_id if conversation_id is not None else self._active_conversation_id)

    def _maybe_followup_locked(self, now: int) -> None:
        if self._followup_due_ms is None or now < self._followup_due_ms:
            return
        gen = self._followup_gen
        conv_id = int(self._followup_conversation_id or self._active_conversation_id)
        self._followup_conversation_id = None
        self._followup_due_ms = None
        self._followup_gen = None
        if self._closed or gen != self._turn_gen:
            return
        if self.store.get_conversation(conv_id) is None:
            return
        if self.machine.state not in ("active", "connected", "stopped", "cooldown"):
            return
        session_id = self._session_id_locked() or "no-session"
        if self.machine.state in ("active", "connected") and session_id != self._followup_session_id:
            return
        if not self._followup_allowed_locked():
            return
        if self._followup_count >= FOLLOWUP_MAX_PER_SESSION:
            return
        if self._last_followup_at is not None and now - self._last_followup_at < FOLLOWUP_MIN_GAP_MS:
            return
        self._followup_count += 1
        self._last_followup_at = now
        self._followup_seq += 1
        self._enqueue_turn_locked((f"followup-{self._instance}-{self._followup_seq}", "", "followup", gen, conv_id))

    def _maybe_idle_proactive_locked(self, now: int) -> None:
        if self._idle_due_ms is None or now < self._idle_due_ms:
            return
        gen = self._idle_gen
        conv_id = int(self._idle_conversation_id or self._active_conversation_id)
        self._idle_conversation_id = None
        self._idle_due_ms = None
        self._idle_gen = None
        if self._closed or gen != self._turn_gen:
            return
        if self.store.get_conversation(conv_id) is None:
            return
        if not self._idle_allowed_locked(now):
            return
        # 已经等了一段安静时间，取消还在途的短续句，避免两条主动消息挨着发。
        self._followup_due_ms = None
        self._followup_gen = None
        day, _ = self._beijing_now_parts(now)
        if day != self._idle_day:
            self._idle_day = day
            self._idle_count = 0
        self._idle_count += 1
        self._idle_last_at = now
        self._idle_seq += 1
        self._enqueue_turn_locked((f"idle-{self._instance}-{self._idle_seq}", "", "idle", gen, conv_id))

    def _submit_and_flush(self, event: str, *, ts: int | None = None, data: Any = None) -> None:
        with self.lock:
            self.queue.submit(event, data, ts=ts if ts is not None else self._now())
            self._drain_locked()
            self._flush_locked()

    def _enqueue_turn_locked(self, item: tuple[str, str, str | None, int | None, int | None]) -> bool:
        try:
            self._turn_q.put_nowait(item)
            return True
        except queue.Full:
            return False

    def _drain_locked(self) -> None:
        """处理事件队列；即使状态机/持久化抛错，也必须把已产生的设备效果送出去。"""
        try:
            self.queue.drain()
        finally:
            self._flush_locked()

    # ------------------------------------------------------------------ 客户端接入
    def add_client(self, client: Any) -> None:
        with self.lock:
            with self._clients_lock:
                self.clients.add(client)
            try:
                client.send_json(self._envelope("state.snapshot", self._state_payload_locked()))
                client.send_json(self._envelope("device.state", self.device_state()))
                for msg in self.store.recent_messages(20, int(self._active_conversation_id)):
                    envelope = self._envelope(
                        "message",
                        msg,
                        msg_id=f"hist-{msg['message_id']}"[:64],
                        ts=int(msg["at"]),
                    )
                    client.send_json(envelope)
            except Exception:
                with self._clients_lock:
                    self.clients.discard(client)

    def remove_client(self, client: Any) -> None:
        with self.lock:
            with self._clients_lock:
                self.clients.discard(client)

    def _broadcast(self, msg: dict[str, Any]) -> None:
        with self._clients_lock:
            clients = list(self.clients)
        dead: list[Any] = []
        for client in clients:
            try:
                client.send_json(msg)
            except Exception:
                dead.append(client)
        if dead:
            with self._clients_lock:
                for client in dead:
                    self.clients.discard(client)

    # ------------------------------------------------------------------ 客户端消息
    def handle_envelope(self, envelope: Any, client: Any = None) -> None:
        """处理一条客户端 WebSocket 消息；投递前先按 protocol.schema 的入站规则校验。"""
        if not isinstance(envelope, dict):
            self._send_or_broadcast(
                self._error_envelope("internal_error", "消息必须是 JSON 对象", client),
                client,
            )
            return
        ok, err = protocol.validate_inbound(envelope)
        if not ok:
            self._send_or_broadcast(
                self._error_envelope("internal_error", f"消息格式不合格: {err}", client, reply_to=envelope.get("id")),
                client,
            )
            return
        text = ""
        if envelope["type"] == "chat.send":
            text = str(envelope["payload"].get("text") or "").strip()
        with self.lock:
            if self._closed:
                return
            now = self._now()
            mtype = envelope["type"]
            payload = envelope["payload"]
            if mtype not in ("ping", "stop.request"):
                if not self.store.get_setting("age_confirmed", False):
                    self._send_or_broadcast(
                        self._error_envelope("invalid_state", "请先完成 18+ 年龄确认", client, reply_to=envelope.get("id")),
                        client,
                    )
                    return
            if mtype == "chat.send":
                if self._turn_q.full():
                    self._send_or_broadcast(
                        self._error_envelope(
                            "queue_full",
                            "待回复的消息太多了，请等上一条回复结束后再发",
                            client,
                            reply_to=envelope.get("id"),
                        ),
                        client,
                    )
                    return
                requested_conv = payload.get("conversation_id")
                if requested_conv is not None:
                    if not isinstance(requested_conv, int) or self.store.get_conversation(requested_conv) is None:
                        self._send_or_broadcast(
                            self._error_envelope(
                                "invalid_state",
                                "会话不存在或已被删除，请重新选择会话",
                                client,
                                reply_to=envelope.get("id"),
                            ),
                            client,
                        )
                        return
                    conv_id = int(requested_conv)
                else:
                    conv_id = int(self._active_conversation_id)
                    if self.store.get_conversation(conv_id) is None:
                        conv_id = int(self.store.conversation_id())
                self._active_conversation_id = conv_id
                self.store.set_setting("conversation.active_id", conv_id)
                self._record_user_message(payload["text"], now, conv_id)
                self._turn_gen += 1
                self._followup_due_ms = None
                self._followup_gen = None
                self._idle_due_ms = now + self._idle_delay_ms
                self._idle_gen = self._turn_gen
                self._idle_conversation_id = conv_id
            self.queue.submit("message", envelope, ts=now)
            self._drain_locked()
            if mtype == "manual.command":
                machine = self.machine
                kind = str(payload.get("kind") or "")
                if machine.state == "active" and machine.control_owner == "manual" and kind in machine.device_kinds:
                    level = max(0, min(int(payload.get("level", 0)), int(machine.caps.get("max_level", 20))))
                    recent_events = self.store.device_events(1)
                    last = recent_events[-1] if recent_events else None
                    last_payload = last.get("payload") if isinstance(last, dict) and isinstance(last.get("payload"), dict) else {}
                    repeated = bool(
                        isinstance(last, dict)
                        and last.get("source") == "manual"
                        and last.get("kind") == "manual_command"
                        and str(last_payload.get("kind") or "") == kind
                        and int(last_payload.get("level", -1)) == level
                        and now - int(last.get("at_ms") or 0) < 5000
                    )
                    if not repeated:
                        self.store.add_device_event(
                            now,
                            "manual",
                            "manual_command",
                            {
                                "kind": kind,
                                "level": level,
                                "duration_ms": int(payload.get("duration_ms") or 0),
                            },
                            device_id=machine.device_id or None,
                            device_name=machine.device_name or None,
                        )
            self._flush_locked()
            if mtype == "chat.send":
                self._enqueue_turn_locked((envelope["id"], payload["text"], None, self._turn_gen, conv_id))

    def _send_or_broadcast(self, msg: dict[str, Any], client: Any = None) -> None:
        if client is not None:
            try:
                client.send_json(msg)
            except Exception:
                pass
        else:
            self._broadcast(msg)

    # ------------------------------------------------------------------ 连续通话与硬打断
    def set_call_mode(self, enabled: bool) -> dict[str, Any]:
        with self.lock:
            self._call_mode = bool(enabled)
            return {
                "ok": True,
                "call_mode": self._call_mode,
                "streaming": bool(self._active_stream and self._active_stream.get("active")),
            }

    def interrupt_call_reply(self) -> dict[str, Any]:
        """用户一开口时的唯一打断逻辑：立刻硬停当前流式回复。"""
        with self.lock:
            stream = self._active_stream
            if stream and stream.get("active"):
                return self._end_stream_locked(stream, interrupted=True)
            # 模型还在生成、第一段文字尚未开始流式输出：标记本轮作废，
            # 模型返回后整段丢弃（不执行其中的设备指令），并留给下一轮“被打断”提示。
            generating = self._generating_turn
            if generating:
                self._interrupted_turns.add(int(generating.get("turn_gen") or 0))
                return {"ok": True, "interrupted": True, "stage": "generating"}
            return {"ok": False, "error": "no_active_stream", "message": "当前没有正在输出的回复"}

    def _start_stream_locked(self, msg: dict[str, Any], payload: dict[str, Any], conv_id: int) -> None:
        if self._active_stream and self._active_stream.get("active"):
            self._end_stream_locked(self._active_stream, interrupted=False, remember=False)
        full = str(payload.get("text") or "")
        message_id = str(payload.get("message_id") or f"msg-{self._instance}-{self._service_seq}")
        at = int(payload.get("at", self.machine.now))
        self.store.add_message(message_id, "assistant", full, at, int(conv_id))
        stream: dict[str, Any] = {
            "message_id": message_id,
            "conversation_id": int(conv_id),
            "full": full,
            "shown": "",
            "at": at,
            "payload": dict(payload),
            "active": True,
            "stop": threading.Event(),
        }
        self._active_stream = stream
        thread = threading.Thread(
            target=self._stream_worker,
            args=(stream,),
            name=f"chunfeng-stream-{message_id}",
            daemon=True,
        )
        self._stream_threads = [t for t in self._stream_threads if t.is_alive()]
        self._stream_threads.append(thread)
        thread.start()

    def _stream_worker(self, stream: dict[str, Any]) -> None:
        full = str(stream.get("full") or "")
        shown = ""
        try:
            n = len(full)
            i = 0
            while i < n:
                if not self._is_speech_char(full[i]):
                    # 句首的标点、空白、换行、符号：不等待，立即一起吐出。
                    while i < n and not self._is_speech_char(full[i]):
                        i += 1
                    shown = full[:i]
                    if i >= n:
                        break
                    with self.lock:
                        if self._closed or not stream.get("active"):
                            return
                        stream["shown"] = shown
                        payload = {
                            **stream["payload"],
                            "conversation_id": stream["conversation_id"],
                            "text": shown,
                            "final": False,
                            "streaming": True,
                        }
                        self._broadcast(self._envelope("message", payload))
                    continue

                # 只有真正要念的字/词才等待一个基础节拍。
                delay_ms = self._call_stream_delay_ms(full[i])
                if stream["stop"].wait(max(0.0, delay_ms / 1000.0)):
                    return
                if not stream.get("active"):
                    return
                i += 1
                # 标点、换行、空格、Markdown 符号、表情符号不单独占节拍，
                # 紧跟在刚吐出的有效字符后面一起显示。
                while i < n and not self._is_speech_char(full[i]):
                    i += 1
                shown = full[:i]
                if i >= n:
                    # 最后一个有效字连同尾随符号由下面的 final 帧交付全文。
                    break
                with self.lock:
                    if self._closed or not stream.get("active"):
                        return
                    stream["shown"] = shown
                    payload = {
                        **stream["payload"],
                        "conversation_id": stream["conversation_id"],
                        "text": shown,
                        "final": False,
                        "streaming": True,
                    }
                    self._broadcast(self._envelope("message", payload))
        except Exception:  # noqa: BLE001 - 流式线程异常不能拖垮服务
            return
        with self.lock:
            if self._closed or not stream.get("active"):
                return
            stream["shown"] = full
            stream["active"] = False
            if self._active_stream is stream:
                self._active_stream = None
            payload = {
                **stream["payload"],
                "conversation_id": stream["conversation_id"],
                "text": full,
                "final": True,
                "streaming": True,
            }
            self._broadcast(self._envelope("message", payload))

    @staticmethod
    def _is_speech_char(ch: str) -> bool:
        """只有字母、数字、汉字等有效内容计入说话节奏；标点/空白/符号都不算。"""
        return bool(ch) and ch.isalnum()

    def _call_stream_delay_ms(self, next_char: str) -> int:
        """下一个有效字符按基础逐字间隔等待；标点、换行、符号等 0ms 立即带出。"""
        if not self._is_speech_char(next_char):
            return 0
        return max(0, int(self.call_stream_base_ms))

    def _end_stream_locked(
        self,
        stream: dict[str, Any],
        *,
        interrupted: bool = False,
        remember: bool = True,
        broadcast: bool = True,
    ) -> dict[str, Any]:
        was_active = bool(stream.get("active"))
        stream["active"] = False
        stream["stop"].set()
        if self._active_stream is stream:
            self._active_stream = None
        full = str(stream.get("full") or "")
        shown = str(stream.get("shown") or "")
        final_text = full
        if interrupted or (was_active and shown != full):
            final_text = shown
            self.store.update_message_text(str(stream.get("message_id") or ""), shown)
        if interrupted and remember:
            self._pending_interrupts[int(stream["conversation_id"])] = {
                "message_id": stream.get("message_id"),
                "text": shown,
                "full_text": full,
                "at": self.machine.now,
                "reason": "user_speech",
            }
        payload = {
            **stream["payload"],
            "conversation_id": stream["conversation_id"],
            "text": final_text,
            "final": True,
            "streaming": True,
        }
        if interrupted:
            payload["interrupted"] = True
        if broadcast:
            self._broadcast(self._envelope("message", payload))
        return {
            "ok": True,
            "interrupted": bool(interrupted),
            "message_id": stream.get("message_id"),
            "text": final_text,
        }

    # ------------------------------------------------------------------ 出站刷新
    def _flush_locked(self) -> None:
        # 先把设备效果（尤其是停止归零）转发给设备进程，再处理消息持久化/广播；
        # 这样即使后续 SQLite 写失败，也不会让已决定的停止命令滞留在内存里。
        effects = list(self.machine.effects)
        self.machine.effects.clear()
        self._forward_effects_locked(effects)

        outbox = list(self.machine.outbox)
        self.machine.outbox.clear()
        for msg in outbox:
            if msg.get("type") == "state.snapshot":
                msg = {**msg, "payload": self._state_payload_locked()}
            if msg.get("type") == "message":
                payload = msg.get("payload") or {}
                if payload.get("role") in ("assistant", "system"):
                    conv_id = self._pending_reply_conversation_id or self._active_conversation_id
                    if self.store.get_conversation(conv_id) is None:
                        conv_id = int(self.store.conversation_id())
                    payload = {**payload, "conversation_id": int(conv_id)}
                    msg = {**msg, "payload": payload}
                    if (
                        payload.get("role") == "assistant"
                        and self._call_mode
                        and str(payload.get("text") or "").strip()
                    ):
                        self._start_stream_locked(msg, payload, int(conv_id))
                        continue
                    self.store.add_message(
                        str(payload.get("message_id") or f"msg-{self._instance}-{self._service_seq}"),
                        str(payload["role"]),
                        str(payload.get("text") or ""),
                        int(payload.get("at", self.machine.now)),
                        int(conv_id),
                    )
            self._broadcast(msg)
        device = self.device_state()
        sig = json.dumps(device, ensure_ascii=False, sort_keys=True)
        if sig != self._device_sig:
            self._device_sig = sig
            self._broadcast(self._envelope("device.state", device))
        self._sync_device_event_log_locked()
        self._persist_runtime_locked()

    def _sync_device_event_log_locked(self) -> None:
        """把连接/断开、开始/停止的机器状态变化落成可回看的设备事件。"""
        machine = self.machine
        connected = bool(machine.device_connected)
        if (
            self._last_device_connected is not None
            and connected != self._last_device_connected
        ):
            self.store.add_device_event(
                self._now(),
                "mock" if self.mock else self.device_backend,
                "connected" if connected else "disconnected",
                {},
                device_id=machine.device_id or None,
                device_name=machine.device_name or None,
            )
        self._last_device_connected = connected
        state = machine.state
        previous = self._last_machine_state
        if previous is not None and state != previous:
            source = "mock" if self.mock else self.device_backend
            if state == "active" and previous != "active":
                self.store.add_device_event(
                    self._now(),
                    source,
                    "started",
                    {"owner": machine.control_owner},
                    device_id=machine.device_id or None,
                    device_name=machine.device_name or None,
                )
            elif previous == "active" and state in ("stopped", "cooldown"):
                snapshot = machine.snapshot()
                stop = snapshot.get("stop")
                reason = stop.get("reason") if isinstance(stop, dict) else stop
                self.store.add_device_event(
                    self._now(),
                    source,
                    "stopped",
                    {"reason": reason},
                    device_id=machine.device_id or None,
                    device_name=machine.device_name or None,
                )
        self._last_machine_state = state

    def _forward_effects_locked(self, effects: list[dict[str, Any]]) -> None:
        client = self.device_client
        if client is None or self.device_backend == "mock":
            return
        session = self.machine.session if self.machine.state == "active" else None
        sid = str(session.get("id")) if isinstance(session, dict) and session.get("id") else None
        if sid is not None and sid != self._armed_session:
            try:
                client.arm()
                self._armed_session = sid
            except Exception as exc:  # noqa: BLE001 - 设备后台故障不能拖垮核心
                self.machine.last_error = f"设备后台: {exc}"[:500]
        elif sid is None:
            self._armed_session = None
        for effect in effects:
            try:
                if effect.get("type") == "set" and sid is not None:
                    client.set_command(
                        str(effect["kind"]),
                        int(effect["level"]),
                        int(effect["duration_ms"]),
                    )
                elif effect.get("type") == "stop_all":
                    client.stop_all(str(effect.get("reason") or "system"))
                    self._armed_session = None
            except Exception as exc:  # noqa: BLE001
                self.machine.last_error = f"设备后台: {exc}"[:500]

    def _envelope(self, mtype: str, payload: dict[str, Any], *, msg_id: str | None = None, ts: int | None = None, reply_to: str | None = None) -> dict[str, Any]:
        if msg_id is None:
            self._service_seq += 1
            msg_id = f"srv-{self._instance}-{self._service_seq}"
        env: dict[str, Any] = {
            "v": 1,
            "type": mtype,
            "id": msg_id[:64],
            "ts": int(self.machine.now if ts is None else ts),
            "payload": payload,
        }
        if reply_to is not None:
            env["reply_to"] = reply_to
        return env

    def _error_envelope(self, code: str, message: str, client: Any = None, *, reply_to: Any = None) -> dict[str, Any]:
        env = self._envelope("error", {"code": code, "message": message[:500]})
        if isinstance(reply_to, str) and 1 <= len(reply_to) <= 64:
            env["reply_to"] = reply_to
        return env

    def _record_user_message(self, text: str, now: int, conversation_id: int | None = None) -> None:
        self._user_seq += 1
        message_id = f"u-{self._instance}-{self._user_seq}"
        conv_id = int(conversation_id if conversation_id is not None else self._active_conversation_id)
        payload = {
            "message_id": message_id,
            "conversation_id": conv_id,
            "role": "user",
            "text": text,
            "final": True,
            "at": now,
        }
        self.store.add_message(message_id, "user", text, now, conv_id)
        self._broadcast(self._envelope("message", payload, msg_id=f"u-env-{self._instance}-{self._user_seq}", ts=now))

    def _record_system_message(self, text: str, now: int, conversation_id: int | None = None) -> None:
        self._system_seq += 1
        message_id = f"s-{self._instance}-{self._system_seq}"
        conv_id = int(conversation_id if conversation_id is not None else self._active_conversation_id)
        payload = {
            "message_id": message_id,
            "conversation_id": conv_id,
            "role": "system",
            "text": text,
            "final": True,
            "at": now,
        }
        self.store.add_message(message_id, "system", text, now, conv_id)
        self._broadcast(self._envelope("message", payload, msg_id=f"s-env-{self._instance}-{self._system_seq}", ts=now))

    # ------------------------------------------------------------------ Brain 工作线程
    def _brain_turn_with_retry(self, request: dict[str, Any]) -> dict[str, Any]:
        """模型偶发超时/输出不合格时重试一次；仍失败则把原因交回主循环。"""
        last: Exception | None = None
        for _ in range(2):
            self._retry_surfcore_no_memory_if_pending()
            try:
                return self.brain.turn(request)
            except Exception as exc:  # noqa: BLE001 - 单次失败留给上层记录与重试
                last = exc
        assert last is not None
        raise last

    def _brain_loop(self) -> None:
        while True:
            item = self._turn_q.get()
            if item is None:
                return
            reply_to, text, event_kind, turn_gen, requested_conv = item
            conv_id = int(requested_conv if requested_conv is not None else self._active_conversation_id)
            request: dict[str, Any] | None = None
            try:
                with self.lock:
                    if self.store.get_conversation(conv_id) is None:
                        continue
                guard_blocked = False
                auto_kind = event_kind in ("followup", "idle")
                if auto_kind:
                    with self._model_lock:
                        # 拿到模型通道后再拍设备/对话快照，避免等锁期间状态变了却让模型看旧场景。
                        request = self._build_turn_request("", turn_kind=event_kind, conversation_id=conv_id)
                        with self.lock:
                            self._generating_turn = {
                                "turn_gen": turn_gen,
                                "conversation_id": conv_id,
                                "turn_kind": event_kind,
                            }
                        output = self._brain_turn_with_retry(request)
                    output = {**output, "device_intents": []}
                    reply = str(output.get("reply") or "").strip()
                    if not reply:
                        with self.lock:
                            if self._generating_turn and self._generating_turn.get("turn_gen") == turn_gen:
                                self._generating_turn = None
                            self._interrupted_turns.discard(turn_gen)
                        continue
                    output = {**output, "reply": reply}
                else:
                    blocked = guard_user_text(text)
                    if blocked is not None:
                        guard_blocked = True
                        output = {"reply": blocked, "device_intents": []}
                    else:
                        with self._model_lock:
                            request = self._build_turn_request(text, conversation_id=conv_id)
                            if event_kind in ("connect", "stop"):
                                request = self._simulated_event_request(request, event_kind)
                            with self.lock:
                                self._generating_turn = {
                                    "turn_gen": turn_gen,
                                    "conversation_id": conv_id,
                                    "turn_kind": event_kind or "normal",
                                }
                            output = self._brain_turn_with_retry(request)
                        if event_kind is not None:
                            output = {**output, "device_intents": []}
                with self.lock:
                    if self._closed:
                        return
                    if self._generating_turn and self._generating_turn.get("turn_gen") == turn_gen:
                        self._generating_turn = None
                    if turn_gen in self._interrupted_turns:
                        self._interrupted_turns.discard(turn_gen)
                        if event_kind is None:
                            # 用户开口时模型还在思考、尚未输出可见文字：整段回复作废，
                            # 但要留下“上一条被强行打断”的事实给下一轮。
                            self._pending_interrupts[int(conv_id)] = {
                                "message_id": None,
                                "text": "",
                                "full_text": "",
                                "at": self.machine.now,
                                "reason": "user_speech",
                            }
                        continue
                    if self.store.get_conversation(conv_id) is None:
                        continue
                    machine = self.machine
                    before = {
                        "device_connected": bool(machine.device_connected),
                        "state": machine.state,
                        "control_owner": machine.control_owner,
                        "stage": self.stage,
                        "outputs": {k: int(v) for k, v in machine.outputs.items()},
                    }
                    raw_intents = output.get("device_intents")
                    raw_intents = [dict(x) for x in raw_intents if isinstance(x, dict)] if isinstance(raw_intents, list) else []
                    if self.machine.last_error and self.machine.last_error.startswith("模型回合失败:"):
                        self.machine.last_error = None
                    stage_changed = False
                    new_stage = output.get("stage")
                    if isinstance(new_stage, str) and new_stage in MODEL_STAGES and new_stage != self.stage:
                        self.stage = new_stage
                        self.store.set_setting("app.stage", new_stage)
                        stage_changed = True
                    ai_sensitivity = self._ai_sensitivity_percent()
                    payload = {k: v for k, v in output.items() if k != "stage"}
                    if event_kind is None and not guard_blocked:
                        payload["device_intents"] = self._scale_ai_intents(
                            payload.get("device_intents"), ai_sensitivity
                        )
                    self._pending_reply_conversation_id = conv_id
                    try:
                        self.queue.submit("turn.reply", payload, ts=self._now())
                        self._drain_locked()
                        self._flush_locked()
                    finally:
                        self._pending_reply_conversation_id = None
                    if stage_changed:
                        self._broadcast(self._envelope("state.snapshot", self._state_payload_locked()))
                    if event_kind is None and not guard_blocked and str(output.get("reply") or "").strip():
                        self._schedule_followup_locked(self._now(), turn_gen, conv_id)
                    if not auto_kind:
                        after = {
                            "device_connected": bool(machine.device_connected),
                            "state": machine.state,
                            "control_owner": machine.control_owner,
                            "stage": self.stage,
                            "outputs": {k: int(v) for k, v in machine.outputs.items()},
                        }
                        ignored_reason = ""
                        if raw_intents:
                            if not before["device_connected"]:
                                ignored_reason = "device_not_connected"
                            elif before["state"] != "active":
                                ignored_reason = f"state:{before['state']}"
                            elif before["control_owner"] != "ai":
                                ignored_reason = f"control_owner:{before['control_owner'] or 'none'}"
                        self.store.add_turn_decision(
                            self._now(),
                            {
                                "turn_id": (request or {}).get("turn_id"),
                                "turn_kind": (request or {}).get("turn_kind"),
                                "conversation_id": conv_id,
                                "user_text": str(text or "")[:300],
                                "reply_text": str(output.get("reply") or "")[:500],
                                "raw_intents": raw_intents,
                                "ai_sensitivity": ai_sensitivity,
                                "ignored_reason": ignored_reason,
                                "before": before,
                                "after": after,
                                "event_kind": event_kind,
                            },
                        )
            except Exception as exc:  # noqa: BLE001 - 单轮模型失败不能拖垮服务
                with self.lock:
                    if self._generating_turn and self._generating_turn.get("turn_gen") == turn_gen:
                        self._generating_turn = None
                    self._interrupted_turns.discard(turn_gen)
                    if not self._closed:
                        reason = str(exc)[:300]
                        self.machine.last_error = f"模型回合失败: {reason}"[:500]
                        if event_kind in ("followup", "idle"):
                            # 可选续句失败不往聊天里刷错误，不打扰正在进行的对话。
                            continue
                        try:
                            # 失败也要在对话里留下可见记录，避免用户以为消息被晾着。
                            self._record_system_message(
                                f"（模型这次没有回上来：{reason}。你的消息已保留，可以再发一次。）",
                                self._now(),
                                conv_id,
                            )
                        except Exception:  # noqa: BLE001 - 记录失败不能杀死工作线程
                            pass
                        self._broadcast(
                            self._envelope(
                                "error",
                                {"code": "internal_error", "message": f"模型回合失败: {reason}"[:500]},
                            )
                        )

    def _build_turn_request(
        self,
        text: str,
        *,
        turn_kind: str = "normal",
        conversation_id: int | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            self._turn_seq += 1
            conv_id = int(conversation_id if conversation_id is not None else self._active_conversation_id)
            if self.store.get_conversation(conv_id) is None:
                conv_id = int(self.store.conversation_id())
            session_key = self.store.session_key_for(conv_id)
            interrupted_reply = None
            if turn_kind == "normal":
                interrupted_reply = self._pending_interrupts.pop(conv_id, None)
            machine = self.machine
            session = machine.snapshot().get("session")
            device = None
            if machine.device_connected:
                device = {
                    "connected": True,
                    "kinds": list(machine.device_kinds),
                    "outputs": {k: int(machine.outputs.get(k, 0)) for k in machine.device_kinds},
                    "held_intents": {
                        str(k): int(v.get("level", 0))
                        for k, v in machine.held_intents.items()
                        if isinstance(v, dict)
                    },
                    "battery": self.battery,
                    "caps": {
                        "max_level": int(machine.caps.get("max_level", 20)),
                        "max_command_ms": int(machine.caps.get("max_command_ms", 3000)),
                        "min_interval_ms": int(machine.caps.get("min_interval_ms", 700)),
                        "ai_sensitivity": self._ai_sensitivity_percent(),
                    },
                }
            elapsed = machine.elapsed_ms if session else 0
            ctx = self.context.resolve(use_cache_only=True)
            recent = self.store.recent_messages(60, conv_id)
            history = recent[-20:]
            older = recent[:-20][-20:]
            digest_lines: list[str] = []
            for item in older:
                role = str(item.get("role") or "")
                label = "他" if role == "user" else ("你" if role == "assistant" else "系统")
                text_part = str(item.get("text") or "").replace("\n", " ").strip()
                if text_part:
                    stamp = beijing_time_text(item.get("at"))
                    digest_lines.append(f"[{stamp} 北京时间] {label}: {text_part[:120]}" if stamp else f"{label}: {text_part[:120]}")
            history_digest = "\n".join(digest_lines)
            result = {
                "turn_id": f"turn-{self._instance}-{self._turn_seq}",
                "turn_kind": turn_kind,
                "conversation_id": conv_id,
                "session_key": session_key,
                "user_text": text,
                "interrupted_reply": interrupted_reply,
                "now_ms": machine.now,
                "device": device,
                "state": machine.state,
                "control_owner": machine.control_owner,
                "current_stage": self.stage,
                "session": {"elapsed_ms": max(0, elapsed), "cap_ms": session["cap_ms"]} if session else None,
                "fixed_rules": list(FIXED_RULES),
                "history": history,
                "history_digest": history_digest,
                "persona": ctx["persona"],
                "memory": ctx["memory"],
                "surfcore": ctx["surfcore"],
                "device_events": self.store.device_events(12),
                "no_memory": bool(self.store.get_setting("dev_mode", False)),
            }
            if (
                turn_kind == "normal"
                and self._screen.get("status") == "watching"
                and self._screen_frame
                and self._now() - self._screen_frame_at <= 10_000
            ):
                cfg = self._screen_config()
                allowed, why, _ = self._screen_send_allowed_locked(cfg)
                if allowed:
                    result["screen"] = {"image": self._screen_frame, "mime": self._screen_frame_mime}
                    result["screen_mode"] = "reply"
                    result["vision"] = {
                        "mode": "dsh" if cfg["vision_provider"] == "dsh" else "openai",
                        "base_url": cfg["vision_url"],
                        "model": cfg["vision_model"],
                        "api_key": cfg["vision_api_key"],
                    }
                    result["cloud_consent"] = cfg["cloud_consent"]
                else:
                    # 同意撤回/视觉目标变更时，不让旧画面拖垮整条文字聊天。
                    self._pause_screen_locked(why)
            return result

    def _simulated_event_request(self, request: dict[str, Any], event_kind: str) -> dict[str, Any]:
        """给测试事件构造一个方向性状态视角，只用于模型措辞，不写回真实状态。"""
        with self.lock:
            kinds = list(self.machine.device_kinds) or ["vibration", "suction"]
            battery = self.battery
        result = dict(request)
        result["state"] = "connected" if event_kind == "connect" else "stopped"
        result["control_owner"] = None
        result["session"] = None
        result["simulation_kind"] = event_kind
        result["device"] = {
            "connected": True,
            "kinds": kinds,
            "outputs": {k: 0 for k in kinds},
            "battery": battery,
            "caps": {
                "max_level": int(self.machine.caps.get("max_level", 20)),
                "max_command_ms": int(self.machine.caps.get("max_command_ms", 3000)),
                "min_interval_ms": int(self.machine.caps.get("min_interval_ms", 700)),
                "ai_sensitivity": self._ai_sensitivity_percent(),
            },
        }
        return result

    def _model_config(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.store.get_setting("model.enabled", False)),
            "base_url": str(self.store.get_setting("model.base_url", "") or ""),
            "name": str(self.store.get_setting("model.name", "") or ""),
            "api_key": self._read_model_api_key(),
        }

    def _ai_sensitivity_percent(self) -> int:
        value = self.store.get_setting("ai.sensitivity", AI_SENSITIVITY_DEFAULT)
        if type(value) is not int or not (AI_SENSITIVITY_MIN <= value <= AI_SENSITIVITY_MAX):
            return AI_SENSITIVITY_DEFAULT
        return value

    def _scale_ai_intents(self, intents: Any, percent: int | None = None) -> Any:
        """按 AI 控制灵敏度换算对话意图档位；不合法条目原样保留交给协议校验。"""
        if not isinstance(intents, list):
            return intents
        pct = self._ai_sensitivity_percent() if percent is None else int(percent)
        pct = max(AI_SENSITIVITY_MIN, min(AI_SENSITIVITY_MAX, pct))
        max_level = int(self.machine.caps.get("max_level", 20))
        scaled_intents: list[Any] = []
        for item in intents:
            if not isinstance(item, dict):
                scaled_intents.append(item)
                continue
            level = item.get("level")
            if type(level) is int and 0 <= level <= 100:
                scaled_level = 0 if level == 0 else min(100, max_level, (level * pct + 50) // 100)
                scaled_intents.append({**item, "level": scaled_level})
            else:
                scaled_intents.append(item)
        return scaled_intents

    def _migrate_model_secret(self) -> None:
        """把旧版本遗留的明文 model.api_key 迁移成 DPAPI 密文。"""
        legacy = self.store.get_setting("model.api_key", "")
        if not isinstance(legacy, str):
            legacy = ""
        if not legacy:
            if self.store.all_settings().get("model.api_key") is not None:
                self.store.delete_setting("model.api_key")
            return
        try:
            protected = protect_secret(legacy)
        except SecretStoreError:
            return
        self.store.set_setting("model.api_key_enc", protected)
        self.store.delete_setting("model.api_key")

    def _read_model_api_key(self) -> str:
        token = str(self.store.get_setting("model.api_key_enc", "") or "")
        if not token:
            return ""
        try:
            return unprotect_secret(token)
        except SecretStoreError:
            return ""

    # ------------------------------------------------------------------ 设备与调试动作
    def _state_payload_locked(self) -> dict[str, Any]:
        return {**self.machine.snapshot(), "stage": self.stage, "screen": self._screen_status_locked()}

    def device_state(self) -> dict[str, Any]:
        machine = self.machine
        connected = bool(machine.device_connected)
        return {
            "connected": connected,
            "id": machine.device_id if connected else None,
            "name": machine.device_name if connected else None,
            "kinds": list(machine.device_kinds) if connected else [],
            "battery": self.battery if connected else None,
            "outputs": {k: int(machine.outputs.get(k, 0)) for k in machine.device_kinds},
            "armed": bool(connected and machine.state == "active"),
            "last_error": machine.last_error,
        }

    def post_mock(self, action: str) -> bool:
        events = {
            "connect": "device.connected",
            "disconnect": "device.disconnected",
            "watchdog": "watchdog.timeout",
        }
        event = events.get(action)
        if event is None:
            return False
        if not self.mock:
            return False
        with self.lock:
            if self._closed:
                return False
            self.queue.submit(event, ts=self._now())
            self._drain_locked()
            self._flush_locked()
            return True

    def simulate_event(self, kind: str) -> tuple[bool, str]:
        """临时测试入口：只生成一段 AI 回复，不改变设备/会话状态，也不执行设备意图。"""
        if kind not in ("connect", "stop"):
            return False, "未知测试事件"
        with self.lock:
            if self._closed:
                return False, "服务已关闭"
            if not self.store.get_setting("age_confirmed", False):
                return False, "请先完成 18+ 年龄确认"
            if kind == "connect":
                self._sim_connect_count += 1
                count = self._sim_connect_count
                anchor = self._continuity_anchor_locked()
                prompt = (
                    "（他刚把设备准备好，往你身边靠过来。"
                    f"{anchor}"
                    f"这是他连着第 {count} 次这样凑近，你心里有数，不必刻意报数。"
                    "顺着此刻接着往下说，像同一段相处里的邀请、打趣或关心；"
                    "别重新开场，别重复上一句，也别说成任务开始或报设备参数。）"
                )
                label = "模拟连接设备"
                note = f"【测试】{label}（连续第 {count} 次；只测 AI 回应，不改变设备状态）"
            else:
                prior = self._sim_connect_count
                self._sim_connect_count = 0
                anchor = self._continuity_anchor_locked()
                stop_lead = (
                    f"他刚按了停止，想先缓一缓；刚才他连着凑近过 {prior} 次。"
                    if prior
                    else "他刚按了停止，想先缓一缓。"
                )
                prompt = (
                    f"（{stop_lead}{anchor}"
                    "顺着刚才的气氛自然收回来，关心他歇口气，像同一个人接着同一段话；"
                    "别突然换话题，别重新开场，也别说成任务结束或冷冰冰地切走。）"
                )
                label = "模拟停止"
                note = f"【测试】{label}（只测 AI 回应，不改变设备状态）"
            self._sim_seq += 1
            self.store.add_device_event(
                self._now(),
                "simulated",
                "connected" if kind == "connect" else "stopped",
                {"count": count} if kind == "connect" else {"prior_connect_count": prior},
                device_id=self.machine.device_id or "mock",
                device_name=self.machine.device_name or "Mock 按摩器",
            )
            self._record_system_message(note, self._now())
            self._enqueue_turn_locked((f"sim-{self._instance}-{self._sim_seq}", prompt, kind, None, int(self._active_conversation_id)))
        return True, f"已发送测试事件：{label}"

    def _queue_real_device_connect_awareness_locked(self) -> None:
        """真实设备连上后让模型主动感知一次；只回应，不自动开始设备输出。"""
        if self._closed or self.device_backend == "mock" or not self.machine.device_connected:
            return
        if not self.store.get_setting("age_confirmed", False):
            return
        if not self._followup_allowed_locked():
            return
        self._real_connect_seq += 1
        name = str(self.machine.device_name or "设备")
        labels = {"vibration": "震动", "suction": "吮吸", "rotation": "旋转", "linear": "伸缩"}
        kinds = [
            labels.get(str(kind), str(kind))
            for kind in (self.machine.device_kinds or self.kinds or ())
        ]
        kind_text = "、".join(kinds) if kinds else "已连接"
        anchor = self._continuity_anchor_locked()
        prompt = (
            f"（他刚把真实的「{name}」连上了，设备已经可用（{kind_text}），这次不是测试，也不是模拟事件。"
            f"{anchor}"
            "他刚把设备准备好，意思很明白：准备和你开始这一场亲密互动了（做爱）。"
            "你知道这件事，顺着刚才的气氛自然回应他——可以确认、邀请、打趣或关心；"
            "别报设备参数，别重新开场，也别说成系统通知、任务开始或测试结果。"
            "现在只是设备连上了、还没开始输出，别假装已经在驱动；等他开口或点开始。）"
        )
        self._enqueue_turn_locked((
            f"real-connect-{self._instance}-{self._real_connect_seq}",
            prompt,
            "device_connect",
            None,
            int(self._active_conversation_id),
        ))

    def _continuity_anchor_locked(self) -> str:
        """把上一句 AI 回复带给模型，保证测试事件像同一段对话的下一拍。"""
        try:
            recent = self.store.recent_messages(30, int(self._active_conversation_id))
        except Exception:  # noqa: BLE001 - 读历史失败不阻止测试事件
            return ""
        for item in reversed(recent):
            if item.get("role") != "assistant":
                continue
            text = " ".join(str(item.get("text") or "").split())
            if text:
                return f"你上一句刚说的是：「{text[:120]}」。"
        return ""

    # ------------------------------------------------------------------ 设备后台（M4）
    def _device_error_payload(self, exc: Exception) -> tuple[str, str]:
        code = str(getattr(exc, "code", "internal_error"))
        if code not in (
            "device_not_connected",
            "not_armed",
            "lease_expired",
            "unsupported_capability",
            "invalid_command",
            "internal_error",
        ):
            code = "internal_error"
        message = str(getattr(exc, "message", str(exc)) or "设备后台错误")[:500]
        return code, message

    def _on_device_event(self, msg: Any) -> None:
        """设备守护线程回调：把真实设备状态汇入核心状态机。"""
        if not isinstance(msg, dict):
            return
        mtype = msg.get("type")
        payload = msg.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        with self.lock:
            if self._closed or self.device_backend == "mock":
                return
            if mtype == "device.state":
                self._apply_device_state_locked(payload)
                return
            if mtype == "stopped":
                if payload.get("reason") == "watchdog" and self.machine.state == "active":
                    now = self._now()
                    self.queue.submit("watchdog.timeout", ts=now)
                    self._drain_locked()
                    self._flush_locked()
                return
            if mtype == "error":
                code, message = self._device_error_payload(
                    type("_E", (), {"code": payload.get("code"), "message": payload.get("message")})()
                )
                self.machine.last_error = message
                if code in ("device_not_connected", "internal_error") and self.machine.state in (
                    "active",
                    "cooldown",
                ):
                    # 防御性兜底：即使守护的 error 先于失联状态到达，也不能让核心继续
                    # 以为设备可用并保持 active；按 device_lost 停机，等下一次 state 校正在线标志。
                    now = self._now()
                    self.queue.submit("device.disconnected", ts=now)
                    self._drain_locked()
                    self._flush_locked()
                self._broadcast(self._envelope("error", {"code": code, "message": message}))
                return

    def _apply_device_state_locked(self, payload: dict[str, Any]) -> None:
        now = self._now()
        machine = self.machine
        was_connected = bool(machine.device_connected)
        connected = bool(payload.get("connected"))
        if connected:
            kinds_raw = payload.get("kinds") if isinstance(payload.get("kinds"), list) else []
            clean = tuple(
                k for k in kinds_raw if k in ("vibration", "suction", "rotation", "linear")
            )
            machine.device_id = str(payload.get("id") or "device")
            machine.device_name = str(payload.get("name") or "设备")
            machine.device_kinds = clean
            self.kinds = clean
            battery = payload.get("battery")
            self.battery = (
                int(battery)
                if isinstance(battery, int) and not isinstance(battery, bool) and 0 <= battery <= 100
                else None
            )
            err = payload.get("last_error")
            machine.last_error = err if isinstance(err, str) else None
            outputs = payload.get("outputs") if isinstance(payload.get("outputs"), dict) else {}
            # 契约：只有 active 才允许有非零输出；其它状态即使守护送来旧值也按 0 显示，
            # 避免停机/冷却/未启动时界面出现“已经停了但输出还是 10”的假象。
            active = machine.state == "active"
            for kind in clean:
                try:
                    machine.outputs[kind] = (
                        max(0, min(100, int(outputs.get(kind, 0)))) if active else 0
                    )
                except Exception:
                    machine.outputs[kind] = 0
            if not machine.device_connected:
                self.queue.submit("device.connected", ts=now)
                self._drain_locked()
            self._flush_locked()
            if (
                not was_connected
                and machine.device_connected
                and self.device_backend != "mock"
                and not self._suppress_connect_awareness
            ):
                self._queue_real_device_connect_awareness_locked()
            return

        err = payload.get("last_error")
        machine.last_error = err if isinstance(err, str) else None
        if machine.device_connected:
            self.queue.submit("device.disconnected", ts=now)
            self._drain_locked()
        self._flush_locked()

    def device_scan(self) -> tuple[bool, Any]:
        with self.lock:
            # 手动扫描代表用户主动寻找设备：解除上一次手动“断开连接”的自动连接暂停。
            self._auto_connect_paused = False
            # 手动扫描进行中时，后台自动连接不要再排队发起第二次 BLE 扫描。
            self._manual_scan_active = True
        if self.device_backend == "mock":
            with self.lock:
                try:
                    device = {
                        "id": self.machine.device_id,
                        "name": self.machine.device_name,
                        "backend": "mock",
                        "kinds": list(self.machine.device_kinds),
                        "battery": self.battery,
                    }
                    return True, [device]
                finally:
                    self._manual_scan_active = False
        try:
            client = self.device_client
            if client is None:
                return False, self.device_start_error or "设备后台未启动"
            try:
                devices = client.scan()
            except Exception as exc:  # noqa: BLE001
                _, message = self._device_error_payload(exc)
                with self.lock:
                    self.machine.last_error = message
                    self._flush_locked()
                return False, message
            with self.lock:
                self.device_devices = list(devices)
            return True, self.device_devices
        finally:
            with self.lock:
                self._manual_scan_active = False

    _AUTO_CONNECT_BACKOFF_S = (4.0, 8.0, 16.0, 30.0, 60.0)

    def _auto_connect_delay(self, misses: int) -> float:
        """连续扫描不到设备时逐步退避，最长 60 秒一次，避免持续占用蓝牙。"""
        if misses <= 0:
            return 4.0
        return self._AUTO_CONNECT_BACKOFF_S[
            min(misses - 1, len(self._AUTO_CONNECT_BACKOFF_S) - 1)
        ]

    def _auto_connect_loop(self) -> None:
        """后台轮询：设备开机/重新进入广播窗口后，无需手动选择即可连接。"""
        misses = 0
        while not self._stop_event.wait(1.0):
            try:
                changed = self._auto_connect_once()
            except Exception:
                changed = False
            with self.lock:
                idle_skip = (
                    self._closed
                    or self._auto_connect_paused
                    or self._manual_scan_active
                    or self.device_backend in ("mock", "none")
                    or self.machine.device_connected
                )
            if changed or idle_skip:
                misses = 0
                delay = 1.0 if changed else 4.0
            else:
                misses += 1
                delay = self._auto_connect_delay(misses)
            self._stop_event.wait(delay)

    def _auto_connect_once(self) -> bool:
        with self.lock:
            if (
                self._closed
                or self._auto_connect_paused
                or self._manual_scan_active
                or self.device_backend in ("mock", "none")
                or self.machine.device_connected
            ):
                return False
            client = self.device_client
            if client is None:
                return False
            if hasattr(client, "ready") and not getattr(client, "ready", False):
                return False
        try:
            devices = client.scan()
        except Exception:
            return False
        with self.lock:
            if (
                self._closed
                or self._auto_connect_paused
                or self._manual_scan_active
                or self.device_backend in ("mock", "none")
                or self.device_client is not client
                or self.machine.device_connected
            ):
                return False
            self.device_devices = list(devices)
        target = next(
            (
                item
                for item in self.device_devices
                if isinstance(item, dict) and str(item.get("id") or "").strip()
            ),
            None,
        )
        if target is None:
            return False
        ok, _ = self.device_connect(str(target["id"]), auto=True)
        return bool(ok)

    def device_connect(self, device_id: Any, *, auto: bool = False) -> tuple[bool, Any]:
        if not isinstance(device_id, str) or not device_id.strip():
            return False, "device_id 不能为空"
        if self.device_backend == "mock":
            ok = self.post_mock("connect")
            with self.lock:
                return (True, self.device_state()) if ok else (False, "Mock 设备不可用")
        client = self.device_client
        if client is None:
            return False, self.device_start_error or "设备后台未启动"
        try:
            state = client.connect(device_id)
        except Exception as exc:  # noqa: BLE001
            _, message = self._device_error_payload(exc)
            with self.lock:
                self.machine.last_error = message
                self._flush_locked()
            return False, message
        with self.lock:
            self._auto_connect_paused = False
            previous_suppress = self._suppress_connect_awareness
            self._suppress_connect_awareness = bool(auto)
            try:
                self._apply_device_state_locked(state)
            finally:
                self._suppress_connect_awareness = previous_suppress
            if state.get("connected"):
                self._remember_device_locked(state)
            return True, self.device_state()

    def _resolve_known_devices_path(self) -> Path | None:
        """连接过的设备缓存目录；空库（测试/内存库）不写入磁盘。"""
        if self.store.path == ":memory:":
            return None
        data_dir = Path(self.store.path).expanduser().resolve().parent
        return data_dir / "connected-devices" / "devices.json"

    @staticmethod
    def _clean_known_device(item: Any) -> dict[str, Any] | None:
        if not isinstance(item, dict):
            return None
        device_id = str(item.get("id") or "").strip()[:200]
        if not device_id:
            return None
        backend = str(item.get("backend") or "").strip().lower()
        if backend not in ("dk-ptpro", "intiface", "mock"):
            backend = "dk-ptpro"
        kinds = [str(kind) for kind in (item.get("kinds") or []) if str(kind) in ("vibration", "suction")]
        if not kinds:
            kinds = ["vibration", "suction"]
        name = str(item.get("name") or "").strip()[:120] or device_id
        try:
            last = int(item.get("last_connected_at") or 0)
        except (TypeError, ValueError):
            last = 0
        try:
            count = max(1, int(item.get("connect_count") or 1))
        except (TypeError, ValueError):
            count = 1
        return {
            "id": device_id,
            "name": name,
            "backend": backend,
            "kinds": kinds,
            "last_connected_at": max(0, last),
            "connect_count": count,
        }

    def _load_known_devices(self) -> None:
        path = self._known_devices_path
        if path is None or not path.is_file():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        items = raw.get("devices") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return
        cleaned = [self._clean_known_device(item) for item in items]
        self.known_devices = sorted(
            [item for item in cleaned if item is not None],
            key=lambda item: int(item["last_connected_at"]),
            reverse=True,
        )[:20]

    def _save_known_devices_locked(self) -> None:
        path = self._known_devices_path
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_name(path.name + ".tmp")
            temp.write_text(
                json.dumps({"version": 1, "devices": self.known_devices}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temp.replace(path)
        except OSError:
            # 设备已连接成功，缓存写入失败不能影响连接结果。
            pass

    def _remember_device_locked(self, state: dict[str, Any]) -> None:
        if self.mock:
            return
        device_id = str(state.get("id") or "").strip()
        if not device_id:
            return
        now = int(self._clock())
        existing = next((item for item in self.known_devices if item.get("id") == device_id), None)
        record = {
            "id": device_id,
            "name": str(state.get("name") or (existing or {}).get("name") or device_id).strip()[:120],
            "backend": str(state.get("backend") or self.device_backend),
            "kinds": [str(kind) for kind in (state.get("kinds") or (existing or {}).get("kinds") or []) if str(kind) in ("vibration", "suction")],
            "last_connected_at": now,
            "connect_count": int((existing or {}).get("connect_count") or 0) + 1,
        }
        if not record["kinds"]:
            record["kinds"] = ["vibration", "suction"]
        cleaned = self._clean_known_device(record)
        if cleaned is None:
            return
        self.known_devices = sorted(
            [item for item in self.known_devices if item.get("id") != device_id] + [cleaned],
            key=lambda item: int(item.get("last_connected_at") or 0),
            reverse=True,
        )[:20]
        self._save_known_devices_locked()

    def known_devices_payload(self) -> list[dict[str, Any]]:
        with self.lock:
            return [
                {**item, "kinds": list(item.get("kinds") or [])}
                for item in self.known_devices
            ]

    def device_disconnect(self) -> tuple[bool, Any]:
        if self.device_backend == "mock":
            ok = self.post_mock("disconnect")
            with self.lock:
                return (True, self.device_state()) if ok else (False, "Mock 设备不可用")
        client = self.device_client
        if client is None:
            return False, self.device_start_error or "设备后台未启动"
        try:
            state = client.disconnect()
        except Exception as exc:  # noqa: BLE001
            _, message = self._device_error_payload(exc)
            with self.lock:
                self.machine.last_error = message
                self._flush_locked()
            return False, message
        with self.lock:
            # 用户明确点了“断开连接”：先暂停自动重连，下一次手动扫描/连接或重启服务再恢复。
            self._auto_connect_paused = True
            self._apply_device_state_locked(state)
            return True, self.device_state()

    def device_status(self) -> dict[str, Any]:
        client = self.device_client
        status: dict[str, Any] = {"backend": self.device_backend, "devices": list(self.device_devices)}
        if client is not None and hasattr(client, "status"):
            try:
                status.update(client.status())
            except Exception:
                pass
        if self.device_start_error:
            status["start_error"] = self.device_start_error
        return status

    def device_diagnostics_payload(self) -> dict[str, Any]:
        """脱敏诊断包：给 AI/协作者看协议与事件，不包含地址、用户名、聊天与密钥。"""
        with self.lock:
            return build_diagnostics_payload(
                self, datetime.now(BEIJING_TZ).isoformat(timespec="seconds")
            )

    def set_device_backend(self, backend: str) -> tuple[bool, str]:
        if backend not in available_backends():
            return False, f"不支持的设备后端：{backend}"
        with self.lock:
            if self._closed:
                return False, "服务已关闭"
            if backend == self.device_backend:
                return True, ""
            self._auto_connect_paused = False
            if self.machine.state == "active":
                self.queue.submit("stop.system", ts=self._now())
                self._drain_locked()
                self._flush_locked()
                self._persist_runtime_locked(force=True)
            old_client = self.device_client
            self.device_client = None
            self._armed_session = None
            if old_client is not None:
                try:
                    old_client.close()
                except Exception:
                    pass
            if self.machine.device_connected:
                self.queue.submit("device.disconnected", ts=self._now())
                self._drain_locked()
                self._flush_locked()
            self.device_backend = backend
            self.mock = backend == "mock"
            self.device_devices = []
            self.device_start_error = None
            self.store.set_setting("device_backend", backend)
            if backend == "mock":
                self.queue.submit("device.connected", ts=self._now())
                self._drain_locked()
                self._flush_locked()
            else:
                from .device_client import DeviceClient

                client = DeviceClient(
                    backend,
                    on_event=self._on_device_event,
                    cwd=Path(__file__).resolve().parents[1],
                )
                try:
                    client.start()
                except Exception as exc:  # noqa: BLE001
                    self.device_start_error = str(exc)
                self.device_client = client
            self._flush_locked()
            return True, ""

    # ------------------------------------------------------------------ 查询端口
    def _set_active_conversation_locked(self, conversation_id: int) -> None:
        self._active_conversation_id = int(conversation_id)
        self.store.set_setting("conversation.active_id", int(conversation_id))

    def conversations_payload(self) -> dict[str, Any]:
        with self.lock:
            items = self.store.list_conversations()
            if not items:
                created = self.store.create_conversation("新会话", self._now())
                self._set_active_conversation_locked(int(created["id"]))
                items = self.store.list_conversations()
            if self.store.get_conversation(self._active_conversation_id) is None:
                self._set_active_conversation_locked(int(items[0]["id"]))
            return {
                "conversations": items,
                "active_conversation_id": int(self._active_conversation_id),
            }

    def create_conversation(self, title: str = "新会话") -> dict[str, Any]:
        with self.lock:
            conv = self.store.create_conversation(title or "新会话", self._now())
            self._set_active_conversation_locked(int(conv["id"]))
            return conv

    def select_conversation(self, conversation_id: int) -> dict[str, Any] | None:
        with self.lock:
            conv = self.store.get_conversation(conversation_id)
            if conv is None:
                return None
            self._set_active_conversation_locked(int(conv["id"]))
            self._followup_due_ms = None
            self._followup_gen = None
            return conv

    def rename_conversation(self, conversation_id: int, title: str) -> dict[str, Any] | None:
        with self.lock:
            if self.store.get_conversation(conversation_id) is None:
                return None
            if not self.store.rename_conversation(conversation_id, title):
                return None
            return self.store.get_conversation(conversation_id)

    def delete_conversation(self, conversation_id: int) -> dict[str, Any] | None:
        with self.lock:
            deleted = self.store.delete_conversation(conversation_id, self._now())
            if deleted is None:
                return None
            if int(conversation_id) == int(self._active_conversation_id):
                self._followup_due_ms = None
                self._followup_gen = None
                self._idle_due_ms = None
                self._idle_gen = None
                replacement = deleted.get("replacement")
                if isinstance(replacement, dict) and replacement.get("id"):
                    self._set_active_conversation_locked(int(replacement["id"]))
                else:
                    remaining = self.store.list_conversations()
                    if remaining:
                        self._set_active_conversation_locked(int(remaining[0]["id"]))
        self._clear_surfcore_history(str(deleted.get("session_key") or ""))
        return {
            "deleted_id": int(deleted["deleted_id"]),
            "replacement": deleted.get("replacement"),
            "active_conversation_id": int(self._active_conversation_id),
            "conversations": self.store.list_conversations(),
        }

    def history(self, limit: int = 50, conversation_id: int | None = None) -> list[dict[str, Any]]:
        with self.lock:
            conv_id = int(conversation_id if conversation_id is not None else self._active_conversation_id)
            if self.store.get_conversation(conv_id) is None:
                return []
            return self.store.recent_messages(limit, conv_id)

    def export_conversation(self, conversation_id: int | None = None) -> dict[str, Any]:
        """导出指定分支的全部对话（仅本机数据库，不请求模型、不改动任何数据）。"""
        with self.lock:
            conv_id = int(conversation_id if conversation_id is not None else self._active_conversation_id)
            conv = self.store.get_conversation(conv_id)
            if conv is None:
                raise KeyError(conv_id)
            rows = self.store.conversation_messages(conv_id)
            return {
                "app": "春风·伴侣",
                "exported_at": self._now(),
                "conversation": {
                    "id": int(conv["id"]),
                    "title": str(conv.get("title") or "新会话"),
                    "created_at": int(conv.get("created_at") or 0),
                    "updated_at": int(conv.get("updated_at") or 0),
                    "message_count": len(rows),
                },
                "messages": [
                    {
                        "message_id": str(row.get("message_id") or ""),
                        "role": str(row.get("role") or ""),
                        "text": str(row.get("text") or ""),
                        "at": int(row.get("at") or 0),
                        "final": True,
                    }
                    for row in rows
                ],
            }

    def _clear_surfcore_history(self, session_key: str) -> None:
        clear_surfcore = getattr(self.surfcore_client, "clear_history", None)
        if not callable(clear_surfcore):
            return
        try:
            # 只清对应分支的 SurfCore 当前对话；记忆卡保持不动。
            clear_surfcore("chunfeng", session_key)
        except TypeError:
            if not session_key:
                try:
                    clear_surfcore("chunfeng")
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass

    def clear_history(self, conversation_id: int | None = None) -> int:
        """清空指定会话（默认当前分支）的本机与 SurfCore 对话历史；不动记忆卡、人格、设置或设备会话。"""
        with self.lock:
            conv_id = int(conversation_id if conversation_id is not None else self._active_conversation_id)
            if self.store.get_conversation(conv_id) is None:
                raise KeyError(conv_id)
            session_key = self.store.session_key_for(conv_id)
            count = self.store.clear_conversation(conv_id)
            if conv_id == int(self._active_conversation_id):
                self._followup_due_ms = None
                self._followup_gen = None
                self._followup_count = 0
                self._last_followup_at = None
                self._idle_due_ms = None
                self._idle_gen = None
        self._clear_surfcore_history(session_key)
        return count

    def import_conversation_memory(self, conversation_id: int | None = None) -> dict[str, Any]:
        """显式把指定分支的整条对话导入 SurfCore 记忆卡。

        只读本机当前分支，不认识别人分支；不改任何会话、设备、dev_mode/no_memory 或已有记忆。
        导入属于用户手动动作，因此 SurfCore 会绕过 noMemory 自动写入限制，但保持 noMemory 开启。
        """
        with self.lock:
            conv_id = int(conversation_id if conversation_id is not None else self._active_conversation_id)
            if self.store.get_conversation(conv_id) is None:
                raise KeyError(conv_id)
            rows = self.store.conversation_messages(conv_id)
        messages: list[dict[str, Any]] = []
        skipped = 0
        chars = 0
        limit_reached = False
        for row in rows:
            role = str(row.get("role") or "").lower()
            text = str(row.get("text") or "").strip()
            if role not in ("user", "assistant") or not text:
                skipped += 1
                continue
            if limit_reached or len(messages) >= 5000 or chars + len(text) > 600000:
                limit_reached = True
                skipped += 1
                continue
            messages.append({"role": role, "text": text, "at": int(row.get("at") or 0)})
            chars += len(text)
        if not messages:
            raise ValueError("当前分支没有可导入的用户/助手消息")
        import_surfcore = getattr(self.surfcore_client, "import_memory", None)
        if not callable(import_surfcore):
            raise RuntimeError("当前 SurfCore 客户端不支持导入对话记忆")
        result = import_surfcore(messages, "chunfeng")
        return {
            "ok": True,
            "conversation_id": conv_id,
            "messages": len(messages),
            "skipped": skipped,
            "added": int(result.get("added") or 0),
            "events": int(result.get("events") or 0),
            "no_memory": bool(self.store.get_setting("dev_mode", False)),
        }

    # ------------------------------------------------------------------ M5.5 屏幕共看
    def _read_secret(self, key_enc: str) -> str:
        token = str(self.store.get_setting(key_enc, "") or "")
        if not token:
            return ""
        try:
            return unprotect_secret(token)
        except SecretStoreError:
            return ""

    def _screen_config(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.store.get_setting("screen.enabled", False)),
            "vision_provider": str(self.store.get_setting("screen.vision_provider", "dsh") or "dsh").strip().lower(),
            "vision_url": str(self.store.get_setting("screen.vision_url", "") or "").strip(),
            "vision_model": str(self.store.get_setting("screen.vision_model", "") or "").strip(),
            "vision_api_key": self._read_secret("screen.vision_api_key_enc"),
            "cloud_consent": bool(self.store.get_setting("screen.cloud_consent", False)),
            "cloud_consent_for": str(self.store.get_setting("screen.cloud_consent_for", "") or ""),
            "auto_summary": bool(self.store.get_setting("screen.auto_summary", True)),
            "proactive": bool(self.store.get_setting("screen.proactive", True)),
        }

    def _screen_target_fingerprint(self, cfg: dict[str, Any], target: dict[str, Any] | None = None) -> str:
        """云端同意绑定的目标：换模型/换地址/换通道即失效。"""
        provider = str(cfg.get("vision_provider") or "dsh")
        if provider == "dsh":
            if not isinstance(target, dict):
                return ""
            return f"dsh|{target.get('provider') or ''}|{target.get('model') or ''}"
        return f"{provider}|{cfg.get('vision_url') or ''}|{cfg.get('vision_model') or ''}"

    def _migrate_legacy_consent_locked(self, cfg: dict[str, Any], fp: str) -> None:
        """旧版没有绑定目标的宽泛同意无法证明目标未变，不迁移到当前目标，要求重新明确勾选。"""
        if not fp or not cfg.get("cloud_consent") or cfg.get("cloud_consent_for"):
            return
        self.store.set_setting("screen.cloud_consent", False)
        self.store.set_setting("screen.cloud_consent_for", "")
        cfg["cloud_consent"] = False
        cfg["cloud_consent_for"] = ""

    def _sync_surfcore_no_memory(self, enabled: bool) -> bool:
        """开发模式下让 SurfCore 同步关闭旁路写记忆；失败只记待同步，不阻断本地使用。"""
        with self._surfcore_sync_lock:
            self._surfcore_no_memory_last_attempt = self._now()
            fn = getattr(self.surfcore_client, "set_no_memory", None)
            if not callable(fn):
                self._surfcore_no_memory_synced = None
                self._surfcore_no_memory_pending = False
                self._surfcore_no_memory_error = "当前 SurfCore 客户端不支持 no-memory 同步"
                return False
            try:
                fn(bool(enabled))
            except Exception as exc:  # noqa: BLE001 - SurfCore 暂时不可用不应阻断本地使用
                self._surfcore_no_memory_pending = True
                self._surfcore_no_memory_error = str(exc)[:200]
                return False
            self._surfcore_no_memory_synced = bool(enabled)
            self._surfcore_no_memory_pending = False
            self._surfcore_no_memory_error = ""
            return True

    def _retry_surfcore_no_memory_if_pending(self) -> None:
        """待同步状态下，在请求/轮询前按 5 秒节流重试 no-memory 设置。"""
        if not self._surfcore_no_memory_pending:
            return
        now = self._now()
        with self._surfcore_sync_lock:
            if not self._surfcore_no_memory_pending:
                return
            if now - self._surfcore_no_memory_last_attempt < self._surfcore_no_memory_retry_ms:
                return
        desired = bool(self.store.get_setting("dev_mode", False))
        self._sync_surfcore_no_memory(desired)

    def _screen_send_allowed_locked(self, cfg: dict[str, Any]) -> tuple[bool, str, str]:
        """发图前的最后一道检查：通道/端点/同意与当前目标一致才放行。"""
        if not cfg.get("enabled"):
            return False, "屏幕共看已关闭", ""
        provider = cfg.get("vision_provider") or "dsh"
        if provider != "dsh":
            if not (cfg.get("vision_url") and cfg.get("vision_model")):
                return False, "请先配置视觉模型", ""
            fp = self._screen_target_fingerprint(cfg)
            self._migrate_legacy_consent_locked(cfg, fp)
            if not is_loopback_url(str(cfg.get("vision_url") or "")):
                if not cfg.get("cloud_consent") or cfg.get("cloud_consent_for") != fp:
                    return False, "视觉模型不在本机，请重新勾选同意把画面发往云端", fp
            return True, "", fp
        if self.surfcore_client.host() is None:
            return False, "屏幕共看需要本机 SurfCore（主模型直接看画面）", ""
        try:
            status = self.surfcore_client.screen_vision_status()
        except SurfCoreError as exc:
            return False, f"无法确认 DSH 视觉模型：{exc}", ""
        target = status.get("target") if isinstance(status.get("target"), dict) else {}
        fp = self._screen_target_fingerprint(cfg, target)
        if status.get("local") is True:
            return True, "", fp
        self._migrate_legacy_consent_locked(cfg, fp)
        if not cfg.get("cloud_consent") or cfg.get("cloud_consent_for") != fp:
            provider_name = target.get("provider") or "unknown"
            model_name = target.get("model") or "unknown"
            return False, f"当前 DSH 模型在云端（{provider_name}/{model_name}）；请先勾选同意把当前画面发送给该云端模型", fp
        return True, "", fp

    def _screen_status_locked(self) -> dict[str, Any]:
        return dict(self._screen)

    def screen_payload(self) -> dict[str, Any]:
        with self.lock:
            cfg = self._screen_config()
            vision_ready = bool(self._screen_send_allowed_locked(cfg)[0])
            return {
                "screen": self._screen_status_locked(),
                "config": {
                    "enabled": cfg["enabled"],
                    "vision_ready": vision_ready,
                    "cloud_consent": cfg["cloud_consent"],
                    "auto_summary": cfg["auto_summary"],
                    "proactive": cfg["proactive"],
                },
            }

    def _broadcast_screen_state_locked(self) -> None:
        self._broadcast(self._envelope("screen.state", self._screen_status_locked()))

    def _pause_screen_locked(self, reason: str) -> None:
        if self._screen.get("status") not in ("watching", "paused"):
            return
        self._screen["status"] = "paused"
        self._screen["reason"] = str(reason or "已暂停")[:200]
        self._screen["session_id"] = None
        self._screen_session_id = None
        self._screen_frame = None
        self._screen_frame_at = 0
        self._screen_frame_mime = ""
        self._broadcast_screen_state_locked()

    def screen_start(self) -> tuple[bool, str]:
        with self.lock:
            if self._closed:
                return False, "服务已关闭"
            if not bool(self.store.get_setting("age_confirmed", False)):
                return False, "请先确认已满 18 岁"
            cfg = self._screen_config()
            if not cfg["enabled"]:
                return False, "请先在设置中开启「屏幕共看」"
            allowed, why, fp = self._screen_send_allowed_locked(cfg)
            if not allowed:
                return False, why
            now = self._now()
            self._screen_session_id = uuid.uuid4().hex
            self._screen = {
                "status": "watching",
                "reason": "",
                "session_started_at": now,
                "last_frame_at": None,
                "last_proactive_at": None,
                "last_offer_at": None,
                "frames": 0,
                "summary": "",
                "session_id": self._screen_session_id,
                "last_session_id": None,
                "vision_target": fp,
            }
            self._screen_frame = None
            self._screen_frame_at = 0
            self._screen_frame_mime = "image/jpeg"
            self._broadcast_screen_state_locked()
            return True, ""

    def screen_pause(self, reason: str = "已暂停") -> None:
        with self.lock:
            self._pause_screen_locked(reason)

    def screen_stop(self, reason: str = "已结束") -> None:
        image: str | None = None
        sid: str | None = None
        image_mime = self._screen_frame_mime
        started = 0
        auto_summary = False
        stop_seq = 0
        with self.lock:
            if self._screen.get("status") == "off":
                return
            image = self._screen_frame
            sid = self._screen_session_id
            image_mime = self._screen_frame_mime
            started = int(self._screen.get("session_started_at") or 0)
            auto_summary = self._screen_config()["auto_summary"]
            self._screen["status"] = "off"
            self._screen["reason"] = str(reason or "已结束")[:200]
            self._screen["session_id"] = None
            self._screen["last_session_id"] = sid
            self._screen_session_id = None
            self._screen_frame = None
            self._screen_frame_at = 0
            self._screen_frame_mime = ""
            self._screen_stop_seq += 1
            stop_seq = self._screen_stop_seq
            self._broadcast_screen_state_locked()
        if image and sid and auto_summary and self._now() - started >= 30_000:
            threading.Thread(
                target=self._screen_summary_job,
                args=(image, sid, image_mime, stop_seq),
                name="chunfeng-screen-summary",
                daemon=True,
            ).start()

    def submit_screen_frame(self, image: Any, changed: bool = False) -> tuple[bool, str]:
        """接收浏览器内存里的当前帧；只排队，绝不在 HTTP 线程里调用模型。"""
        try:
            mime, _ = parse_image_data_url(image)
        except ScreenError as exc:
            return False, str(exc)
        with self.lock:
            if self._closed:
                return False, "服务已关闭"
            if not bool(self.store.get_setting("age_confirmed", False)):
                return False, "请先确认已满 18 岁"
            if self._screen.get("status") != "watching" or not self._screen_session_id:
                return False, "屏幕共看当前没有在观看"
            sid = self._screen_session_id
            item = ("frame", {"image": image, "mime": mime, "changed": bool(changed), "session_id": sid})
            try:
                self._screen_q.put_nowait(item)
            except queue.Full:
                try:
                    self._screen_q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._screen_q.put_nowait(item)
                except queue.Full:
                    return False, "画面处理不过来，先丢掉了这一帧"
            return True, ""

    def _screen_loop(self) -> None:
        while True:
            item = self._screen_q.get()
            if item is None:
                return
            kind, data = item
            if kind != "frame":
                continue
            try:
                self._screen_process(data)
            except Exception as exc:  # noqa: BLE001 - 不能让屏幕线程死掉
                with self.lock:
                    self.machine.last_error = f"屏幕共看失败: {str(exc)[:200]}"[:500]
                    if self._screen.get("status") == "watching":
                        self._pause_screen_locked(f"屏幕处理失败（已暂停）：{str(exc)[:100]}")

    def _screen_process(self, item: dict[str, Any]) -> None:
        image = item["image"]
        sid = item["session_id"]
        with self.lock:
            if self._screen.get("status") != "watching" or self._screen_session_id != sid:
                return
            cfg = self._screen_config()
        with self.lock:
            if self._screen.get("status") != "watching" or self._screen_session_id != sid:
                return
            now = self._now()
            self._screen_frame = image
            self._screen_frame_mime = str(item.get("mime") or "image/jpeg")
            self._screen_frame_at = now
            self._screen["last_frame_at"] = now
            self._screen["frames"] = int(self._screen.get("frames") or 0) + 1
            started = int(self._screen.get("session_started_at") or now)
            lastp = int(self._screen.get("last_proactive_at") or 0)
            last_offer = int(self._screen.get("last_offer_at") or 0)
            conv_id = int(self._active_conversation_id)
            if self.store.get_conversation(conv_id) is None:
                conv_id = int(self.store.conversation_id())
            session_key = self.store.session_key_for(conv_id)
            recent = self.store.recent_messages(8, conv_id)
            last_user = next((m for m in reversed(recent) if m.get("role") == "user"), None)
            chatting = bool(last_user and now - int(last_user.get("at") or 0) < SCREEN_CHAT_QUIET_MS)
            should_comment = bool(
                cfg["proactive"]
                and item.get("changed")
                and now - started >= 2000
                and (lastp == 0 or now - lastp >= SCREEN_PROACTIVE_MIN_MS)
                and (last_offer == 0 or now - last_offer >= SCREEN_PROACTIVE_MIN_MS)
                and not chatting
            )
            self._broadcast_screen_state_locked()
            screen_ctx = {
                "state": self.machine.state,
                "control_owner": self.machine.control_owner,
                "current_stage": self.stage,
                "device": self.device_state(),
                "session_key": session_key,
            }
        if not should_comment:
            return
        # 屏幕主动接话必须和聊天共用一个模型通道：正在对话时这次就让位，不抢话。
        if not self._model_lock.acquire(blocking=False):
            return
        try:
            with self.lock:
                if self._screen.get("status") != "watching" or self._screen_session_id != sid:
                    return
                now = self._now()
                lastp = int(self._screen.get("last_proactive_at") or 0)
                last_offer = int(self._screen.get("last_offer_at") or 0)
                if lastp and now - lastp < SCREEN_PROACTIVE_MIN_MS:
                    return
                if last_offer and now - last_offer < SCREEN_PROACTIVE_MIN_MS:
                    return
                # 这次只是“递一眼给她看、由她决定说不说”：先记下候选时刻，
                # 只有她真的开口了才更新 last_proactive_at；沉默不写消息、不写记忆。
                self._screen["last_offer_at"] = now
                self._broadcast_screen_state_locked()
                cfg = self._screen_config()
                allowed, why, _ = self._screen_send_allowed_locked(cfg)
                if not allowed:
                    self._pause_screen_locked(why)
                    return
                screen_ctx = {
                    "state": self.machine.state,
                    "control_owner": self.machine.control_owner,
                    "current_stage": self.stage,
                    "device": self.device_state(),
                    "session_key": session_key,
                }
            try:
                self._retry_surfcore_no_memory_if_pending()
                result = self.surfcore_client.screen_chat({
                    "mode": "comment",
                    "screen": {"image": image, "mime": item.get("mime") or self._screen_frame_mime},
                    "vision": {
                        "mode": "dsh" if cfg["vision_provider"] == "dsh" else "openai",
                        "base_url": cfg["vision_url"],
                        "model": cfg["vision_model"],
                        "api_key": cfg["vision_api_key"],
                    },
                    "cloud_consent": cfg["cloud_consent"],
                    "no_memory": bool(self.store.get_setting("dev_mode", False)),
                    **screen_ctx,
                })
            except Exception as exc:  # noqa: BLE001
                with self.lock:
                    if self._screen.get("status") == "watching" and self._screen_session_id == sid:
                        self._pause_screen_locked(f"视觉模型不可用（已暂停）：{str(exc)[:100]}")
                return
            text = str(result.get("reply") or "").strip()
            if not text:
                return
            now = self._now()
            with self.lock:
                if self._screen.get("status") != "watching" or self._screen_session_id != sid:
                    return
                self._screen["last_proactive_at"] = now
                if self.store.get_conversation(conv_id) is None:
                    return
                msg_id = f"scr-{self._instance}-{uuid.uuid4().hex[:8]}"
                self.store.add_message(msg_id, "assistant", text[:1000], now, conv_id)
                self._broadcast(self._envelope(
                    "message",
                    {
                        "message_id": msg_id,
                        "conversation_id": conv_id,
                        "role": "assistant",
                        "text": text[:1000],
                        "final": True,
                        "at": now,
                    },
                    msg_id=f"scr-env-{self._instance}-{uuid.uuid4().hex[:8]}",
                    ts=now,
                ))
                stage = result.get("stage")
                if isinstance(stage, str) and stage in MODEL_STAGES and stage != self.stage:
                    self.stage = stage
                    self.store.set_setting("app.stage", stage)
                    self._broadcast(self._envelope("state.snapshot", self._state_payload_locked()))
        finally:
            self._model_lock.release()

    def _screen_summary_job(self, image: str, sid: str, image_mime: str = "image/jpeg", stop_seq: int = 0) -> None:
        try:
            with self._model_lock:
                with self.lock:
                    cfg = self._screen_config()
                    allowed, why, _ = self._screen_send_allowed_locked(cfg)
                    if not allowed:
                        self._screen["summary_error"] = f"未生成摘要：{why}"[:160]
                        self._broadcast_screen_state_locked()
                        return
                    screen_ctx = {
                        "state": self.machine.state,
                        "control_owner": self.machine.control_owner,
                        "current_stage": self.stage,
                        "device": self.device_state(),
                    }
                self._retry_surfcore_no_memory_if_pending()
                result = self.surfcore_client.screen_chat({
                    "mode": "summary",
                    "screen": {"image": image, "mime": image_mime},
                    "vision": {
                        "mode": "dsh" if cfg["vision_provider"] == "dsh" else "openai",
                        "base_url": cfg["vision_url"],
                        "model": cfg["vision_model"],
                        "api_key": cfg["vision_api_key"],
                    },
                    "cloud_consent": cfg["cloud_consent"],
                    "no_memory": bool(self.store.get_setting("dev_mode", False)),
                    **screen_ctx,
                })
            summary = str(result.get("summary") or "").strip()[:200]
            if not summary:
                return
            with self.lock:
                # 只允许写入本次停止对应的摘要，不能落到新一轮共看会话里。
                if (
                    stop_seq == self._screen_stop_seq
                    and self._screen.get("status") == "off"
                    and self._screen.get("last_session_id") == sid
                ):
                    self._screen["summary"] = summary
                    self._broadcast_screen_state_locked()
        except Exception as exc:  # noqa: BLE001
            with self.lock:
                if stop_seq == self._screen_stop_seq and self._screen.get("last_session_id") == sid:
                    self._screen["summary_error"] = str(exc)[:160]
                    self._broadcast_screen_state_locked()

    def settings_payload(self) -> dict[str, Any]:
        with self.lock:
            return {
                "settings": self._settings_for_client(),
                "persona": self.store.current_persona(),
                "personas": self.store.list_personas(),
                "brain": self.brain.describe(),
                "context": self.context.describe(cache_only=True),
                "memories": self.store.list_memories(100),
                "caps": dict(self.machine.caps),
                "db_path": self.store.path,
                "mock": self.mock,
                "device_backend": self.device_backend,
                "device_backends": available_backends(),
                "device_status": self.device_status(),
                "known_devices": self.known_devices_payload(),
                "hotkey": self.hotkey_status,
                "time": self.machine.now,
            }

    @staticmethod
    def _sniff_portrait_ext(raw: bytes) -> str:
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            return ".png"
        if raw.startswith(b"\xff\xd8\xff"):
            return ".jpg"
        if raw.startswith((b"GIF87a", b"GIF89a")):
            return ".gif"
        if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            return ".webp"
        return ""

    def _user_portrait_paths(self) -> list[Path]:
        try:
            entries = list(self.portraits_dir.iterdir())
            root = self.portraits_dir.resolve()
        except OSError:
            return []
        paths: list[Path] = []
        for path in entries:
            if path.name.startswith(".") or path.suffix.lower() not in PORTRAIT_EXTENSIONS or not path.is_file():
                continue
            try:
                path.resolve().relative_to(root)
            except (OSError, ValueError):
                continue
            paths.append(path)
        paths.sort(key=lambda item: item.name.lower())
        return paths

    def portraits_payload(self) -> list[dict[str, Any]]:
        """内置立绘 + 本机 portraits 目录里的自定义图片（放进去自动出现）。"""
        hidden = self._hidden_portrait_ids()
        result = [
            {
                "id": portrait_id,
                "label": label,
                "note": note,
                "url": url,
                "custom": False,
            }
            for portrait_id, label, note, url in BUILTIN_PORTRAITS
            if portrait_id == "placeholder" or portrait_id not in hidden
        ]
        for path in self._user_portrait_paths():
            name = path.name
            result.append(
                {
                    "id": "user-" + name,
                    "label": path.stem,
                    "note": "自定义立绘 · 来自本机 portraits 目录",
                    "url": "/api/portraits/file/" + quote(name),
                    "custom": True,
                }
            )
        return result

    def _hidden_portrait_ids(self) -> set[str]:
        raw = self.store.get_setting("portrait.hidden_builtins", "[]")
        try:
            values = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            values = []
        if not isinstance(values, list):
            values = []
        builtin_ids = {item[0] for item in BUILTIN_PORTRAITS if item[0] != "placeholder"}
        return {str(value) for value in values if isinstance(value, str) and value in builtin_ids}

    def _portrait_ids(self) -> set[str]:
        return {item["id"] for item in self.portraits_payload()}

    def portrait_path(self, filename: Any) -> Path | None:
        name = str(filename or "")
        if not name or Path(name).name != name or name.startswith("."):
            return None
        try:
            root = self.portraits_dir.resolve()
            target = (root / name).resolve()
            target.relative_to(root)
        except (OSError, ValueError):
            return None
        if target.is_file() and target.suffix.lower() in PORTRAIT_EXTENSIONS:
            return target
        return None

    def import_portrait(self, filename: Any, data_url: Any) -> tuple[bool, Any]:
        if not isinstance(filename, str) or not isinstance(data_url, str):
            return False, "缺少图片文件名或图片数据"
        if not data_url.startswith("data:image/"):
            return False, "请选择 PNG / JPG / WebP / GIF 图片"
        try:
            header, payload = data_url.split(",", 1)
            declared = header[5:].split(";", 1)[0].strip().lower()
            if declared not in ("image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif"):
                return False, "只支持 PNG / JPG / WebP / GIF 图片"
            raw = base64.b64decode(payload, validate=True)
        except Exception:
            return False, "图片数据格式不正确"
        if not raw:
            return False, "图片内容为空"
        if len(raw) > MAX_PORTRAIT_BYTES:
            return False, "图片不能超过 8MB"
        ext = self._sniff_portrait_ext(raw)
        if not ext:
            return False, "文件内容不是有效的 PNG / JPG / WebP / GIF 图片"
        original_name = str(filename).replace("\\", "/").rsplit("/", 1)[-1].strip()
        stem = Path(original_name).stem if original_name else "portrait"
        stem = re.sub(r"[^\w\-. ]+", "_", stem).strip(" ._")[:80] or "portrait"
        try:
            self.portraits_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False, "无法创建立绘图片目录"
        target = self.portraits_dir / (stem + ext)
        index = 2
        while target.exists():
            target = self.portraits_dir / f"{stem}-{index}{ext}"
            index += 1
        try:
            target.write_bytes(raw)
        except OSError:
            return False, "保存图片失败"
        portrait_id = "user-" + target.name
        with self.lock:
            self.store.set_setting("portrait", portrait_id)
        return True, {"portrait": portrait_id, "portraits": self.portraits_payload()}

    def delete_portrait(self, portrait_id: Any) -> tuple[bool, Any]:
        """删除自定义图片或移除一个内置立绘；默认表情占位永远不能删除。"""
        if not isinstance(portrait_id, str) or not portrait_id:
            return False, "缺少要删除的立绘"
        if portrait_id == "placeholder":
            return False, "默认表情占位不能删除"
        if portrait_id not in self._portrait_ids():
            return False, "立绘不存在或已被删除"
        with self.lock:
            if portrait_id.startswith("user-"):
                target = self.portrait_path(portrait_id[len("user-"):])
                if target is None:
                    return False, "立绘不存在或已被删除"
                try:
                    target.unlink()
                except OSError:
                    return False, "删除图片文件失败"
            else:
                hidden = self._hidden_portrait_ids()
                hidden.add(portrait_id)
                self.store.set_setting(
                    "portrait.hidden_builtins",
                    json.dumps(sorted(hidden), ensure_ascii=False),
                )
            current = self.store.get_setting("portrait", "placeholder")
            if current == portrait_id or current not in self._portrait_ids():
                self.store.set_setting("portrait", "placeholder")
                current = "placeholder"
            return True, {
                "deleted": portrait_id,
                "portrait": current,
                "portraits": self.portraits_payload(),
            }

    def _settings_for_client(self) -> dict[str, Any]:
        """本机界面可见设置；模型密钥只回传“是否已设置”，不回传明文。"""
        data = self.store.all_settings()
        legacy = data.pop("model.api_key", "")
        protected = data.pop("model.api_key_enc", "")
        data["model.api_key_set"] = bool(protected or legacy)
        vision_protected = data.pop("screen.vision_api_key_enc", "")
        data["screen.vision_api_key_set"] = bool(vision_protected)
        if not str(data.get("persona.name") or "").strip():
            data["persona.name"] = DEFAULT_PERSONA_NAME
        if not str(data.get("persona.card") or "").strip():
            data["persona.card"] = DEFAULT_PERSONA_CARD
        if "memory.card" not in data:
            data["memory.card"] = DEFAULT_MEMORY_CARD
        if data.get("portrait") not in self._portrait_ids():
            data["portrait"] = "placeholder"
        data["ai.sensitivity"] = self._ai_sensitivity_percent()
        return data

    def _restore_settings(self, before: dict[str, Any]) -> None:
        now = self.store.all_settings()
        updates = {key: value for key, value in before.items() if now.get(key) != value}
        deletes = {key for key in now if key not in before}
        if updates or deletes:
            self.store.set_settings(updates, deletes)

    def update_settings(self, data: Any) -> tuple[bool, str]:
        """设置更新要么整体成功，要么在校验失败后回滚为更新前的快照。"""
        with self.lock:
            before = self.store.all_settings()
            old_dev_mode = bool(before.get("dev_mode", False))
            try:
                ok, err = self._update_settings_locked(data)
            except Exception:
                self._restore_settings(before)
                raise
            if not ok:
                self._restore_settings(before)
                return False, err
            new_dev_mode = bool(self.store.get_setting("dev_mode", False))
            if new_dev_mode != old_dev_mode:
                self._sync_surfcore_no_memory(new_dev_mode)
                self.context.invalidate()
            return True, ""

    def _update_settings_locked(self, data: Any) -> tuple[bool, str]:
        if not isinstance(data, dict):
            return False, "设置必须是对象"
        with self.lock:
            old_screen_cfg = self._screen_config()
            old_consent = bool(old_screen_cfg.get("cloud_consent", False))
            if "age_confirmed" in data:
                if not isinstance(data["age_confirmed"], bool):
                    return False, "age_confirmed 必须是布尔值"
                self.store.set_setting("age_confirmed", data["age_confirmed"])
            if "ai.sensitivity" in data:
                value = data["ai.sensitivity"]
                if type(value) is not int or not (AI_SENSITIVITY_MIN <= value <= AI_SENSITIVITY_MAX):
                    return False, f"ai.sensitivity 必须是 {AI_SENSITIVITY_MIN}–{AI_SENSITIVITY_MAX} 的整数"
                self.store.set_setting("ai.sensitivity", value)
            if "theme" in data:
                theme = data["theme"]
                if isinstance(theme, str):
                    if len(theme) > 40:
                        return False, "theme 不合法"
                    self.store.set_setting("theme", theme)
                elif isinstance(theme, dict):
                    allowed = {"preset", "bg", "accent", "text"}
                    if set(theme) - allowed:
                        return False, "theme 只能包含 preset/bg/accent/text"
                    preset = theme.get("preset", "custom")
                    if preset not in ("night", "dusk", "mint", "ocean", "custom"):
                        return False, "theme.preset 不合法"
                    for key in ("bg", "accent", "text"):
                        if key in theme:
                            value = theme[key]
                            if (
                                not isinstance(value, str)
                                or len(value) != 7
                                or value[0] != "#"
                                or any(ch not in "0123456789abcdefABCDEF" for ch in value[1:])
                            ):
                                return False, f"theme.{key} 必须是 #RRGGBB"
                    self.store.set_setting("theme", json.dumps(theme, ensure_ascii=False, sort_keys=True))
                else:
                    return False, "theme 必须是字符串或对象"
            if "brain.provider" in data:
                if data["brain.provider"] not in ("auto", "surfcore", "builtin"):
                    return False, "brain.provider 只能是 auto/surfcore/builtin"
                self.store.set_setting("brain.provider", data["brain.provider"])
            if "portrait" in data:
                if data["portrait"] not in self._portrait_ids():
                    return False, "立绘不存在或不可用；请刷新页面后重新选择"
                self.store.set_setting("portrait", data["portrait"])
            persona_changed = False
            for key, max_len in (
                ("persona.name", 24),
                ("persona.card", 8000),
                ("memory.card", 4000),
            ):
                if key in data:
                    value = data[key]
                    if not isinstance(value, str):
                        return False, f"{key} 必须是字符串"
                    if len(value) > max_len:
                        return False, f"{key} 不能超过 {max_len} 字"
                    self.store.set_setting(key, value.strip())
                    persona_changed = True
            if "model.enabled" in data:
                if not isinstance(data["model.enabled"], bool):
                    return False, "model.enabled 必须是布尔值"
                self.store.set_setting("model.enabled", data["model.enabled"])
            for key, max_len in (
                ("model.base_url", 500),
                ("model.name", 200),
            ):
                if key in data:
                    value = data[key]
                    if not isinstance(value, str):
                        return False, f"{key} 必须是字符串"
                    value = value.strip()
                    if len(value) > max_len:
                        return False, f"{key} 太长"
                    if key == "model.base_url" and value and not (
                        value.startswith("http://") or value.startswith("https://")
                    ):
                        return False, "model.base_url 必须以 http:// 或 https:// 开头"
                    if key == "model.base_url":
                        old_url = str(self.store.get_setting("model.base_url", "") or "")
                        if _url_origin(value) != _url_origin(old_url):
                            # 凭据绑定端点来源：换 scheme/host/port 后旧 key 必须重输，
                            # 不能把已保存的 Bearer key 发给新地址。
                            self.store.delete_setting("model.api_key_enc")
                            self.store.delete_setting("model.api_key")
                    self.store.set_setting(key, value)
            if "model.api_key" in data:
                value = data["model.api_key"]
                if not isinstance(value, str):
                    return False, "model.api_key 必须是字符串"
                value = value.strip()
                if len(value) > 2000:
                    return False, "model.api_key 太长"
                if value:
                    try:
                        protected = protect_secret(value)
                    except SecretStoreError as exc:
                        return False, str(exc)
                    self.store.set_setting("model.api_key_enc", protected)
                    self.store.delete_setting("model.api_key")
                else:
                    self.store.delete_setting("model.api_key_enc")
                    self.store.delete_setting("model.api_key")
            for key in ("dev_mode", "screen.enabled", "screen.auto_summary", "screen.proactive"):
                if key in data:
                    if not isinstance(data[key], bool):
                        return False, f"{key} 必须是布尔值"
                    self.store.set_setting(key, data[key])
            for key, max_len in (
                ("screen.vision_provider", 40),
                ("screen.vision_url", 500),
                ("screen.vision_model", 200),
            ):
                if key in data:
                    value = data[key]
                    if not isinstance(value, str):
                        return False, f"{key} 必须是字符串"
                    value = value.strip()
                    if len(value) > max_len:
                        return False, f"{key} 太长"
                    if key.endswith("_url") and value and not value.startswith(("http://", "https://")):
                        return False, f"{key} 必须以 http:// 或 https:// 开头"
                    if key == "screen.vision_url" and value and not is_loopback_url(value):
                        if value != old_screen_cfg.get("vision_url") and data.get("screen.cloud_consent") is not True:
                            return False, "screen.vision_url 不在本机，需同时明确同意把画面发往云端"
                        if value == old_screen_cfg.get("vision_url") and not bool(data.get("screen.cloud_consent", old_consent)):
                            return False, "screen.vision_url 不在本机，需同时明确同意把画面发往云端"
                    if key == "screen.vision_url":
                        old_vision_url = str(old_screen_cfg.get("vision_url") or "")
                        if _url_origin(value) != _url_origin(old_vision_url):
                            self.store.delete_setting("screen.vision_api_key_enc")
                            self.store.delete_setting("screen.vision_api_key")
                    if key == "screen.vision_provider":
                        value = value.lower()
                        if value not in ("dsh", "openai", "custom"):
                            return False, "不支持的视觉通道"
                    self.store.set_setting(key, value)
            for key, secret_key in (
                ("screen.vision_api_key", "screen.vision_api_key_enc"),
            ):
                if key in data:
                    value = data[key]
                    if not isinstance(value, str):
                        return False, f"{key} 必须是字符串"
                    value = value.strip()
                    if len(value) > 2000:
                        return False, f"{key} 太长"
                    if value:
                        try:
                            protected_value = protect_secret(value)
                        except SecretStoreError as exc:
                            return False, str(exc)
                        self.store.set_setting(secret_key, protected_value)
                    else:
                        self.store.delete_setting(secret_key)
            new_screen_cfg = self._screen_config()
            vision_changed = any(
                old_screen_cfg.get(k) != new_screen_cfg.get(k)
                for k in ("vision_provider", "vision_url", "vision_model", "vision_api_key")
            )
            if vision_changed:
                # 旧目标上的云端同意不能沿用到新目标。
                self.store.set_setting("screen.cloud_consent", False)
                self.store.set_setting("screen.cloud_consent_for", "")
            if "screen.cloud_consent" in data:
                if not isinstance(data["screen.cloud_consent"], bool):
                    return False, "screen.cloud_consent 必须是布尔值"
                if data["screen.cloud_consent"] is False:
                    self.store.set_setting("screen.cloud_consent", False)
                    self.store.set_setting("screen.cloud_consent_for", "")
                else:
                    cfg_now = self._screen_config()
                    if cfg_now["vision_provider"] != "dsh":
                        if not (cfg_now["vision_url"] and cfg_now["vision_model"]):
                            return False, "请先配置视觉模型再同意把画面发往云端"
                        fp = "" if is_loopback_url(cfg_now["vision_url"]) else self._screen_target_fingerprint(cfg_now)
                    else:
                        if self.surfcore_client.host() is None:
                            return False, "无法确认当前 DSH 视觉模型，不能绑定云端同意"
                        try:
                            vision_status = self.surfcore_client.screen_vision_status()
                        except SurfCoreError as exc:
                            return False, f"无法确认 DSH 视觉模型：{exc}"
                        target = vision_status.get("target") if isinstance(vision_status.get("target"), dict) else {}
                        if vision_status.get("local") is not True and not (target.get("provider") and target.get("model")):
                            return False, "当前 DSH 没有可用视觉模型，不能绑定云端同意"
                        fp = "" if vision_status.get("local") is True else self._screen_target_fingerprint(cfg_now, target)
                    self.store.set_setting("screen.cloud_consent", True)
                    self.store.set_setting("screen.cloud_consent_for", fp)
            final_cfg = self._screen_config()
            if data.get("screen.enabled") is False and self._screen.get("status") in ("watching", "paused"):
                self._screen["status"] = "off"
                self._screen["reason"] = "已关闭屏幕共看"
                self._screen["session_id"] = None
                self._screen["last_session_id"] = None
                self._screen_session_id = None
                self._screen_frame = None
                self._screen_frame_at = 0
                self._screen_frame_mime = ""
                self._screen_stop_seq += 1
                self._broadcast_screen_state_locked()
            elif self._screen.get("status") in ("watching", "paused") and (
                vision_changed or (old_consent and not bool(final_cfg.get("cloud_consent")))
            ):
                self._pause_screen_locked("视觉设置或云端同意已变更，请重新确认后开始")
            if "device_backend" in data:
                if data["device_backend"] not in available_backends():
                    return False, f"不支持的设备后端：{data['device_backend']}"
                if data["device_backend"] != self.device_backend:
                    ok, err = self.set_device_backend(str(data["device_backend"]))
                    if not ok:
                        return False, err
            if persona_changed:
                self.context.invalidate()
            return True, ""

    def debug_info(self) -> dict[str, Any]:
        with self.lock:
            desired_no_memory = bool(self.store.get_setting("dev_mode", False))
            no_memory_in_sync = (
                not self._surfcore_no_memory_pending
                and self._surfcore_no_memory_synced is not None
                and self._surfcore_no_memory_synced == desired_no_memory
            )
            return {
                "snapshot": self.machine.snapshot(),
                "actual": self.machine.actual_fields(),
                "device": self.device_state(),
                "caps": dict(self.machine.caps),
                "provider": self.brain.describe(),
                "surfcore": {
                    "no_memory": {
                        "desired": desired_no_memory,
                        "synced": self._surfcore_no_memory_synced,
                        "in_sync": no_memory_in_sync,
                        "pending": self._surfcore_no_memory_pending,
                        "error": self._surfcore_no_memory_error,
                    }
                },
                "followup": {
                    "due_ms": self._followup_due_ms,
                    "session_id": self._followup_session_id,
                    "count": self._followup_count,
                    "last_at": self._last_followup_at,
                    "allowed": self._followup_allowed_locked(),
                },
                "idle_proactive": {
                    "due_ms": self._idle_due_ms,
                    "last_at": self._idle_last_at,
                    "count_today": self._idle_count,
                    "daily_max": self._idle_daily_max,
                    "allowed_now": self._idle_allowed_locked(self._now()),
                },
                "context": self.context.describe(cache_only=True),
                "memories": self.store.list_memories(100),
                "pending_events": self.queue.pending_count,
                "queue": [
                    {"kind": c["kind"], "level": c["level"], "duration_ms": c["duration_ms"]}
                    for c in self.machine.queue
                ],
                "last_command": self.machine.last_command,
                "cooldown_until": self.machine.cooldown_until,
                "audit": self.store.audit_entries(50),
                "session_events": self.store.session_events(50),
                "device_events": self.store.device_events(100),
                "turn_decisions": self.store.turn_decisions(100),
                "settings": self._settings_for_client(),
                "db_path": self.store.path,
                "mock": self.mock,
                "device_backend": self.device_backend,
                "device_status": self.device_status(),
                "hotkey": self.hotkey_status,
                "simulate_connect_count": self._sim_connect_count,
                "clients": len(self.clients),
                "server_time": self.machine.now,
                "device_profiles": self.store.device_profiles(),
            }

    # ------------------------------------------------------------------ 本地轻量记忆
    def device_events(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.store.device_events(limit)

    def memories(self) -> list[dict[str, Any]]:
        return self.store.list_memories(100)

    def add_memory(self, text: Any, kind: Any = "其他") -> tuple[bool, Any]:
        if not isinstance(text, str):
            return False, "记忆内容必须是字符串"
        value = text.strip()
        if not value:
            return False, "记忆内容不能为空"
        if len(value) > 500:
            return False, "记忆内容不能超过 500 字"
        kind_value = str(kind or "其他").strip()
        if kind_value not in MEMORY_KINDS:
            kind_value = "其他"
        with self.lock:
            if self._closed:
                return False, "服务已关闭"
            if len(self.store.list_memories(500)) >= 200:
                return False, "本地记忆已达 200 条上限，请先删除不需要的条目"
            item = self.store.add_memory(value, kind_value, self._now())
        return True, item

    def delete_memory(self, memory_id: Any) -> tuple[bool, str]:
        if not isinstance(memory_id, int) or isinstance(memory_id, bool) or memory_id <= 0:
            return False, "memory_id 必须是正整数"
        with self.lock:
            if self._closed:
                return False, "服务已关闭"
            deleted = self.store.delete_memory(memory_id)
        return (True, "") if deleted else (False, "记忆不存在")

    def update_memory(self, memory_id: Any, text: Any, kind: Any = "其他") -> tuple[bool, Any]:
        if not isinstance(memory_id, int) or isinstance(memory_id, bool) or memory_id <= 0:
            return False, "memory_id 必须是正整数"
        if not isinstance(text, str):
            return False, "记忆内容必须是字符串"
        value = text.strip()
        if not value:
            return False, "记忆内容不能为空"
        if len(value) > 500:
            return False, "记忆内容不能超过 500 字"
        kind_value = str(kind or "其他").strip()
        if kind_value not in MEMORY_KINDS:
            kind_value = "其他"
        with self.lock:
            if self._closed:
                return False, "服务已关闭"
            item = self.store.update_memory(memory_id, value, kind_value, self._now())
        if item is None:
            return False, "记忆不存在"
        return True, item

    def shutdown(self) -> None:
        with self.lock:
            if self._closed:
                return
            self._exit_requested.set()
            self._followup_due_ms = None
            self._followup_gen = None
            self._screen["status"] = "off"
            self._screen["reason"] = "服务已关闭"
            self._screen_session_id = None
            self._screen_frame = None
            if self._active_stream and self._active_stream.get("active"):
                self._end_stream_locked(
                    self._active_stream,
                    interrupted=True,
                    remember=False,
                    broadcast=False,
                )
            if self.machine.state == "active":
                self.queue.submit("stop.system", ts=self._now())
                self._drain_locked()
                self._flush_locked()
                self._persist_runtime_locked(force=True)
            self._closed = True
            self._stop_event.set()
            with self._clients_lock:
                clients = list(self.clients)
                self.clients.clear()
            device_client = self.device_client
        # 关闭时丢弃未开始的排队会话，并保证唤醒 sentinel 不会因有界队列满而阻塞。
        while True:
            try:
                self._turn_q.get_nowait()
            except queue.Empty:
                break
        try:
            self._turn_q.put_nowait(None)
        except queue.Full:
            pass
        self._screen_q.put(None)
        for client in clients:
            try:
                client.close()
            except Exception:
                pass
        if device_client is not None:
            try:
                device_client.close()
            except Exception:
                pass
        if self._scheduler is not None:
            self._scheduler.join(timeout=1)
        if self._auto_connect_thread is not None:
            self._auto_connect_thread.join(timeout=1)
        self._worker.join(timeout=1)
        self._screen_worker.join(timeout=1)
        for stream_thread in list(self._stream_threads):
            stream_thread.join(timeout=1)
        self.store.close()

    def request_exit(self) -> None:
        """Ask the CLI event loop to shut down (also zeroes the device first)."""
        self._exit_requested.set()

    def exit_requested(self) -> bool:
        return self._exit_requested.is_set() or self._closed

    # ------------------------------------------------------------------ 运行态持久化与恢复
    def _clear_outputs_locked(self) -> None:
        for kind in self.machine.outputs:
            self.machine.outputs[kind] = 0
        self.machine.active_until.clear()

    def _persist_runtime_locked(self, force: bool = False) -> None:
        if not getattr(self, "_persist_enabled", False):
            return
        stop = dict(self.machine.stop) if self.machine.stop else None
        payload = {
            "state": self.machine.state,
            "stop": stop,
            "cooldown_until": self.machine.cooldown_until,
        }
        sig = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        if force or sig != self._runtime_sig:
            self._runtime_sig = sig
            self.store.set_setting("runtime.session", payload)

    def _restore_runtime_locked(self, saved: Any, recovered: int, now: int) -> None:
        """启动时恢复停止/冷却态；崩溃遗留的 active 必须补一次 system 停止。"""
        machine = self.machine
        state = saved.get("state") if isinstance(saved, dict) else None
        if state == "stopped" and isinstance(saved, dict):
            stop = saved.get("stop")
            at = stop.get("at") if isinstance(stop, dict) else None
            reason = stop.get("reason") if isinstance(stop, dict) else None
            machine.state = "stopped"
            machine.control_owner = None
            machine.session = None
            machine.stop = {
                "reason": reason if isinstance(reason, str) and reason in protocol.STOP_REASONS else "system",
                "at": int(at) if isinstance(at, int) and at >= 0 else now,
                "manual_resume_required": True,
            }
            machine.cooldown_until = None
            machine.elapsed_ms = 0
            machine.queue.clear()
            self._clear_outputs_locked()
            return
        if state == "cooldown" and isinstance(saved, dict) and isinstance(saved.get("cooldown_until"), int):
            machine.state = "cooldown"
            machine.control_owner = None
            machine.session = None
            machine.stop = None
            machine.elapsed_ms = 0
            machine.cooldown_until = int(saved["cooldown_until"])
            machine.queue.clear()
            self._clear_outputs_locked()
            if machine.now >= machine.cooldown_until:
                self.queue.submit("timer.cooldown_end", ts=machine.now)
                self._drain_locked()
                self._flush_locked()
            return
        if state == "active" or recovered > 0:
            self.queue.submit("stop.system", ts=now)
            self._drain_locked()
            self._flush_locked()
