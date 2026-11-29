"""渠道适配器约定。

适配器只负责两件事：拉取原始条目（``fetch``）和归一化为会话/消息（``normalize``）。
去重、任务抽取与状态管理由核心流程负责。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass(slots=True)
class ImportedMessage:
    external_id: str
    sender: str
    content: str
    sent_at: datetime
    raw: dict = field(default_factory=dict)


@dataclass(slots=True)
class ImportedConversation:
    external_id: str
    title: str
    messages: list[ImportedMessage]
    participants: list[str] = field(default_factory=list)


class ChannelAdapter(Protocol):
    """渠道适配器接口。"""

    kind: str

    def fetch(self, since: datetime | None = None) -> list[ImportedConversation]:
        """拉取自 ``since`` 以来新增或变更的会话。"""
        ...
