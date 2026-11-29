"""通用文本导入。

把聊天记录整理成如下格式即可导入（标题行可选）：

    # 会话: 产品讨论
    [2026-11-29 10:00] 张三: 周五前把方案发我
    [2026-11-29 10:05] 李四: 收到，周四给初稿

未匹配到新消息的续行会拼接到上一条消息，便于保留多行内容。
导入按消息指纹幂等：同一文件重复导入不会产生重复消息。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from todolistagent.channels.base import ImportedConversation, ImportedMessage
from todolistagent.util import new_id, now, parse_datetime, to_db

CHANNEL_ID = "generic"
CHANNEL_NAME = "通用导入"

_HEADER_RE = re.compile(r"^#\s*(?:会话|conversation)\s*[:：]\s*(?P<title>.+?)\s*$", re.IGNORECASE)
_MESSAGE_RE = re.compile(
    r"^\[(?P<ts>[^\]]+)\]\s*(?P<sender>[^:：]{1,40})\s*[:：]\s*(?P<content>.*)$"
)


@dataclass(slots=True)
class ImportResult:
    conversation_id: str
    added: int
    skipped: int

    @property
    def total(self) -> int:
        return self.added + self.skipped


def _fingerprint(sent_at: datetime, sender: str, content: str) -> str:
    raw = f"{to_db(sent_at)}|{sender}|{content}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def parse_text(
    text: str,
    *,
    default_title: str,
    external_id: str,
) -> ImportedConversation:
    """把文本转录解析为会话对象。"""
    title = (default_title or "").strip() or "未命名会话"
    messages: list[ImportedMessage] = []
    current: ImportedMessage | None = None

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.rstrip()
        if not line.strip():
            continue

        header = _HEADER_RE.match(line)
        if header:
            title = header.group("title").strip()
            continue

        matched = _MESSAGE_RE.match(line)
        if matched:
            try:
                sent_at = parse_datetime(matched.group("ts"))
            except ValueError as exc:
                raise ValueError(f"第 {line_no} 行时间无法解析：{exc}") from exc
            sender = matched.group("sender").strip()
            content = matched.group("content").strip()
            current = ImportedMessage(
                external_id=_fingerprint(sent_at, sender, content),
                sender=sender,
                content=content,
                sent_at=sent_at,
                raw={"line": line_no},
            )
            messages.append(current)
            continue

        if current is not None:
            current.content = f"{current.content}\n{line.strip()}"
            current.external_id = _fingerprint(current.sent_at, current.sender, current.content)
            continue

        raise ValueError(f"第 {line_no} 行不是会话标题也不是消息：{line[:40]!r}")

    if not messages:
        raise ValueError("没有解析到任何消息，请检查格式：每行形如 [时间] 发言人: 内容")

    participants = sorted({message.sender for message in messages if message.sender})
    return ImportedConversation(
        external_id=external_id,
        title=title,
        messages=messages,
        participants=participants,
    )


def import_conversation(
    conn: sqlite3.Connection,
    conversation: ImportedConversation,
    *,
    channel_id: str = CHANNEL_ID,
    channel_name: str = CHANNEL_NAME,
) -> ImportResult:
    """把会话与消息写入数据库，按消息指纹幂等。"""
    timestamp = to_db(now())
    conn.execute(
        "INSERT OR IGNORE INTO channels(id, kind, name, config, created_at)"
        " VALUES (?, ?, ?, '{}', ?)",
        (channel_id, channel_id, channel_name, timestamp),
    )

    row = conn.execute(
        "SELECT id FROM conversations WHERE channel_id = ? AND external_id = ?",
        (channel_id, conversation.external_id),
    ).fetchone()
    if row is None:
        conversation_id = new_id("cnv")
        conn.execute(
            "INSERT INTO conversations("
            " id, channel_id, external_id, title, participants, last_synced_at, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                conversation_id,
                channel_id,
                conversation.external_id,
                conversation.title,
                _json_list(conversation.participants),
                timestamp,
                timestamp,
            ),
        )
    else:
        conversation_id = row["id"]
        conn.execute(
            "UPDATE conversations SET title = ?, participants = ?, last_synced_at = ? WHERE id = ?",
            (
                conversation.title,
                _json_list(conversation.participants),
                timestamp,
                conversation_id,
            ),
        )

    added = 0
    for message in conversation.messages:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO messages("
            " id, conversation_id, external_id, sender, content, sent_at, raw, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                new_id("msg"),
                conversation_id,
                message.external_id,
                message.sender,
                message.content,
                to_db(message.sent_at),
                _json_dict(message.raw),
                timestamp,
            ),
        )
        added += cursor.rowcount

    conn.commit()
    return ImportResult(
        conversation_id=conversation_id,
        added=added,
        skipped=len(conversation.messages) - added,
    )


def import_text_file(
    conn: sqlite3.Connection,
    path,
    *,
    title: str | None = None,
    external_id: str | None = None,
) -> ImportResult:
    text = path.read_text(encoding="utf-8-sig")
    resolved = external_id or hashlib.sha256(str(path.resolve()).lower().encode()).hexdigest()[:16]
    conversation = parse_text(
        text,
        default_title=title or path.stem,
        external_id=resolved,
    )
    return import_conversation(conn, conversation)


def _json_list(values: list[str]) -> str:
    return json.dumps(values, ensure_ascii=False)


def _json_dict(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False)
