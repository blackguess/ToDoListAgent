"""抽取流程：增量选择消息、LLM/规则抽取、更新合并、落库。"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from datetime import datetime

from todolistagent.core.conversations import Conversation, get_conversation
from todolistagent.core.tasks import TaskError, TaskService
from todolistagent.extraction.llm_extractor import extract_by_llm
from todolistagent.extraction.models import (
    ApplyResult,
    ExtractedTask,
    ExtractionRun,
    TaskUpdate,
)
from todolistagent.extraction.rules import extract_by_rules
from todolistagent.llm import LLMError, LLMSettings, settings_from_env
from todolistagent.util import from_db, to_db
from todolistagent.util import now as now_utc

Engine = str
Extractor = Callable[[Conversation, list[dict]], list[ExtractedTask]]

VALID_ENGINES = {"auto", "llm", "rules"}


class ExtractionError(TaskError):
    """抽取失败。"""


def _load_unprocessed_messages(conn: sqlite3.Connection, conversation_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT m.* FROM messages m"
        " WHERE m.conversation_id = ?"
        " AND NOT EXISTS (SELECT 1 FROM extracted_messages e WHERE e.message_id = m.id)"
        " ORDER BY m.sent_at, m.rowid",
        (conversation_id,),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "sender": row["sender"],
            "content": row["content"],
            "sent_at": from_db(row["sent_at"]),
        }
        for row in rows
    ]


def _load_existing_tasks(conn: sqlite3.Connection, conversation_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT t.* FROM tasks t"
        " JOIN task_sources s ON s.task_id = t.id"
        " WHERE s.conversation_id = ? AND t.deleted_at IS NULL"
        " ORDER BY t.created_at",
        (conversation_id,),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "title": row["title"],
            "description": row["description"],
            "status": row["status"],
            "priority": row["priority"],
            "due_at": from_db(row["due_at"]),
        }
        for row in rows
    ]


def extract_conversation(
    conn: sqlite3.Connection,
    conversation_ref: str,
    *,
    engine: Engine = "auto",
    settings: LLMSettings | None = None,
    extractor: Extractor | None = None,
    now: datetime | None = None,
) -> ExtractionRun:
    if engine not in VALID_ENGINES:
        raise ExtractionError(f"未知抽取引擎：{engine}，可选 auto / llm / rules")

    conversation = get_conversation(conn, conversation_ref)
    messages = _load_unprocessed_messages(conn, conversation.id)
    if not messages:
        return ExtractionRun(
            conversation_id=conversation.id,
            engine="none",
            warnings=["没有新消息需要处理（已处理过的消息不会重复抽取）"],
        )

    existing_tasks = _load_existing_tasks(conn, conversation.id)
    warnings: list[str] = []
    current = now or now_utc()
    proposals: list[ExtractedTask] = []
    updates: list[TaskUpdate] = []
    engine_used: str

    if extractor is not None:
        proposals = extractor(conversation, messages)
        engine_used = "custom"
    elif engine == "rules":
        proposals = extract_by_rules(messages, now=current)
        engine_used = "rules"
    elif engine == "llm":
        llm_settings = settings or settings_from_env()
        if llm_settings is None:
            raise ExtractionError("未配置 DEEPSEEK_API_KEY，无法使用 LLM 抽取")
        llm_result = extract_by_llm(
            conversation.title, messages, llm_settings, current, existing_tasks
        )
        proposals, updates = llm_result.tasks, llm_result.updates
        engine_used = "llm"
    else:
        llm_settings = settings or settings_from_env()
        if llm_settings is None:
            warnings.append("未配置 DEEPSEEK_API_KEY，已回退为规则抽取")
            proposals = extract_by_rules(messages, now=current)
            engine_used = "rules"
        else:
            try:
                llm_result = extract_by_llm(
                    conversation.title, messages, llm_settings, current, existing_tasks
                )
                proposals, updates = llm_result.tasks, llm_result.updates
                engine_used = "llm"
            except LLMError as exc:
                warnings.append(f"LLM 抽取失败，已回退为规则抽取：{exc}")
                proposals = extract_by_rules(messages, now=current)
                engine_used = "rules"

    if engine_used == "rules" and existing_tasks:
        warnings.append("规则引擎只新增任务，不会推断已有任务的更新")

    proposals = _sanitize(proposals, {message["id"] for message in messages})
    updates, lock_skipped = _filter_locked_updates(conn, updates)
    if lock_skipped:
        warnings.append(f"跳过 {lock_skipped} 条更新：相关字段已被人工锁定")
    duplicates = _find_duplicates(conn, conversation.id, proposals)
    unique = [proposal for proposal in proposals if proposal not in duplicates]
    return ExtractionRun(
        conversation_id=conversation.id,
        engine=engine_used,
        proposals=unique,
        updates=updates,
        duplicates=duplicates,
        message_ids=[message["id"] for message in messages],
        warnings=warnings,
    )


def apply_run(conn: sqlite3.Connection, run: ExtractionRun) -> ApplyResult:
    service = TaskService(conn)
    result = ApplyResult()

    for proposal in run.proposals:
        task = service.create(
            proposal.title,
            description=proposal.description,
            priority=proposal.priority,
            due_at=proposal.due_at,
            assignee=proposal.assignee,
            created_by="agent",
        )
        service.link_source(
            task.id,
            run.conversation_id,
            evidence_message_id=proposal.evidence[0] if proposal.evidence else None,
            confidence=proposal.confidence,
        )
        _add_evidence(conn, task.id, proposal.evidence)
        result.created.append(task)

    for update in run.updates:
        fields = dict(update.fields)
        status = fields.pop("status", None)
        try:
            revision_before = service.get(update.task_id, include_deleted=True).revision
            if fields:
                service.update(update.task_id, fields, actor="agent")
            if status:
                service.set_status(update.task_id, status, actor="agent")
            revision_after = service.get(update.task_id, include_deleted=True).revision
            if revision_after != revision_before:
                _add_evidence(conn, update.task_id, update.evidence)
                result.updated.append(service.get(update.task_id))
        except TaskError as exc:
            result.warnings.append(f"更新任务 {update.task_id} 失败：{exc}")

    _mark_extracted(conn, run.message_ids)
    result.updated = _unique_tasks(result.updated)
    return result


def _filter_locked_updates(
    conn: sqlite3.Connection, updates: list[TaskUpdate]
) -> tuple[list[TaskUpdate], int]:
    """去掉人工锁定字段；只为仍可更新的字段保留更新。"""
    kept: list[TaskUpdate] = []
    skipped = 0
    for update in updates:
        rows = conn.execute(
            "SELECT field FROM task_field_locks WHERE task_id = ?", (update.task_id,)
        ).fetchall()
        locked = {row["field"] for row in rows}
        fields = {key: value for key, value in update.fields.items() if key not in locked}
        if not fields:
            skipped += 1
            continue
        update.fields = fields
        kept.append(update)
    return kept, skipped


def _unique_tasks(tasks):
    seen: set[str] = set()
    unique = []
    for task in tasks:
        if task.id not in seen:
            seen.add(task.id)
            unique.append(task)
    return unique


def _add_evidence(conn: sqlite3.Connection, task_id: str, message_ids: list[str]) -> None:
    if not message_ids:
        return
    timestamp = to_db(now_utc())
    for message_id in message_ids:
        conn.execute(
            "INSERT OR IGNORE INTO task_evidence(task_id, message_id, created_at) VALUES (?, ?, ?)",
            (task_id, message_id, timestamp),
        )
    conn.commit()


def _mark_extracted(conn: sqlite3.Connection, message_ids: list[str]) -> None:
    if not message_ids:
        return
    timestamp = to_db(now_utc())
    for message_id in message_ids:
        conn.execute(
            "INSERT OR IGNORE INTO extracted_messages(message_id, conversation_id, extracted_at)"
            " SELECT id, conversation_id, ? FROM messages WHERE id = ?",
            (timestamp, message_id),
        )
    conn.commit()


def _sanitize(proposals: list[ExtractedTask], valid_ids: set[str]) -> list[ExtractedTask]:
    cleaned: list[ExtractedTask] = []
    for proposal in proposals:
        title = (proposal.title or "").strip()
        if not title:
            continue
        proposal.title = title[:80]
        proposal.evidence = [value for value in proposal.evidence if value in valid_ids]
        cleaned.append(proposal)
    return cleaned


def _normalize_title(title: str) -> str:
    return re.sub(r"[\s\W_]+", "", title).lower()


def _find_duplicates(
    conn: sqlite3.Connection,
    conversation_id: str,
    proposals: list[ExtractedTask],
) -> list[ExtractedTask]:
    rows = conn.execute(
        "SELECT t.title, s.evidence_message_id"
        " FROM task_sources s JOIN tasks t ON t.id = s.task_id"
        " WHERE s.conversation_id = ? AND t.deleted_at IS NULL",
        (conversation_id,),
    ).fetchall()
    existing_titles = {_normalize_title(row["title"]) for row in rows}
    existing_evidence = {row["evidence_message_id"] for row in rows if row["evidence_message_id"]}
    duplicates: list[ExtractedTask] = []
    for proposal in proposals:
        if (
            _normalize_title(proposal.title) in existing_titles
            or set(proposal.evidence) & existing_evidence
        ):
            duplicates.append(proposal)
    return duplicates
