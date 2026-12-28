"""M3 本地 SQLite 持久化：v1 计划表 + 预留云同步表。"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Sequence


class _RollbackConnection(sqlite3.Connection):
    """A failed statement must not leave the shared connection inside a transaction."""

    def _rollback_quietly(self) -> None:
        try:
            self.rollback()
        except Exception:  # noqa: BLE001
            pass

    def execute(self, sql: str, parameters: Any = (), /):  # type: ignore[override]
        try:
            return super().execute(sql, parameters)
        except Exception:
            self._rollback_quietly()
            raise

    def executemany(self, sql: str, parameters: Any, /):  # type: ignore[override]
        try:
            return super().executemany(sql, parameters)
        except Exception:
            self._rollback_quietly()
            raise

    def commit(self) -> None:
        try:
            super().commit()
        except Exception:
            self._rollback_quietly()
            raise


class AppStore:
    """线程安全的本地库；实现 SessionMachine 的 Store 端口。"""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(
            self.path,
            check_same_thread=False,
            factory=_RollbackConnection,
        )
        self.conn.row_factory = sqlite3.Row
        self._current_session: str | None = None
        self._create_schema()

    def _create_schema(self) -> None:
        with self._lock:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS personas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    persona_id TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    persona_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    session_key TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id INTEGER NOT NULL,
                    message_id TEXT NOT NULL UNIQUE,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    at_ms INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS device_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    kinds_json TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    started_at INTEGER NOT NULL,
                    ended_at INTEGER,
                    cap_ms INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    stop_reason TEXT
                );
                CREATE TABLE IF NOT EXISTS session_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at_ms INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at_ms INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    detail TEXT
                );
                CREATE TABLE IF NOT EXISTS device_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at_ms INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    device_id TEXT,
                    device_name TEXT,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS turn_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at_ms INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL DEFAULT 'note',
                    text TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    source TEXT NOT NULL DEFAULT 'user'
                );
                -- 以下三张为未来章节预留，v1 不启用云端逻辑。
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL,
                    display_name TEXT,
                    sync_version INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS session_metrics (
                    id TEXT PRIMARY KEY,
                    session_id TEXT,
                    metrics_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    sync_version INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS sync_outbox (
                    id TEXT PRIMARY KEY,
                    entity TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    op TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    version INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            cols = {row["name"] for row in self.conn.execute("PRAGMA table_info(conversations)").fetchall()}
            if "session_key" not in cols:
                self.conn.execute(
                    "ALTER TABLE conversations ADD COLUMN session_key TEXT NOT NULL DEFAULT ''"
                )
            self.conn.commit()

    # ---------------------------------------------------------------- 初始化默认
    def ensure_defaults(self, now_ms: int) -> None:
        with self._lock:
            defaults = {
                "age_confirmed": False,
                "brain.provider": "auto",
                "model.enabled": False,
                "model.base_url": "",
                "model.name": "",
                "model.api_key": "",
                "theme": "night",
                "portrait": "placeholder",
            "dev_mode": False,
            "screen.enabled": False,
            "screen.vision_provider": "dsh",
            "screen.vision_url": "",
                "screen.vision_model": "",
                "screen.cloud_consent": False,
                "screen.auto_summary": True,
                "screen.proactive": True,
                "safe_caps": {
                    "max_level": 20,
                    "max_command_ms": 3000,
                    "min_interval_ms": 700,
                    "session_cap_ms": 1200000,
                    "watchdog_ms": 2000,
                    "cooldown_ms": 0,
                },
            }
            for key, value in defaults.items():
                row = self.conn.execute("SELECT 1 FROM settings WHERE key=?", (key,)).fetchone()
                if row is None:
                    self.conn.execute(
                        "INSERT INTO settings(key, value_json) VALUES (?, ?)",
                        (key, json.dumps(value, ensure_ascii=False)),
                    )
            # 旧版本的屏幕内容审核配置已废弃，启动时清理，避免继续通过设置接口暴露。
            self.conn.execute(
                "DELETE FROM settings WHERE key IN (?, ?, ?, ?)",
                ("screen.skip_guard", "screen.guard_url", "screen.guard_model", "screen.guard_api_key_enc"),
            )
            persona = self.conn.execute("SELECT 1 FROM personas LIMIT 1").fetchone()
            if persona is None:
                card = {
                    "persona_id": "builtin:default",
                    "display_name": "大肥鱼",
                    "source": "builtin",
                    "expressions": ["neutral", "soft", "tsun", "concerned"],
                    "greeting": "……连上了？行吧。先把设备接好，让我看看状态。",
                    "card_status": "M5 内置完整人设卡；SurfCore 可用时可按设置优先读取",
                }
                self.conn.execute(
                    "INSERT INTO personas(persona_id, name, data_json, updated_at) VALUES (?, ?, ?, ?)",
                    ("builtin:default", "大肥鱼", json.dumps(card, ensure_ascii=False), int(now_ms)),
                )
            conv = self.conn.execute("SELECT id FROM conversations ORDER BY id LIMIT 1").fetchone()
            if conv is None:
                self.conn.execute(
                    "INSERT INTO conversations(persona_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    ("builtin:default", "与 大肥鱼 的对话", int(now_ms), int(now_ms)),
                )
            profile = self.conn.execute("SELECT 1 FROM device_profiles LIMIT 1").fetchone()
            if profile is None:
                self.conn.execute(
                    "INSERT INTO device_profiles(profile_id, name, kinds_json, data_json, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (
                        "mock-1",
                        "Mock 按摩器",
                        json.dumps(["vibration", "suction"], ensure_ascii=False),
                        json.dumps({"battery": 82, "mock": True}, ensure_ascii=False),
                        int(now_ms),
                    ),
                )
            self.conn.commit()

    def recover_interrupted(self, now_ms: int) -> int:
        """把上次进程异常遗留的 active 会话行收尾，并返回处理的行数。

        真正的停止审计与 session_events 由 App 构造时经状态机补记；
        这里只做数据库层面的收口，不代替状态机。
        """
        with self._lock:
            rows = self.conn.execute("SELECT id FROM sessions WHERE status='active'").fetchall()
            if not rows:
                return 0
            self.conn.execute(
                "UPDATE sessions SET status='ended', stop_reason=COALESCE(stop_reason,'system'), "
                "ended_at=COALESCE(ended_at, ?) WHERE status='active'",
                (int(now_ms),),
            )
            self.conn.commit()
            return len(rows)

    # ---------------------------------------------------------------- Store 端口
    def record_transition(
        self,
        at_ms: int,
        event_type: str,
        payload: dict[str, Any],
        audits: Sequence[tuple[str, int]] = (),
    ) -> None:
        with self._lock:
            try:
                self.conn.execute("BEGIN")
                self.conn.execute(
                    "INSERT INTO session_events(at_ms, event_type, payload_json) VALUES (?, ?, ?)",
                    (int(at_ms), event_type, json.dumps(payload, ensure_ascii=False, sort_keys=True)),
                )
                for reason, audit_at in audits:
                    self.conn.execute(
                        "INSERT INTO audit_log(at_ms, reason) VALUES (?, ?)",
                        (int(audit_at), reason),
                    )
                state = payload.get("state")
                session = payload.get("session")
                if state == "active" and isinstance(session, dict):
                    sid = session.get("id")
                    if sid:
                        sid = str(sid)
                        row = self.conn.execute(
                            "SELECT status FROM sessions WHERE id=?", (sid,)
                        ).fetchone()
                        if row is None:
                            self.conn.execute(
                                "INSERT INTO sessions(id, started_at, cap_ms, status) VALUES (?, ?, ?, 'active')",
                                (sid, int(session.get("started_at", at_ms)), int(session.get("cap_ms", 1))),
                            )
                            self._current_session = sid
                        elif row["status"] == "active":
                            self._current_session = sid
                elif self._current_session and state in ("stopped", "connected", "idle"):
                    stop = payload.get("stop") or {}
                    self.conn.execute(
                        "UPDATE sessions SET ended_at=COALESCE(ended_at, ?), status='ended', stop_reason=COALESCE(stop_reason, ?) WHERE id=?",
                        (int(at_ms), stop.get("reason"), self._current_session),
                    )
                    self._current_session = None
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    # ---------------------------------------------------------------- 设置
    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self.conn.execute("SELECT value_json FROM settings WHERE key=?", (key,)).fetchone()
            if row is None:
                return default
            try:
                return json.loads(row["value_json"])
            except json.JSONDecodeError:
                return default

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO settings(key, value_json) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            self.conn.commit()

    def delete_setting(self, key: str) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM settings WHERE key=?", (key,))
            self.conn.commit()

    def set_settings(self, updates: dict[str, Any], deletes: set[str] | None = None) -> None:
        """一次事务写入全部设置，任一语句失败都会整体回滚。"""
        with self._lock:
            try:
                for key, value in updates.items():
                    self.conn.execute(
                        "INSERT INTO settings(key, value_json) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                        (key, json.dumps(value, ensure_ascii=False)),
                    )
                for key in deletes or ():
                    self.conn.execute("DELETE FROM settings WHERE key=?", (key,))
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def all_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self.conn.execute("SELECT key, value_json FROM settings ORDER BY key").fetchall()
            out: dict[str, Any] = {}
            for row in rows:
                try:
                    out[row["key"]] = json.loads(row["value_json"])
                except json.JSONDecodeError:
                    out[row["key"]] = row["value_json"]
            return out

    # ---------------------------------------------------------------- 人设 / 对话 / 消息
    def list_personas(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute("SELECT persona_id, name, data_json, updated_at FROM personas ORDER BY id").fetchall()
            return [
                {
                    "persona_id": row["persona_id"],
                    "name": row["name"],
                    "updated_at": row["updated_at"],
                    **json.loads(row["data_json"]),
                }
                for row in rows
            ]

    def current_persona(self) -> dict[str, Any]:
        personas = self.list_personas()
        return personas[0] if personas else {"display_name": "大肥鱼", "expressions": []}

    def conversation_id(self) -> int:
        with self._lock:
            row = self.conn.execute("SELECT id FROM conversations ORDER BY id LIMIT 1").fetchone()
            if row is not None:
                return int(row["id"])
            cur = self.conn.execute(
                "INSERT INTO conversations(persona_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                ("builtin:default", "与 大肥鱼 的对话", 0, 0),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def _conversation_payload(self, row: sqlite3.Row) -> dict[str, Any]:
        preview = row["preview"] if "preview" in row.keys() else None
        return {
            "id": int(row["id"]),
            "title": str(row["title"]),
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
            "session_key": str(row["session_key"] or ""),
            "message_count": int(row["message_count"] if "message_count" in row.keys() else 0),
            "preview": (str(preview)[:60] if preview else ""),
        }

    def list_conversations(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT c.id, c.title, c.created_at, c.updated_at, c.session_key,"
                " (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id) AS message_count,"
                " (SELECT m.text FROM messages m WHERE m.conversation_id=c.id ORDER BY m.id DESC LIMIT 1) AS preview"
                " FROM conversations c ORDER BY c.updated_at DESC, c.id DESC"
            ).fetchall()
            return [self._conversation_payload(row) for row in rows]

    def get_conversation(self, conversation_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT c.id, c.title, c.created_at, c.updated_at, c.session_key,"
                " (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id) AS message_count,"
                " (SELECT m.text FROM messages m WHERE m.conversation_id=c.id ORDER BY m.id DESC LIMIT 1) AS preview"
                " FROM conversations c WHERE c.id=?",
                (int(conversation_id),),
            ).fetchone()
            return self._conversation_payload(row) if row is not None else None

    def create_conversation(self, title: str = "新会话", now_ms: int | None = None) -> dict[str, Any]:
        at = int(time.time() * 1000) if now_ms is None else int(now_ms)
        clean_title = " ".join(str(title or "新会话").split())[:40] or "新会话"
        with self._lock:
            persona = self.current_persona()
            persona_id = str(persona.get("persona_id") or "builtin:default")
            cur = self.conn.execute(
                "INSERT INTO conversations(persona_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (persona_id, clean_title, at, at),
            )
            conv_id = int(cur.lastrowid)
            self.conn.execute(
                "UPDATE conversations SET session_key=? WHERE id=?",
                (f"conv-{conv_id}", conv_id),
            )
            self.conn.commit()
            return self.get_conversation(conv_id) or {"id": conv_id, "title": clean_title}

    def rename_conversation(self, conversation_id: int, title: str) -> bool:
        clean_title = " ".join(str(title or "").split())[:40]
        if not clean_title:
            return False
        with self._lock:
            cur = self.conn.execute(
                "UPDATE conversations SET title=? WHERE id=?",
                (clean_title, int(conversation_id)),
            )
            self.conn.commit()
            return bool(cur.rowcount)

    def clear_conversation(self, conversation_id: int) -> int:
        with self._lock:
            if self.get_conversation(conversation_id) is None:
                raise KeyError(conversation_id)
            cur = self.conn.execute(
                "DELETE FROM messages WHERE conversation_id=?",
                (int(conversation_id),),
            )
            self.conn.commit()
            return int(cur.rowcount or 0)

    def delete_conversation(self, conversation_id: int, now_ms: int | None = None) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT id, session_key FROM conversations WHERE id=?",
                (int(conversation_id),),
            ).fetchone()
            if row is None:
                return None
            session_key = str(row["session_key"] or "")
            self.conn.execute("DELETE FROM messages WHERE conversation_id=?", (int(row["id"]),))
            self.conn.execute("DELETE FROM conversations WHERE id=?", (int(row["id"]),))
            self.conn.commit()
            remaining = int(self.conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0])
            replacement = None
            if remaining == 0:
                replacement = self.create_conversation("新会话", now_ms)
            return {
                "deleted_id": int(row["id"]),
                "session_key": session_key,
                "replacement": replacement,
            }

    def session_key_for(self, conversation_id: int) -> str:
        with self._lock:
            row = self.conn.execute(
                "SELECT session_key FROM conversations WHERE id=?",
                (int(conversation_id),),
            ).fetchone()
            if row is None:
                raise KeyError(conversation_id)
            return str(row["session_key"] or "")

    def conversation_by_session_key(self, session_key: str) -> int | None:
        with self._lock:
            key = str(session_key or "")
            if key:
                row = self.conn.execute(
                    "SELECT id FROM conversations WHERE session_key=? ORDER BY id LIMIT 1",
                    (key,),
                ).fetchone()
                if row is not None:
                    return int(row["id"])
            row = self.conn.execute("SELECT id FROM conversations ORDER BY id LIMIT 1").fetchone()
            return int(row["id"]) if row is not None else None

    def add_message(
        self,
        message_id: str,
        role: str,
        text: str,
        at_ms: int,
        conversation_id: int | None = None,
    ) -> None:
        conv = int(conversation_id) if conversation_id is not None else self.conversation_id()
        with self._lock:
            row = self.conn.execute("SELECT title FROM conversations WHERE id=?", (conv,)).fetchone()
            if row is None:
                raise KeyError(conv)
            self.conn.execute(
                "INSERT INTO messages(conversation_id, message_id, role, text, at_ms) VALUES (?, ?, ?, ?, ?)",
                (conv, message_id, role, text, int(at_ms)),
            )
            self.conn.execute(
                "UPDATE conversations SET updated_at=? WHERE id=?",
                (int(at_ms), conv),
            )
            current_title = str(row["title"])
            is_default_title = current_title in ("新会话", "新对话") or (
                current_title.startswith("与 ") and current_title.endswith(" 的对话")
            )
            if role == "user" and is_default_title:
                clean = " ".join(str(text or "").split())[:24]
                if clean:
                    self.conn.execute(
                        "UPDATE conversations SET title=? WHERE id=?",
                        (clean, conv),
                    )
            self.conn.commit()

    def update_message_text(self, message_id: str, text: str) -> bool:
        """把一条已保存消息的文本改成实际显示的部分（连续通话硬打断时使用）。"""
        with self._lock:
            cur = self.conn.execute(
                "UPDATE messages SET text=? WHERE message_id=?",
                (str(text or ""), str(message_id)),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def recent_messages(self, limit: int = 50, conversation_id: int | None = None) -> list[dict[str, Any]]:
        conv = int(conversation_id) if conversation_id is not None else self.conversation_id()
        safe_limit = max(1, min(int(limit), 500))
        with self._lock:
            rows = self.conn.execute(
                "SELECT message_id, role, text, at_ms FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?",
                (conv, safe_limit),
            ).fetchall()
            rows = list(reversed(rows))
            return [
                {
                    "message_id": row["message_id"],
                    "conversation_id": conv,
                    "role": row["role"],
                    "text": row["text"],
                    "final": True,
                    "at": row["at_ms"],
                }
                for row in rows
            ]

    def conversation_messages(self, conversation_id: int | None = None) -> list[dict[str, Any]]:
        """按时间顺序返回指定分支的全部消息（不受 recent_messages 的 500 条上限影响）。"""
        conv = int(conversation_id) if conversation_id is not None else self.conversation_id()
        with self._lock:
            rows = self.conn.execute(
                "SELECT message_id, role, text, at_ms FROM messages WHERE conversation_id=? ORDER BY id ASC",
                (conv,),
            ).fetchall()
            return [
                {
                    "message_id": row["message_id"],
                    "conversation_id": conv,
                    "role": row["role"],
                    "text": row["text"],
                    "final": True,
                    "at": row["at_ms"],
                }
                for row in rows
            ]

    def clear_messages(self) -> int:
        """删除全部历史消息；人设、设置、记忆与设备状态不受影响。"""
        with self._lock:
            cur = self.conn.execute("DELETE FROM messages")
            self.conn.commit()
            return int(cur.rowcount or 0)

    # ---------------------------------------------------------------- 本地轻量记忆（SurfCore 不可用时的兜底）
    def list_memories(self, limit: int = 100) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, kind, text, created_at, updated_at, source FROM memories ORDER BY id DESC LIMIT ?",
                (safe_limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def add_memory(self, text: str, kind: str, now_ms: int) -> dict[str, Any]:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO memories(kind, text, created_at, updated_at, source) VALUES (?, ?, ?, ?, 'user')",
                (kind, text, int(now_ms), int(now_ms)),
            )
            self.conn.commit()
            return {
                "id": int(cur.lastrowid),
                "kind": kind,
                "text": text,
                "created_at": int(now_ms),
                "updated_at": int(now_ms),
                "source": "user",
            }

    def delete_memory(self, memory_id: int) -> bool:
        with self._lock:
            cur = self.conn.execute("DELETE FROM memories WHERE id=?", (int(memory_id),))
            self.conn.commit()
            return cur.rowcount > 0

    def update_memory(self, memory_id: int, text: str, kind: str, now_ms: int) -> dict[str, Any] | None:
        with self._lock:
            cur = self.conn.execute(
                "UPDATE memories SET text=?, kind=?, updated_at=? WHERE id=?",
                (text, kind, int(now_ms), int(memory_id)),
            )
            if cur.rowcount <= 0:
                self.conn.rollback()
                return None
            self.conn.commit()
            row = self.conn.execute(
                "SELECT id, kind, text, created_at, updated_at, source FROM memories WHERE id=?",
                (int(memory_id),),
            ).fetchone()
            return dict(row) if row else None

    # ---------------------------------------------------------------- 调试查询
    def add_device_event(
        self,
        at_ms: int,
        source: str,
        kind: str,
        payload: dict[str, Any] | None = None,
        *,
        device_id: str | None = None,
        device_name: str | None = None,
    ) -> int:
        """记录真实或模拟的设备连接/开始/停止事件，供界面和模型回看。"""
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO device_events(at_ms, source, kind, device_id, device_name, payload_json)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    int(at_ms),
                    str(source),
                    str(kind),
                    device_id,
                    device_name,
                    json.dumps(payload or {}, ensure_ascii=False),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def device_events(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, at_ms, source, kind, device_id, device_name, payload_json"
                " FROM device_events ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 500)),),
            ).fetchall()
            rows = list(reversed(rows))
            return [
                {
                    "id": row["id"],
                    "at_ms": row["at_ms"],
                    "source": row["source"],
                    "kind": row["kind"],
                    "device_id": row["device_id"],
                    "device_name": row["device_name"],
                    "payload": json.loads(row["payload_json"]),
                }
                for row in rows
            ]

    def session_events(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, at_ms, event_type, payload_json FROM session_events ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 500)),),
            ).fetchall()
            rows = list(reversed(rows))
            return [
                {
                    "id": row["id"],
                    "at_ms": row["at_ms"],
                    "event_type": row["event_type"],
                    "payload": json.loads(row["payload_json"]),
                }
                for row in rows
            ]

    def add_turn_decision(self, at_ms: int, payload: dict[str, Any]) -> int:
        """记录一轮模型输出与设备实际响应的对照，便于排查控制问题。"""
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO turn_decisions(at_ms, payload_json) VALUES (?, ?)",
                (int(at_ms), json.dumps(payload or {}, ensure_ascii=False)),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def turn_decisions(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, at_ms, payload_json FROM turn_decisions ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 500)),),
            ).fetchall()
            rows = list(reversed(rows))
            return [
                {
                    "id": row["id"],
                    "at_ms": row["at_ms"],
                    "payload": json.loads(row["payload_json"]),
                }
                for row in rows
            ]

    def audit_entries(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, at_ms, reason, detail FROM audit_log ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 500)),),
            ).fetchall()
            rows = list(reversed(rows))
            return [dict(row) for row in rows]

    def device_profiles(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute("SELECT profile_id, name, kinds_json, data_json FROM device_profiles ORDER BY id").fetchall()
            return [
                {
                    "profile_id": row["profile_id"],
                    "name": row["name"],
                    "kinds": json.loads(row["kinds_json"]),
                    "data": json.loads(row["data_json"]),
                }
                for row in rows
            ]

    def close(self) -> None:
        with self._lock:
            self.conn.close()
