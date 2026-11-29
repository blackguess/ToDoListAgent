"""抽取流程：选择抽取器、校验结果、去重、落库。"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from datetime import datetime

from todolistagent.core.conversations import Conversation, get_conversation, messages_for
from todolistagent.core.models import Task
from todolistagent.core.tasks import TaskError, TaskService
from todolistagent.extraction.llm_extractor import extract_by_llm
from todolistagent.extraction.models import ExtractedTask, ExtractionRun
from todolistagent.extraction.rules import extract_by_rules
from todolistagent.llm import LLMError, LLMSettings, settings_from_env
from todolistagent.util import from_db
from todolistagent.util import now as now_utc

Engine = str
Extractor = Callable[[Conversation, list[dict]], list[ExtractedTask]]

VALID_ENGINES = {"auto", "llm", "rules"}


class ExtractionError(TaskError):
    """抽取失败。"""


def _load_messages(conn: sqlite3.Connection, conversation_id: str) -> list[dict]:
    rows = messages_for(conn, conversation_id)
    return [
        {
            "id": row["id"],
            "sender": row["sender"],
            "content": row["content"],
            "sent_at": from_db(row["sent_at"]),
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
    messages = _load_messages(conn, conversation.id)
    if not messages:
        return ExtractionRun(
            conversation_id=conversation.id,
            engine="none",
            warnings=["会话没有消息，无法抽取"],
        )

    warnings: list[str] = []
    current = now or now_utc()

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
        proposals = extract_by_llm(conversation.title, messages, llm_settings, current)
        engine_used = "llm"
    else:
        llm_settings = settings or settings_from_env()
        if llm_settings is None:
            warnings.append("未配置 DEEPSEEK_API_KEY，已回退为规则抽取")
            proposals = extract_by_rules(messages, now=current)
            engine_used = "rules"
        else:
            try:
                proposals = extract_by_llm(conversation.title, messages, llm_settings, current)
                engine_used = "llm"
            except LLMError as exc:
                warnings.append(f"LLM 抽取失败，已回退为规则抽取：{exc}")
                proposals = extract_by_rules(messages, now=current)
                engine_used = "rules"

    proposals = _sanitize(proposals, {message["id"] for message in messages})
    duplicates = _find_duplicates(conn, conversation.id, proposals)
    unique = [proposal for proposal in proposals if proposal not in duplicates]
    return ExtractionRun(
        conversation_id=conversation.id,
        engine=engine_used,
        proposals=unique,
        duplicates=duplicates,
        warnings=warnings,
    )


def apply_extraction(
    conn: sqlite3.Connection,
    conversation_id: str,
    proposals: list[ExtractedTask],
    *,
    actor: str = "agent",
) -> list[Task]:
    service = TaskService(conn)
    created: list[Task] = []
    for proposal in proposals:
        task = service.create(
            proposal.title,
            description=proposal.description,
            priority=proposal.priority,
            due_at=proposal.due_at,
            assignee=proposal.assignee,
            created_by=actor,
        )
        service.link_source(
            task.id,
            conversation_id,
            evidence_message_id=proposal.evidence[0] if proposal.evidence else None,
            confidence=proposal.confidence,
        )
        created.append(task)
    return created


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
