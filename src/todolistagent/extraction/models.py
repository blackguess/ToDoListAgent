"""抽取结果的数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from todolistagent.core.models import Task


@dataclass(slots=True)
class ExtractedTask:
    """从会话中抽取出来、尚未落库的任务。"""

    title: str
    description: str = ""
    due_at: datetime | None = None
    priority: str | None = None
    assignee: str | None = None
    evidence: list[str] = field(default_factory=list)
    confidence: float = 0.5


@dataclass(slots=True)
class TaskUpdate:
    """对已有任务的字段更新建议。"""

    task_id: str
    fields: dict[str, Any] = field(default_factory=dict)
    evidence: list[str] = field(default_factory=list)
    confidence: float = 0.5


@dataclass(slots=True)
class ExtractionRun:
    """一次抽取的完整结果。"""

    conversation_id: str
    engine: str
    proposals: list[ExtractedTask] = field(default_factory=list)
    updates: list[TaskUpdate] = field(default_factory=list)
    duplicates: list[ExtractedTask] = field(default_factory=list)
    message_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ApplyResult:
    """应用抽取结果后的产物。"""

    created: list[Task] = field(default_factory=list)
    updated: list[Task] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
