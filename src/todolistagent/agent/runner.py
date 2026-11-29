"""任务执行会话的 agent 循环。"""

from __future__ import annotations

import sqlite3

from todolistagent.core.models import STATUS_LABELS, Task
from todolistagent.core.sessions import Session, SessionError, SessionService
from todolistagent.core.tasks import TaskError, TaskService
from todolistagent.llm import LLMError, LLMSettings, chat_text
from todolistagent.util import format_datetime

_BOOTSTRAP = "请开始执行这个任务，先给出具体的执行计划和第一步。"
_MAX_HISTORY = 20


class AgentError(TaskError):
    """执行 agent 相关错误。"""


def _system_prompt(conn: sqlite3.Connection, task: Task) -> str:
    task_service = TaskService(conn)
    sources = task_service.sources_for(task.id)
    session_service = SessionService(conn)
    previous = session_service.list_for_task(task.id)[:5]

    lines = [
        "你是 ToDoListAgent 的任务执行助手，帮助用户推进一个具体任务。",
        "",
        "任务信息：",
        f"- 标题：{task.title}",
        f"- 描述：{task.description or '（无）'}",
        f"- 状态：{STATUS_LABELS[task.status]}",
        f"- 优先级：{task.priority.value if task.priority else '未设置'}",
        f"- 截止：{format_datetime(task.due_at, date_only_if_midnight=True)}",
        f"- 负责人：{task.assignee or '未指定'}",
    ]
    if sources:
        lines.append("- 来源会话：" + "、".join(source["title"] for source in sources))
    if previous:
        lines.append("")
        lines.append("历史执行会话（这里的状态只表示会话本身，不代表任务已完成）：")
        for session in previous:
            lines.append(f"- {session.title}（{session.status}）")

    lines.extend(
        [
            "",
            "工作要求：",
            "1. 先给可执行的计划，再根据用户反馈逐步推进；不要空泛鼓励。",
            "2. 需要用户提供信息或确认时，明确说明。",
            "3. 回答简洁，使用中文。",
            "4. 任务完成或可以收尾时，给出结论与验收要点，并提示用户输入 :done 结束会话。",
        ]
    )
    return "\n".join(lines)


def _history_messages(conn: sqlite3.Connection, session_id: str) -> tuple[str, list[dict]]:
    messages = SessionService(conn).messages(session_id)
    system = next((message.content for message in messages if message.role == "system"), "")
    history = [
        {"role": message.role, "content": message.content}
        for message in messages
        if message.role in {"user", "assistant"}
    ][-_MAX_HISTORY:]
    return system, history


def start_session(
    conn: sqlite3.Connection,
    task_ref: str,
    settings: LLMSettings,
    *,
    title: str | None = None,
) -> tuple[Session, str]:
    if settings is None:
        raise AgentError("未配置 LLM 密钥，无法启动执行会话")
    task = TaskService(conn).resolve(task_ref)
    service = SessionService(conn)
    session = service.create(task.id, title=title)
    system = _system_prompt(conn, task)
    service.add_message(session.id, "system", system)
    service.add_message(session.id, "user", _BOOTSTRAP)
    try:
        reply = chat_text(
            settings,
            [
                {"role": "system", "content": system},
                {"role": "user", "content": _BOOTSTRAP},
            ],
        )
    except LLMError:
        service.end(session.id, status="failed")
        raise
    service.add_message(session.id, "assistant", reply)
    return session, reply


def continue_session(
    conn: sqlite3.Connection,
    session_ref: str,
    user_text: str,
    settings: LLMSettings,
) -> str:
    if settings is None:
        raise AgentError("未配置 LLM 密钥，无法继续执行会话")
    service = SessionService(conn)
    session = service.get(session_ref)
    if session.status != "running":
        raise SessionError(f"会话已结束（{session.status}），不能再继续")
    text = (user_text or "").strip()
    if not text:
        raise AgentError("输入不能为空")

    system, history = _history_messages(conn, session.id)
    service.add_message(session.id, "user", text)
    try:
        reply = chat_text(
            settings,
            [
                {"role": "system", "content": system},
                *history,
                {"role": "user", "content": text},
            ],
        )
    except LLMError:
        service.end(session.id, status="failed")
        raise
    service.add_message(session.id, "assistant", reply)
    return reply


def session_summary(conn: sqlite3.Connection, session: Session) -> str:
    """取最后一条 agent 回复，作为可写回任务的结论。"""
    messages = SessionService(conn).messages(session.id)
    replies = [message.content for message in messages if message.role == "assistant"]
    return replies[-1] if replies else ""
