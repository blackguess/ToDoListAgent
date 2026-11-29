"""命令行入口。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from todolistagent import __version__
from todolistagent.agent.runner import (
    AgentError,
    continue_session,
    session_summary,
    start_session,
)
from todolistagent.channels.generic import import_text_file
from todolistagent.config import resolve_db_path
from todolistagent.core.conversations import (
    ConversationNotFound,
    get_conversation,
    list_conversations,
    messages_for,
)
from todolistagent.core.models import STATUS_LABELS, Priority, Status
from todolistagent.core.sessions import SessionService
from todolistagent.core.tasks import TaskError, TaskService
from todolistagent.extraction.service import apply_run, extract_conversation
from todolistagent.llm import load_env_file, settings_from_env
from todolistagent.store.db import open_db
from todolistagent.util import format_datetime, from_db, parse_datetime

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="从会话中收集、整理并执行任务的本地任务管理 agent。",
)
console = Console()
err_console = Console(stderr=True)

_STATUS_STYLE = {
    Status.INBOX: "cyan",
    Status.TODO: "yellow",
    Status.DOING: "magenta",
    Status.DONE: "green",
    Status.DROPPED: "dim",
}


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"todolistagent {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    ctx: typer.Context,
    db: Path | None = typer.Option(None, "--db", help="数据库文件路径（默认 data/tasks.db）"),
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        expose_value=False,
        is_flag=True,
        help="显示版本后退出",
    ),
) -> None:
    load_env_file()
    ctx.obj = db


@contextmanager
def _connection(ctx: typer.Context) -> Iterator[sqlite3.Connection]:
    conn = open_db(ctx.obj)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except (TaskError, ConversationNotFound) as exc:
        err_console.print(f"[red]错误：[/red]{exc}")
        raise typer.Exit(code=1) from exc


def _status_text(status: Status) -> str:
    return f"[{_STATUS_STYLE[status]}]{STATUS_LABELS[status]}[/]"


def _parse_priority(value: str | None) -> Priority | None:
    if not value:
        return None
    try:
        return Priority(value.upper())
    except ValueError as exc:
        raise TaskError("优先级只能是 P0、P1、P2、P3") from exc


def _parse_status(value: str) -> Status:
    try:
        return Status(value.lower())
    except ValueError as exc:
        raise TaskError(f"未知状态 {value!r}，可选：inbox / todo / doing / done / dropped") from exc


def _print_events(events: list[dict]) -> None:
    if not events:
        console.print("暂无事件记录。")
        return
    table = Table(show_header=True, header_style="bold")
    table.add_column("时间")
    table.add_column("事件")
    table.add_column("操作者")
    table.add_column("详情")
    for event in events:
        payload = event["payload"]
        detail = ", ".join(f"{key}={value}" for key, value in payload.items())
        table.add_row(
            format_datetime(event["created_at"]),
            event["type"],
            event["actor"],
            escape(detail) or "-",
        )
    console.print(table)


@app.command("init")
def init_cmd(ctx: typer.Context) -> None:
    """初始化数据库（重复执行无副作用）。"""
    with _errors(), _connection(ctx):
        pass
    console.print(f"数据库已就绪：{resolve_db_path(ctx.obj)}")


@app.command("add")
def add_cmd(
    ctx: typer.Context,
    title: str = typer.Argument(..., help="任务标题"),
    description: str = typer.Option("", "--desc", "-d", help="任务描述"),
    due: str | None = typer.Option(
        None, "--due", help="截止时间，如 2026-12-01 或 2026-12-01 18:00"
    ),
    priority: str | None = typer.Option(None, "--priority", "-p", help="优先级 P0-P3"),
    assignee: str | None = typer.Option(None, "--assignee", "-a", help="负责人"),
    tag: list[str] | None = typer.Option(None, "--tag", "-t", help="标签，可重复"),
) -> None:
    """手动创建任务。"""
    with _errors(), _connection(ctx) as conn:
        task = TaskService(conn).create(
            title,
            description=description,
            priority=_parse_priority(priority),
            due_at=parse_datetime(due) if due else None,
            assignee=assignee,
            tags=tag or [],
        )
    console.print(f"已创建 {task.id}  {escape(task.title)}")


@app.command("list")
def list_cmd(
    ctx: typer.Context,
    status: list[str] | None = typer.Option(None, "--status", "-s", help="按状态过滤，可重复"),
    show_all: bool = typer.Option(False, "--all", help="包含已完成与已放弃"),
    deleted: bool = typer.Option(False, "--deleted", help="包含已删除"),
) -> None:
    """列出任务。默认只显示未完成的任务。"""
    with _errors(), _connection(ctx) as conn:
        statuses: list[Status] | None
        if status:
            statuses = [_parse_status(item) for item in status]
        elif not show_all:
            statuses = [Status.INBOX, Status.TODO, Status.DOING]
        else:
            statuses = None
        tasks = TaskService(conn).list(statuses=statuses, include_deleted=deleted)

    if not tasks:
        console.print('没有任务。用 `todo add "标题"` 创建，或 `todo import 文件` 导入会话。')
        return

    table = Table(show_header=True, header_style="bold")
    table.add_column("ID", style="dim", no_wrap=True)
    table.add_column("状态", no_wrap=True)
    table.add_column("优先级", justify="center", no_wrap=True)
    table.add_column("标题")
    table.add_column("截止", no_wrap=True)
    for task in tasks:
        table.add_row(
            task.id,
            _status_text(task.status),
            task.priority.value if task.priority else "-",
            escape(task.title),
            format_datetime(task.due_at, date_only_if_midnight=True),
        )
    console.print(table)


@app.command("show")
def show_cmd(
    ctx: typer.Context,
    task_ref: str = typer.Argument(..., help="任务 ID 或唯一前缀"),
    events: bool = typer.Option(False, "--events", help="同时显示事件日志"),
) -> None:
    """查看任务详情。"""
    with _errors(), _connection(ctx) as conn:
        service = TaskService(conn)
        task = service.resolve(task_ref)
        event_list = service.events(task.id) if events else []
        sources = service.sources_for(task.id)

    console.print(f"[bold]{task.id}[/bold]  {escape(task.title)}")
    console.print(
        f"状态：{_status_text(task.status)}   优先级：{task.priority.value if task.priority else '-'}"
    )
    console.print(
        f"截止：{format_datetime(task.due_at, date_only_if_midnight=True)}"
        f"   负责人：{task.assignee or '-'}"
    )
    console.print(f"标签：{', '.join(task.tags) or '-'}")
    if sources:
        console.print("来源会话：")
        for source in sources:
            console.print(
                f"  {source['conversation_id']}  {escape(source['title'])}（{source['kind']}）"
            )
    console.print(
        f"创建：{format_datetime(task.created_at)}（{task.created_by}）"
        f"   更新：{format_datetime(task.updated_at)}   rev {task.revision}"
    )
    if task.description:
        console.print("\n" + escape(task.description))
    if events:
        console.print()
        _print_events(event_list)


@app.command("edit")
def edit_cmd(
    ctx: typer.Context,
    task_ref: str = typer.Argument(..., help="任务 ID 或唯一前缀"),
    title: str | None = typer.Option(None, "--title", help="新标题"),
    description: str | None = typer.Option(None, "--desc", "-d", help="新描述"),
    due: str | None = typer.Option(None, "--due", help="新截止时间"),
    clear_due: bool = typer.Option(False, "--clear-due", help="清除截止时间"),
    priority: str | None = typer.Option(None, "--priority", "-p", help="新优先级 P0-P3"),
    assignee: str | None = typer.Option(None, "--assignee", "-a", help="新负责人"),
    tag: list[str] | None = typer.Option(None, "--tag", "-t", help="替换标签，可重复"),
) -> None:
    """编辑任务。手动修改的字段会被锁定，自动更新不会覆盖。"""
    changes: dict[str, object] = {}
    if title is not None:
        changes["title"] = title
    if description is not None:
        changes["description"] = description
    if due is not None:
        changes["due_at"] = parse_datetime(due)
    if clear_due:
        changes["due_at"] = None
    if priority is not None:
        changes["priority"] = _parse_priority(priority)
    if assignee is not None:
        changes["assignee"] = assignee
    if tag is not None:
        changes["tags"] = tag
    if not changes:
        raise typer.BadParameter("至少指定一个要修改的字段")

    with _errors(), _connection(ctx) as conn:
        service = TaskService(conn)
        task = service.resolve(task_ref)
        task = service.update(task.id, changes, actor="user")
    console.print(f"已更新 {task.id}  {escape(task.title)}")


@app.command("status")
def status_cmd(
    ctx: typer.Context,
    task_ref: str = typer.Argument(..., help="任务 ID 或唯一前缀"),
    new_status: str = typer.Argument(..., help="inbox / todo / doing / done / dropped"),
) -> None:
    """流转任务状态。"""
    with _errors(), _connection(ctx) as conn:
        service = TaskService(conn)
        task = service.resolve(task_ref)
        task = service.set_status(task.id, _parse_status(new_status))
    console.print(f"{task.id} -> {_status_text(task.status)}")


@app.command("done")
def done_cmd(
    ctx: typer.Context,
    task_ref: str = typer.Argument(..., help="任务 ID 或唯一前缀"),
) -> None:
    """标记任务为已完成。"""
    _shortcut(ctx, task_ref, Status.DONE)


@app.command("drop")
def drop_cmd(
    ctx: typer.Context,
    task_ref: str = typer.Argument(..., help="任务 ID 或唯一前缀"),
) -> None:
    """放弃任务。"""
    _shortcut(ctx, task_ref, Status.DROPPED)


@app.command("reopen")
def reopen_cmd(
    ctx: typer.Context,
    task_ref: str = typer.Argument(..., help="任务 ID 或唯一前缀"),
) -> None:
    """重新打开任务（回到待办）。"""
    _shortcut(ctx, task_ref, Status.TODO)


def _shortcut(ctx: typer.Context, task_ref: str, target: Status) -> None:
    with _errors(), _connection(ctx) as conn:
        service = TaskService(conn)
        task = service.resolve(task_ref)
        task = service.set_status(task.id, target)
    console.print(f"{task.id} -> {_status_text(task.status)}")


@app.command("delete")
def delete_cmd(
    ctx: typer.Context,
    task_ref: str = typer.Argument(..., help="任务 ID 或唯一前缀"),
    yes: bool = typer.Option(False, "--yes", "-y", help="跳过确认"),
) -> None:
    """删除任务（软删除，事件保留）。"""
    with _errors(), _connection(ctx) as conn:
        service = TaskService(conn)
        task = service.resolve(task_ref)
        if not yes:
            typer.confirm(f"确认删除「{task.title}」？", abort=True)
        service.delete(task.id)
    console.print(f"已删除 {task.id}")


@app.command("events")
def events_cmd(
    ctx: typer.Context,
    task_ref: str = typer.Argument(..., help="任务 ID 或唯一前缀"),
) -> None:
    """查看任务的事件日志。"""
    with _errors(), _connection(ctx) as conn:
        service = TaskService(conn)
        task = service.resolve(task_ref)
        events = service.events(task.id)
    _print_events(events)


@app.command("extract")
def extract_cmd(
    ctx: typer.Context,
    conversation_ref: str = typer.Argument(..., help="会话 ID 或唯一前缀"),
    engine: str = typer.Option("auto", "--engine", "-e", help="抽取引擎：auto / llm / rules"),
    yes: bool = typer.Option(False, "--yes", "-y", help="跳过确认直接创建"),
) -> None:
    """从会话中抽取任务（默认先预览再确认）。"""
    with _errors(), _connection(ctx) as conn:
        _run_extraction(conn, conversation_ref, engine=engine, yes=yes)


@app.command("import")
def import_cmd(
    ctx: typer.Context,
    path: Path = typer.Argument(
        ..., exists=True, dir_okay=False, readable=True, help="文本文件路径"
    ),
    title: str | None = typer.Option(None, "--title", help="会话标题（默认取文件内标题或文件名）"),
    external_id: str | None = typer.Option(
        None, "--external-id", help="会话外部 ID；同一会话重复导入时保持一致"
    ),
    extract: bool = typer.Option(False, "--extract", help="导入后立即抽取任务"),
    engine: str = typer.Option("auto", "--engine", "-e", help="抽取引擎：auto / llm / rules"),
    yes: bool = typer.Option(False, "--yes", "-y", help="抽取时跳过确认"),
) -> None:
    """导入文本会话（通用格式，不针对特定渠道）。"""
    with _errors(), _connection(ctx) as conn:
        result = import_text_file(conn, path, title=title, external_id=external_id)
        console.print(
            f"会话 {result.conversation_id}：新增 {result.added} 条消息，"
            f"跳过 {result.skipped} 条重复。"
        )
        if extract:
            _run_extraction(conn, result.conversation_id, engine=engine, yes=yes)


def _run_extraction(
    conn: sqlite3.Connection,
    conversation_ref: str,
    *,
    engine: str,
    yes: bool,
) -> None:
    run = extract_conversation(conn, conversation_ref, engine=engine)
    for warning in run.warnings:
        err_console.print(f"[yellow]提示：[/yellow]{warning}")

    if not run.message_ids:
        return

    if run.proposals:
        table = Table(show_header=True, header_style="bold")
        table.add_column("标题")
        table.add_column("截止", no_wrap=True)
        table.add_column("优先级", justify="center", no_wrap=True)
        table.add_column("置信度", justify="right")
        table.add_column("依据", no_wrap=True)
        for proposal in run.proposals:
            table.add_row(
                escape(proposal.title),
                format_datetime(proposal.due_at, date_only_if_midnight=True),
                proposal.priority or "-",
                f"{proposal.confidence:.2f}",
                ",".join(proposal.evidence[:2]) or "-",
            )
        console.print(table)

    if run.updates:
        table = Table(show_header=True, header_style="bold", title="任务更新")
        table.add_column("任务", no_wrap=True)
        table.add_column("标题")
        table.add_column("变更")
        table.add_column("置信度", justify="right")
        for update in run.updates:
            row = conn.execute("SELECT title FROM tasks WHERE id = ?", (update.task_id,)).fetchone()
            table.add_row(
                update.task_id,
                escape(row["title"] if row else "-"),
                escape(_format_fields(update.fields)),
                f"{update.confidence:.2f}",
            )
        console.print(table)

    if run.duplicates:
        console.print(f"跳过 {len(run.duplicates)} 条已存在任务。")

    if not run.proposals and not run.updates:
        apply_run(conn, run)
        console.print(f"已处理 {len(run.message_ids)} 条新消息，没有新任务或更新。")
        return

    if not yes:
        typer.confirm(
            f"创建 {len(run.proposals)} 条任务、更新 {len(run.updates)} 条任务？",
            abort=True,
        )
    result = apply_run(conn, run)
    for warning in result.warnings:
        err_console.print(f"[yellow]提示：[/yellow]{warning}")
    if result.created:
        console.print("已创建：" + "，".join(task.id for task in result.created))
    if result.updated:
        console.print("已更新：" + "，".join(task.id for task in result.updated))


_FIELD_LABELS = {
    "title": "标题",
    "description": "描述",
    "due_at": "截止",
    "priority": "优先级",
    "assignee": "负责人",
    "status": "状态",
}


def _format_fields(fields: dict) -> str:
    parts = []
    for key, value in fields.items():
        label = _FIELD_LABELS.get(key, key)
        if key == "due_at":
            value = format_datetime(value, date_only_if_midnight=True)
        elif key == "status":
            try:
                value = STATUS_LABELS[Status(value)]
            except (ValueError, KeyError):
                pass
        parts.append(f"{label}={value}")
    return "，".join(parts)


@app.command("run")
def run_cmd(
    ctx: typer.Context,
    task_ref: str = typer.Argument(..., help="任务 ID 或唯一前缀"),
    once: bool = typer.Option(False, "--once", help="只生成一次执行计划，不进入交互"),
    title: str | None = typer.Option(None, "--title", help="会话标题"),
) -> None:
    """启动执行会话，调用 agent 推进任务；交互中输入 :done 结束。"""
    with _errors(), _connection(ctx) as conn:
        settings = settings_from_env()
        if settings is None:
            raise AgentError("未配置 DEEPSEEK_API_KEY，无法启动执行会话")
        session, reply = start_session(conn, task_ref, settings, title=title)
        console.print(f"[bold]{session.id}[/bold]  {escape(session.title)}")
        console.print(escape(reply))
        if once:
            SessionService(conn).end(session.id)
            console.print(f"会话已结束：{session.id}")
            return
        console.print("[dim]输入 :done 结束会话[/dim]")
        while True:
            try:
                text = typer.prompt("你", default="", show_default=False).strip()
            except (KeyboardInterrupt, EOFError):
                SessionService(conn).end(session.id, status="aborted")
                console.print("\n会话已中止。")
                return
            if not text:
                continue
            if text in {":done", ":q", "退出"}:
                break
            reply = continue_session(conn, session.id, text, settings)
            console.print(escape(reply))
        SessionService(conn).end(session.id)
        console.print(f"会话已结束：{session.id}")
        _offer_writeback(conn, session)


def _offer_writeback(conn: sqlite3.Connection, session) -> None:
    task = TaskService(conn).resolve(session.task_id)
    summary = session_summary(conn, session)
    if not summary:
        return
    if typer.confirm("把最后一条结论追加到任务描述？", default=False):
        description = f"{task.description}\n\n{summary}".strip() if task.description else summary
        TaskService(conn).update(task.id, {"description": description}, actor="agent")
        console.print("已写入任务描述。")
    if task.status is not Status.DONE and typer.confirm("把任务标记为已完成？", default=False):
        TaskService(conn).set_status(task.id, Status.DONE, actor="user")
        console.print("任务已标记完成。")


@app.command("sessions")
def sessions_cmd(
    ctx: typer.Context,
    task_ref: str = typer.Argument(..., help="任务 ID 或唯一前缀"),
) -> None:
    """列出某个任务的执行会话。"""
    with _errors(), _connection(ctx) as conn:
        task = TaskService(conn).resolve(task_ref)
        items = SessionService(conn).list_for_task(task.id)
    if not items:
        console.print("这个任务还没有执行会话。用 `todo run <ID>` 启动。")
        return
    table = Table(show_header=True, header_style="bold")
    table.add_column("会话", style="dim", no_wrap=True)
    table.add_column("状态", no_wrap=True)
    table.add_column("消息数", justify="right")
    table.add_column("标题")
    table.add_column("开始", no_wrap=True)
    for item in items:
        table.add_row(
            item.id,
            item.status,
            str(item.message_count),
            escape(item.title),
            format_datetime(item.started_at),
        )
    console.print(table)


@app.command("session")
def session_cmd(
    ctx: typer.Context,
    session_ref: str = typer.Argument(..., help="会话 ID 或唯一前缀"),
    limit: int = typer.Option(100, "--limit", help="最多显示多少条消息"),
    show_system: bool = typer.Option(False, "--system", help="显示系统提示词"),
) -> None:
    """查看执行会话的交互记录。"""
    with _errors(), _connection(ctx) as conn:
        service = SessionService(conn)
        session = service.get(session_ref)
        messages = service.messages(session.id)
    console.print(
        f"[bold]{session.id}[/bold]  {escape(session.title)}  "
        f"{session.status}  开始 {format_datetime(session.started_at)}"
    )
    labels = {"user": "你", "assistant": "agent", "system": "系统", "tool": "工具"}
    shown = 0
    for message in messages:
        if message.role == "system" and not show_system:
            continue
        if shown >= limit:
            console.print("... 还有更多消息，使用 --limit 查看")
            break
        label = labels.get(message.role, message.role)
        console.print(
            f"[{format_datetime(message.created_at)}] {label}: {message.content}",
            markup=False,
            highlight=False,
        )
        shown += 1


@app.command("conversations")
def conversations_cmd(ctx: typer.Context) -> None:
    """列出来源会话。"""
    with _errors(), _connection(ctx) as conn:
        items = list_conversations(conn)
    if not items:
        console.print("还没有会话。用 `todo import 文件` 导入。")
        return
    table = Table(show_header=True, header_style="bold")
    table.add_column("ID", style="dim", no_wrap=True)
    table.add_column("渠道", no_wrap=True)
    table.add_column("标题")
    table.add_column("消息数", justify="right")
    table.add_column("最近同步", no_wrap=True)
    for item in items:
        table.add_row(
            item.id,
            item.channel_kind,
            escape(item.title),
            str(item.message_count),
            format_datetime(item.last_synced_at),
        )
    console.print(table)


@app.command("conversation")
def conversation_cmd(
    ctx: typer.Context,
    conversation_ref: str = typer.Argument(..., help="会话 ID 或唯一前缀"),
    limit: int = typer.Option(100, "--limit", help="最多显示多少条消息"),
) -> None:
    """查看会话内容。"""
    with _errors(), _connection(ctx) as conn:
        conversation = get_conversation(conn, conversation_ref)
        rows = messages_for(conn, conversation.id)

    console.print(
        f"[bold]{escape(conversation.title)}[/bold]  {conversation.id}  "
        f"{conversation.message_count} 条消息"
    )
    for row in rows[:limit]:
        sent_at = format_datetime(from_db(row["sent_at"]))
        console.print(
            f"[{sent_at}] {row['sender']}: {row['content']}", markup=False, highlight=False
        )
    if len(rows) > limit:
        console.print(f"... 还有 {len(rows) - limit} 条，使用 --limit 查看更多")


if __name__ == "__main__":
    app()
