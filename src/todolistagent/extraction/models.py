"""抽取结果的数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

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
class ExtractionRun:
    """一次抽取的完整结果。"""

    conversation_id: str
    engine: str
    proposals: list[ExtractedTask] = field(default_factory=list)
    duplicates: list[ExtractedTask] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    applied: list[Task] = field(default_factory=list)
