"""基于 LLM 的任务抽取与更新建议。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from todolistagent.extraction.models import ExtractedTask, TaskUpdate
from todolistagent.extraction.prompt import build_messages
from todolistagent.llm import LLMError, LLMSettings, chat_json
from todolistagent.util import local_tz, parse_datetime

_PRIORITIES = {"P0", "P1", "P2", "P3"}
_STATUSES = {"inbox", "todo", "doing", "done", "dropped"}


@dataclass(slots=True)
class LLMExtraction:
    tasks: list[ExtractedTask] = field(default_factory=list)
    updates: list[TaskUpdate] = field(default_factory=list)


def extract_by_llm(
    conversation_title: str,
    messages: list[dict],
    settings: LLMSettings,
    now: datetime,
    existing_tasks: list[dict] | None = None,
) -> LLMExtraction:
    payload = chat_json(
        settings,
        build_messages(conversation_title, messages, now, existing_tasks),
    )
    valid_ids = {str(message["id"]) for message in messages}
    valid_task_ids = {str(task["id"]) for task in existing_tasks or []}
    return LLMExtraction(
        tasks=parse_tasks(payload, valid_ids),
        updates=parse_updates(payload, valid_ids, valid_task_ids),
    )


def parse_tasks(
    payload: dict,
    valid_message_ids: set[str],
    *,
    limit: int = 30,
) -> list[ExtractedTask]:
    if "tasks" not in payload:
        if "updates" in payload:
            return []
        raise LLMError("LLM 响应缺少 tasks 数组")
    raw_tasks = payload.get("tasks")
    if not isinstance(raw_tasks, list):
        raise LLMError("LLM 响应缺少 tasks 数组")

    results: list[ExtractedTask] = []
    for item in raw_tasks[:limit]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        priority = str(item.get("priority") or "").upper()
        evidence = _clean_evidence(item.get("evidence"), valid_message_ids)
        results.append(
            ExtractedTask(
                title=title[:80],
                description=str(item.get("description") or "").strip()[:500],
                due_at=_parse_due_value(item.get("due_at")),
                priority=priority if priority in _PRIORITIES else None,
                assignee=(str(item.get("assignee")).strip() or None)
                if item.get("assignee")
                else None,
                evidence=evidence,
                confidence=_clean_confidence(item.get("confidence"), default=0.6),
            )
        )
    return results


def parse_updates(
    payload: dict,
    valid_message_ids: set[str],
    valid_task_ids: set[str],
    *,
    limit: int = 20,
) -> list[TaskUpdate]:
    raw_updates = payload.get("updates")
    if raw_updates is None:
        return []
    if not isinstance(raw_updates, list):
        raise LLMError("LLM 响应的 updates 不是数组")

    results: list[TaskUpdate] = []
    for item in raw_updates[:limit]:
        if not isinstance(item, dict):
            continue
        task_id = str(item.get("task_id") or "").strip()
        if task_id not in valid_task_ids:
            continue
        raw_fields = item.get("fields")
        if not isinstance(raw_fields, dict):
            continue
        fields: dict = {}
        for key in ("title", "description", "assignee"):
            if key in raw_fields and raw_fields[key] is not None:
                text = str(raw_fields[key]).strip()
                if text:
                    fields[key] = text
        if "priority" in raw_fields:
            priority = str(raw_fields["priority"] or "").upper()
            if priority in _PRIORITIES:
                fields["priority"] = priority
        if "status" in raw_fields:
            status = str(raw_fields["status"] or "").lower()
            if status in _STATUSES:
                fields["status"] = status
        if "due_at" in raw_fields:
            due_at = _parse_due_value(raw_fields["due_at"])
            if due_at is not None:
                fields["due_at"] = due_at
        if not fields:
            continue
        results.append(
            TaskUpdate(
                task_id=task_id,
                fields=fields,
                evidence=_clean_evidence(item.get("evidence"), valid_message_ids),
                confidence=_clean_confidence(item.get("confidence"), default=0.7),
            )
        )
    return results


def _clean_evidence(value: object, valid_ids: set[str]) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if isinstance(item, str) and item in valid_ids]


def _clean_confidence(value: object, *, default: float) -> float:
    try:
        confidence = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return min(max(confidence, 0.0), 1.0)


def _parse_due_value(value: object) -> datetime | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"null", "none", "n/a"}:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            return parse_datetime(text)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=local_tz())
    return parsed.astimezone(UTC)
