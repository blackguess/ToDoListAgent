"""构造抽取任务的提示词。"""

from __future__ import annotations

from datetime import datetime

from todolistagent.util import local_tz

SYSTEM_PROMPT = """你是任务抽取助手。用户会给你一段会话记录和当前时间。
请从中识别所有「需要有人去做」的待办事项，并输出 JSON。

规则：
1. 只抽取明确的待办；寒暄、通知、广告、闲聊一律忽略。
2. 一条任务只表达一件事；同一件事在多条消息里讨论时合并为一条。
3. title 用简洁的动宾结构，不超过 40 字，不要包含「请」「记得」等祈使词。
4. due_at 用带时区的 ISO 8601（例如 2026-12-01T18:00:00+08:00）。
   相对时间按给定当前时间换算；没有明确 deadline 时为 null，不要猜测。
5. priority 只能是 P0 / P1 / P2 / P3；P0 最紧急。没有依据时给 P2。
6. assignee 只填消息中明确指派的负责人，否则 null。
7. evidence 填支撑该任务的消息 id 列表（消息前的 [id]），必须来自输入。
8. confidence 是 0 到 1 之间的小数。
9. 没有任务时返回 {"tasks": []}。

只输出 JSON 对象，不要输出解释、Markdown 代码块或其他文字。"""


def build_messages(
    conversation_title: str,
    messages: list[dict],
    now: datetime,
    *,
    max_content_chars: int = 800,
) -> list[dict]:
    local_now = now.astimezone(local_tz())
    lines = [
        f"当前时间：{local_now:%Y-%m-%d %H:%M}（{local_now.tzname() or '本地时区'}）",
        f"会话：{conversation_title}",
        "消息（格式：[消息id] [时间] 发言人: 内容）：",
    ]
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
