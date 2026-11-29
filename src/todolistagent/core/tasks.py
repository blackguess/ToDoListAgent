"""任务服务：创建、更新、状态流转、软删除与事件留痕。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from todolistagent.core.events import list_events, record_event
from todolistagent.core.models import (
    STATUS_LABELS,
    Priority,
    Status,
    Task,
    can_transition,
)
from todolistagent.util import new_id, now, to_db

_EDITABLE_FIELDS = {"title", "description", "priority", "due_at", "assignee", "tags"}


class TaskError(Exception):
    """任务操作错误。"""


class TaskNotFound(TaskError):
    """任务不存在或已删除。"""


class InvalidTransition(TaskError):
    """不允许的状态流转。"""


class TaskService:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    # ------------------------------------------------------------------ 创建

    def create(
        self,
        title: str,
        *,
        description: str = "",
        priority: Priority | str | None = None,
        due_at: datetime | None = None,
        assignee: str | None = None,
        tags: Iterable[str] = (),
        created_by: str = "user",
    ) -> Task:
        title = (title or "").strip()
        if not title:
            raise TaskError("任务标题不能为空")
        priority_value = Priority(priority) if priority is not None else None
        tag_list = list(dict.fromkeys(tag.strip() for tag in tags if tag and tag.strip()))
        task_id = new_id("tsk")
        timestamp = to_db(now())
        self.conn.execute(
            "INSERT INTO tasks("
            " id, title, description, status, priority, due_at, assignee, tags,"
            " revision, created_by, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)",
            (
                task_id,
                title,
                (description or "").strip(),
                Status.INBOX.value,
                priority_value.value if priority_value else None,
                to_db(due_at),
                (assignee or "").strip() or None,
                json.dumps(tag_list, ensure_ascii=False),
                created_by,
                timestamp,
                timestamp,
            ),
        )
        record_event(
            self.conn,
            task_id,
            "task.created",
            {
                "title": title,
                "priority": priority_value.value if priority_value else None,
                "due_at": to_db(due_at),
                "assignee": (assignee or "").strip() or None,
                "tags": tag_list,
            },
            actor=created_by,
        )
        self.conn.commit()
        return self.get(task_id)

    # ------------------------------------------------------------------ 查询

    def get(self, task_id: str, *, include_deleted: bool = False) -> Task:
        row = self.conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFound(f"找不到任务：{task_id}")
        task = Task.from_row(row)
        if task.is_deleted and not include_deleted:
            raise TaskNotFound(f"任务已删除：{task_id}")
        return task

    def resolve(self, task_ref: str, *, include_deleted: bool = False) -> Task:
        """按完整 ID 或唯一前缀查找任务。"""
        task_ref = (task_ref or "").strip()
        if not task_ref:
            raise TaskError("任务 ID 不能为空")
        row = self.conn.execute("SELECT * FROM tasks WHERE id = ?", (task_ref,)).fetchone()
        if row is None:
            rows = self.conn.execute(
                "SELECT * FROM tasks WHERE id LIKE ? LIMIT 2", (task_ref + "%",)
            ).fetchall()
            if len(rows) > 1:
                raise TaskError(f"ID 前缀 {task_ref!r} 不唯一，请多输入几位")
            if not rows:
                raise TaskNotFound(f"找不到任务：{task_ref}")
            row = rows[0]
        task = Task.from_row(row)
        if task.is_deleted and not include_deleted:
            raise TaskNotFound(f"任务已删除：{task_ref}")
        return task

    def list(
        self,
        *,
        statuses: Iterable[Status | str] | None = None,
        include_deleted: bool = False,
        limit: int | None = None,
    ) -> list[Task]:
        sql = ["SELECT * FROM tasks WHERE 1 = 1"]
        params: list[Any] = []
        if not include_deleted:
            sql.append("AND deleted_at IS NULL")
        if statuses:
            values = [Status(status).value for status in statuses]
            placeholders = ", ".join("?" for _ in values)
            sql.append(f"AND status IN ({placeholders})")
            params.extend(values)
        sql.append(
            "ORDER BY CASE status"
            " WHEN 'doing' THEN 0 WHEN 'todo' THEN 1 WHEN 'inbox' THEN 2"
            " WHEN 'done' THEN 3 ELSE 4 END,"
            " due_at IS NULL, due_at, created_at DESC"
        )
        if limit is not None:
            sql.append("LIMIT ?")
            params.append(limit)
        rows = self.conn.execute(" ".join(sql), params).fetchall()
        return [Task.from_row(row) for row in rows]

    def events(self, task_id: str) -> list[dict]:
        task = self.get(task_id, include_deleted=True)
        return list_events(self.conn, task.id)

    def locked_fields(self, task_id: str) -> set[str]:
        rows = self.conn.execute(
            "SELECT field FROM task_field_locks WHERE task_id = ?", (task_id,)
        ).fetchall()
        return {row["field"] for row in rows}

    def link_source(
        self,
        task_id: str,
        conversation_id: str,
        *,
        role: str = "primary",
        evidence_message_id: str | None = None,
        confidence: float | None = None,
    ) -> None:
        """把任务关联到来源会话；同一任务与会话只保留一条关联。"""
        task = self.get(task_id, include_deleted=True)
        conversation = self.conn.execute(
            "SELECT id FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        if conversation is None:
            raise TaskError(f"找不到会话：{conversation_id}")
        if evidence_message_id:
            message = self.conn.execute(
                "SELECT id FROM messages WHERE id = ? AND conversation_id = ?",
                (evidence_message_id, conversation_id),
            ).fetchone()
            if message is None:
                evidence_message_id = None
        self.conn.execute(
            "INSERT OR REPLACE INTO task_sources("
            " task_id, conversation_id, role, evidence_message_id, confidence, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?)",
            (
                task.id,
                conversation_id,
                role,
                evidence_message_id,
                confidence,
                to_db(now()),
            ),
        )
        self.conn.commit()

    def sources_for(self, task_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT s.conversation_id, s.role, s.evidence_message_id, s.confidence,"
            " c.title, ch.kind"
            " FROM task_sources s"
            " JOIN conversations c ON c.id = s.conversation_id"
            " JOIN channels ch ON ch.id = c.channel_id"
            " WHERE s.task_id = ? ORDER BY s.created_at",
            (task_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------ 更新

    def update(
        self,
        task_id: str,
        changes: dict[str, Any],
        *,
        actor: str = "user",
    ) -> Task:
        if not changes:
            return self.get(task_id)
        task = self.get(task_id)
        locked = self.locked_fields(task.id)
        applied: dict[str, dict[str, Any]] = {}
        updates: dict[str, Any] = {}

        for field, raw_value in changes.items():
            if field not in _EDITABLE_FIELDS:
                raise TaskError(f"不支持修改的字段：{field}")
            if actor != "user" and field in locked:
                continue
            new_value = self._normalize(field, raw_value)
            current_value = getattr(task, field)
            if self._same(field, current_value, new_value):
                continue
            updates[field] = new_value
            applied[field] = {
                "old": self._serialize(field, current_value),
                "new": self._serialize(field, new_value),
            }

        if not updates:
            return task

        assignments = []
        params: list[Any] = []
        for field, value in updates.items():
            assignments.append(f"{field} = ?")
            params.append(self._to_db_value(field, value))
        assignments.append("revision = revision + 1")
        assignments.append("updated_at = ?")
        params.append(to_db(now()))
        params.append(task.id)

        self.conn.execute(f"UPDATE tasks SET {', '.join(assignments)} WHERE id = ?", params)
        if actor == "user":
            timestamp = to_db(now())
            for field in applied:
                self.conn.execute(
                    "INSERT OR REPLACE INTO task_field_locks(task_id, field, locked_by, locked_at)"
                    " VALUES (?, ?, 'user', ?)",
                    (task.id, field, timestamp),
                )
        record_event(self.conn, task.id, "task.updated", {"changes": applied}, actor=actor)
        self.conn.commit()
        return self.get(task.id)

    def set_status(self, task_id: str, status: Status | str, *, actor: str = "user") -> Task:
        task = self.get(task_id)
        target = Status(status)
        if target == task.status:
            return task
        if not can_transition(task.status, target):
            raise InvalidTransition(
                f"不能从「{STATUS_LABELS[task.status]}」流转到「{STATUS_LABELS[target]}」"
            )
        self.conn.execute(
            "UPDATE tasks SET status = ?, revision = revision + 1, updated_at = ? WHERE id = ?",
            (target.value, to_db(now()), task.id),
        )
        record_event(
            self.conn,
            task.id,
            "task.status_changed",
            {"from": task.status.value, "to": target.value},
            actor=actor,
        )
        self.conn.commit()
        return self.get(task.id)

    def delete(self, task_id: str, *, actor: str = "user") -> None:
        task = self.get(task_id, include_deleted=True)
        if task.is_deleted:
            return
        timestamp = to_db(now())
        self.conn.execute(
            "UPDATE tasks SET deleted_at = ?, updated_at = ?, revision = revision + 1 WHERE id = ?",
            (timestamp, timestamp, task.id),
        )
        record_event(self.conn, task.id, "task.deleted", {"title": task.title}, actor=actor)
        self.conn.commit()

    def restore(self, task_id: str, *, actor: str = "user") -> Task:
        task = self.get(task_id, include_deleted=True)
        if not task.is_deleted:
            return task
        self.conn.execute(
            "UPDATE tasks SET deleted_at = NULL, updated_at = ?, revision = revision + 1"
            " WHERE id = ?",
            (to_db(now()), task.id),
        )
        record_event(self.conn, task.id, "task.restored", {"title": task.title}, actor=actor)
        self.conn.commit()
        return self.get(task.id)

    # ------------------------------------------------------------------ 内部

    @staticmethod
    def _normalize(field: str, value: Any) -> Any:
        if field == "title":
            title = (value or "").strip()
            if not title:
                raise TaskError("任务标题不能为空")
            return title
        if field == "description":
            return (value or "").strip()
        if field == "priority":
            if value in (None, ""):
                return None
            return Priority(value)
        if field == "due_at":
            if value in (None, ""):
                return None
            if isinstance(value, datetime):
                return value
            raise TaskError("due_at 需要 datetime 或 None")
        if field == "assignee":
            return (value or "").strip() or None
        if field == "tags":
            if isinstance(value, str):
                value = [value]
            return list(dict.fromkeys(tag.strip() for tag in (value or []) if tag and tag.strip()))
        raise TaskError(f"不支持修改的字段：{field}")

    @staticmethod
    def _same(field: str, left: Any, right: Any) -> bool:
        if field == "due_at":
            return to_db(left) == to_db(right)
        if field == "priority":
            left = left.value if isinstance(left, Priority) else left
            right = right.value if isinstance(right, Priority) else right
        return left == right

    @staticmethod
    def _serialize(field: str, value: Any) -> Any:
        if field == "due_at":
            return to_db(value)
        if isinstance(value, (Priority, Status)):
            return value.value
        return value

    @staticmethod
    def _to_db_value(field: str, value: Any) -> Any:
        if field == "due_at":
            return to_db(value)
        if field == "priority":
            return value.value if isinstance(value, Priority) else value
        if field == "tags":
            return json.dumps(value, ensure_ascii=False)
        return value
