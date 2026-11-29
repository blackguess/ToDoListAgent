"""执行会话：创建、追加交互、结束与查询。"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from todolistagent.core.tasks import TaskError
from todolistagent.util import from_db, new_id, now, to_db

SESSION_STATUSES = {"running", "completed", "failed", "aborted"}


class SessionError(TaskError):
    """会话操作错误。"""


@dataclass(slots=True)
class Session:
    id: str
    task_id: str
    title: str
    status: str
    started_at: datetime | None
    ended_at: datetime | None
    created_at: datetime | None
    message_count: int = 0


@dataclass(slots=True)
class SessionMessage:
    id: str
    session_id: str
    role: str
    content: str
    tool_name: str | None
    tool_payload: dict | None
    created_at: datetime | None


def _session_from_row(row: sqlite3.Row) -> Session:
    keys = row.keys()
    return Session(
        id=row["id"],
        task_id=row["task_id"],
        title=row["title"],
        status=row["status"],
        started_at=from_db(row["started_at"]),
        ended_at=from_db(row["ended_at"]),
        created_at=from_db(row["created_at"]),
        message_count=row["message_count"] if "message_count" in keys else 0,
    )


class SessionService:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def create(self, task_id: str, *, title: str | None = None) -> Session:
        task = self.conn.execute(
            "SELECT id, title FROM tasks WHERE id = ? AND deleted_at IS NULL", (task_id,)
        ).fetchone()
        if task is None:
            raise SessionError(f"找不到任务：{task_id}")
        session_id = new_id("ses")
        timestamp = to_db(now())
        session_title = (title or f"执行：{task['title']}")[:120]
        self.conn.execute(
            "INSERT INTO sessions("
            " id, task_id, title, status, started_at, ended_at, created_at"
            ") VALUES (?, ?, ?, 'running', ?, NULL, ?)",
            (session_id, task_id, session_title, timestamp, timestamp),
        )
        self.conn.commit()
        return self.get(session_id)

    def get(self, session_ref: str) -> Session:
        reference = (session_ref or "").strip()
        if not reference:
            raise SessionError("会话 ID 不能为空")
        row = self.conn.execute(
            "SELECT *, 0 AS message_count FROM sessions WHERE id = ?", (reference,)
        ).fetchone()
        if row is None:
            rows = self.conn.execute(
                "SELECT *, 0 AS message_count FROM sessions WHERE id LIKE ? LIMIT 2",
                (reference + "%",),
            ).fetchall()
            if len(rows) > 1:
                raise SessionError(f"会话 ID 前缀 {reference!r} 不唯一，请多输入几位")
            if not rows:
                raise SessionError(f"找不到会话：{reference}")
            row = rows[0]
        return _session_from_row(row)

    def list_for_task(self, task_id: str) -> list[Session]:
        rows = self.conn.execute(
            "SELECT s.*,"
            " (SELECT COUNT(*) FROM session_messages m WHERE m.session_id = s.id)"
            " AS message_count"
            " FROM sessions s WHERE s.task_id = ? ORDER BY s.created_at DESC",
            (task_id,),
        ).fetchall()
        return [_session_from_row(row) for row in rows]

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        tool_name: str | None = None,
        tool_payload: dict | None = None,
    ) -> SessionMessage:
        session = self.get(session_id)
        if session.status != "running":
            raise SessionError(f"会话已结束（{session.status}），不能再追加消息")
        if role not in {"system", "user", "assistant", "tool"}:
            raise SessionError(f"未知消息角色：{role}")
        message_id = new_id("smsg")
        timestamp = to_db(now())
        self.conn.execute(
            "INSERT INTO session_messages("
            " id, session_id, role, content, tool_name, tool_payload, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                message_id,
                session.id,
                role,
                content,
                tool_name,
                json.dumps(tool_payload, ensure_ascii=False) if tool_payload else None,
                timestamp,
            ),
        )
        self.conn.commit()
        return SessionMessage(
            id=message_id,
            session_id=session.id,
            role=role,
            content=content,
            tool_name=tool_name,
            tool_payload=tool_payload,
            created_at=from_db(timestamp),
        )

    def messages(self, session_id: str) -> list[SessionMessage]:
        rows = self.conn.execute(
            "SELECT * FROM session_messages WHERE session_id = ? ORDER BY created_at, rowid",
            (session_id,),
        ).fetchall()
        return [
            SessionMessage(
                id=row["id"],
                session_id=row["session_id"],
                role=row["role"],
                content=row["content"],
                tool_name=row["tool_name"],
                tool_payload=json.loads(row["tool_payload"]) if row["tool_payload"] else None,
                created_at=from_db(row["created_at"]),
            )
            for row in rows
        ]

    def end(self, session_id: str, *, status: str = "completed") -> Session:
        if status not in SESSION_STATUSES - {"running"}:
            raise SessionError(f"未知的会话结束状态：{status}")
        session = self.get(session_id)
        if session.status != "running":
            return session
        timestamp = to_db(now())
        self.conn.execute(
            "UPDATE sessions SET status = ?, ended_at = ? WHERE id = ?",
            (status, timestamp, session.id),
        )
        self.conn.commit()
        return self.get(session.id)
