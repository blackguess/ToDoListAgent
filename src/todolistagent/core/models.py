"""领域模型：任务、状态与状态机。"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from todolistagent.util import from_db


class Status(StrEnum):
    INBOX = "inbox"
    TODO = "todo"
    DOING = "doing"
    DONE = "done"
    DROPPED = "dropped"


STATUS_LABELS: dict[Status, str] = {
    Status.INBOX: "收件箱",
    Status.TODO: "待办",
    Status.DOING: "进行中",
    Status.DONE: "已完成",
    Status.DROPPED: "已放弃",
}


class Priority(StrEnum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


#: 允许的状态流转；未列出的组合会被拒绝。
TRANSITIONS: dict[Status, set[Status]] = {
    Status.INBOX: {Status.TODO, Status.DONE, Status.DROPPED},
    Status.TODO: {Status.DOING, Status.DONE, Status.DROPPED},
    Status.DOING: {Status.DONE, Status.TODO, Status.DROPPED},
    Status.DONE: {Status.TODO},
    Status.DROPPED: {Status.TODO, Status.INBOX},
}


def can_transition(current: Status, target: Status) -> bool:
    if current == target:
        return True
    return target in TRANSITIONS.get(current, set())


@dataclass(slots=True)
class Task:
    id: str
    title: str
    description: str = ""
    status: Status = Status.INBOX
    priority: Priority | None = None
    due_at: datetime | None = None
    assignee: str | None = None
    tags: list[str] = field(default_factory=list)
    revision: int = 1
    created_by: str = "user"
    created_at: datetime | None = None
    updated_at: datetime | None = None
    deleted_at: datetime | None = None

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Task:
        return cls(
            id=row["id"],
            title=row["title"],
            description=row["description"],
            status=Status(row["status"]),
            priority=Priority(row["priority"]) if row["priority"] else None,
            due_at=from_db(row["due_at"]),
            assignee=row["assignee"],
            tags=list(json.loads(row["tags"] or "[]")),
            revision=row["revision"],
            created_by=row["created_by"],
            created_at=from_db(row["created_at"]),
            updated_at=from_db(row["updated_at"]),
            deleted_at=from_db(row["deleted_at"]),
        )
