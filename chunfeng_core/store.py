"""M2 的最小 SQLite 持久化：会话状态变更与停止审计。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Protocol, Sequence


class Store(Protocol):
    """SessionMachine 的持久化端口；只依赖这一个方法，便于替换实现。"""

    def record_transition(
        self,
        at_ms: int,
        event_type: str,
        payload: dict[str, Any],
        audits: Sequence[tuple[str, int]],
    ) -> None: ...


class SqliteStore:
    """只建 M2 用到的两张表；其余表在后续阶段按契约再建。"""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            """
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
            """
        )
        self.conn.commit()

    def record_session_event(self, at_ms: int, event_type: str, payload: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT INTO session_events(at_ms, event_type, payload_json) VALUES (?, ?, ?)",
            (int(at_ms), event_type, json.dumps(payload, ensure_ascii=False, sort_keys=True)),
        )
        self.conn.commit()

    def record_audit(self, reason: str, at_ms: int, detail: str | None = None) -> None:
        self.conn.execute(
            "INSERT INTO audit_log(at_ms, reason, detail) VALUES (?, ?, ?)",
            (int(at_ms), reason, detail),
        )
        self.conn.commit()

    def record_transition(
        self,
        at_ms: int,
        event_type: str,
        payload: dict[str, Any],
        audits: Sequence[tuple[str, int]] = (),
    ) -> None:
        """一次状态变更 + 本次停止审计，同一个 SQLite 事务里提交或一起回滚。"""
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
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def session_events(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT id, at_ms, event_type, payload_json FROM session_events ORDER BY id"
        ).fetchall()
        return [
            {
                "id": row["id"],
                "at_ms": row["at_ms"],
                "event_type": row["event_type"],
                "payload": json.loads(row["payload_json"]),
            }
            for row in rows
        ]

    def audit_entries(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT id, at_ms, reason, detail FROM audit_log ORDER BY id"
        ).fetchall()
        return [dict(row) for row in rows]

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "SqliteStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
