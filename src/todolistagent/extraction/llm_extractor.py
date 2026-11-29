"""基于 LLM 的任务抽取。"""

from __future__ import annotations

from datetime import UTC, datetime

from todolistagent.extraction.models import ExtractedTask
from todolistagent.extraction.prompt import build_messages
from todolistagent.llm import LLMError, LLMSettings, chat_json
from todolistagent.util import local_tz, parse_datetime

_PRIORITIES = {"P0", "P1", "P2", "P3"}


def extract_by_llm(
    conversation_title: str,
    messages: list[dict],
    settings: LLMSettings,
    now: datetime,
) -> list[ExtractedTask]:
    payload = chat_json(settings, build_messages(conversation_title, messages, now))
    return parse_tasks(payload, {str(message["id"]) for message in messages})


def parse_tasks(
    payload: dict,
    valid_message_ids: set[str],
    *,
    limit: int = 30,
) -> list[ExtractedTask]:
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
        evidence = [
            str(value)
            for value in item.get("evidence") or []
            if isinstance(value, str) and value in valid_message_ids
        ]
        try:
            confidence = float(item.get("confidence", 0.6))
        except (TypeError, ValueError):
            confidence = 0.6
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
                confidence=min(max(confidence, 0.0), 1.0),
            )
        )
    return results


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
