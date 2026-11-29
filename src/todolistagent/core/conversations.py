"""会话与消息查询。"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from todolistagent.util import from_db

_SELECT = """
SELECT c.*, ch.kind AS channel_kind,
       (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count
FROM conversations c
JOIN channels ch ON ch.id = c.channel_id
"""


@dataclass(slots=True)
class Conversation:
    id: str
    channel_kind: str
    external_id: str
    title: str
    participants: list[str]
    message_count: int
    last_synced_at: datetime | None


class ConversationNotFound(LookupError):
    """会话不存在。"""


def _to_conversation(row: sqlite3.Row) -> Conversation:
    return Conversation(
        id=row["id"],
        channel_kind=row["channel_kind"],
        external_id=row["external_id"],
        title=row["title"],
        participants=list(json.loads(row["participants"] or "[]")),
        message_count=row["message_count"],
        last_synced_at=from_db(row["last_synced_at"]),
    )


def list_conversations(conn: sqlite3.Connection) -> list[Conversation]:
    rows = conn.execute(_SELECT + " ORDER BY c.last_synced_at DESC, c.created_at DESC").fetchall()
    return [_to_conversation(row) for row in rows]


def get_conversation(conn: sqlite3.Connection, conversation_ref: str) -> Conversation:
    reference = (conversation_ref or "").strip()
    if not reference:
        raise ConversationNotFound("会话 ID 不能为空")
    row = conn.execute(_SELECT + " WHERE c.id = ?", (reference,)).fetchone()
    if row is None:
        rows = conn.execute(_SELECT + " WHERE c.id LIKE ? LIMIT 2", (reference + "%",)).fetchall()
        if len(rows) > 1:
            raise ConversationNotFound(f"会话 ID 前缀 {reference!r} 不唯一，请多输入几位")
        if not rows:
            raise ConversationNotFound(f"找不到会话：{reference}")
        row = rows[0]
    return _to_conversation(row)


def messages_for(conn: sqlite3.Connection, conversation_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM messages WHERE conversation_id = ? ORDER BY sent_at, rowid",
        (conversation_id,),
    ).fetchall()
