"""构造抽取任务的提示词。"""

from __future__ import annotations

from datetime import datetime

from todolistagent.core.models import STATUS_LABELS, Status
from todolistagent.util import format_datetime, local_tz

SYSTEM_PROMPT = """你是任务抽取助手。用户会给你一段会话记录、当前时间，以及本会话已有的任务。
请从「新消息」中识别待办，并判断是否需要更新已有任务，输出 JSON。

规则：
1. 只抽取明确的待办；寒暄、通知、广告、闲聊一律忽略。
2. 一条任务只表达一件事；同一件事在多条消息里讨论时合并为一条。
3. title 用简洁的动宾结构，不超过 40 字，不要包含「请」「记得」等祈使词。
4. due_at 用带时区的 ISO 8601（例如 2026-12-01T18:00:00+08:00）。
   相对时间按给定当前时间换算；没有明确 deadline 时为 null，不要猜测。
5. priority 只能是 P0 / P1 / P2 / P3；P0 最紧急，没有依据时给 P2。
6. assignee 只填消息中明确指派的负责人，否则 null。
7. evidence 填支撑该任务的消息 id 列表，必须来自输入的消息。
8. confidence 是 0 到 1 之间的小数。
9. 如果新消息推进了「已有任务」（补充截止时间、明确负责人、状态变化等），
   写进 updates，不要重复创建任务。updates 每项格式：
   {"task_id": "已有任务 id", "fields": {...}, "evidence": [...], "confidence": 0.8}
   fields 只能包含 title / description / due_at / priority / assignee / status，
   并且只写真正发生变化的字段；没有把握就不要写。
10. 没有新任务也没有更新时，返回 {"tasks": [], "updates": []}。

只输出 JSON 对象，不要输出解释、Markdown 代码块或其他文字。"""


def _format_existing_task(task: dict) -> str:
    title = task.get("title", "")
    status = task.get("status", "")
    try:
        status_label = STATUS_LABELS[Status(status)]
    except (ValueError, KeyError):
        status_label = str(status)
    due = task.get("due_at")
    due_text = format_datetime(due, date_only_if_midnight=True) if due else "无"
    priority = task.get("priority") or "无"
    return (
        f"[{task.get('id', '')}] {title}（状态={status_label}，截止={due_text}，优先级={priority}）"
    )


def build_messages(
    conversation_title: str,
    messages: list[dict],
    now: datetime,
    existing_tasks: list[dict] | None = None,
    *,
    max_content_chars: int = 800,
) -> list[dict]:
    local_now = now.astimezone(local_tz())
    lines = [
        f"当前时间：{local_now:%Y-%m-%d %H:%M}（{local_now.tzname() or '本地时区'}）",
        f"会话：{conversation_title}",
    ]
    if existing_tasks:
        lines.append("已有任务（更新时引用任务 id）：")
        lines.extend(_format_existing_task(task) for task in existing_tasks)
    lines.append("新消息（格式：[消息id] [时间] 发言人: 内容）：")
    for message in messages:
        sent_at = message.get("sent_at")
        if isinstance(sent_at, datetime):
            sent_text = sent_at.astimezone(local_tz()).strftime("%Y-%m-%d %H:%M")
        else:
            sent_text = str(sent_at or "")
        content = str(message.get("content", "")).strip()
        if len(content) > max_content_chars:
            content = content[:max_content_chars] + "…"
        lines.append(
            f"[{message.get('id', '')}] [{sent_text}] {message.get('sender', '')}: {content}"
        )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]
