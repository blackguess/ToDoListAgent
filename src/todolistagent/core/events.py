"""任务事件日志。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from todolistagent.util import from_db, new_id, now, to_db


def record_event(
    conn: sqlite3.Connection,
    task_id: str,
    event_type: str,
    payload: dict | None = None,
    *,
    actor: str = "system",
    at: datetime | None = None,
) -> str:
    event_id = new_id("evt")
    conn.execute(
        "INSERT INTO task_events(id, task_id, type, actor, payload, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            event_id,
            task_id,
            event_type,
            actor,
            json.dumps(payload or {}, ensure_ascii=False),
            to_db(at or now()),
        ),
    )
    return event_id


def list_events(conn: sqlite3.Connection, task_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM task_events WHERE task_id = ? ORDER BY created_at, rowid",
        (task_id,),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "type": row["type"],
            "actor": row["actor"],
            "payload": json.loads(row["payload"] or "{}"),
            "created_at": from_db(row["created_at"]),
        }
        for row in rows
    ]
