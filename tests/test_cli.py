from typer.testing import CliRunner

from todolistagent.cli import app

runner = CliRunner()


def invoke(workdir, *args, input=None):
    return runner.invoke(app, ["--db", str(workdir / "tasks.db"), *args], input=input)


def test_add_and_list(workdir):
    result = invoke(workdir, "add", "写周报", "--priority", "P1", "--due", "2026-12-01")
    assert result.exit_code == 0, result.output

    result = invoke(workdir, "list")
    assert result.exit_code == 0, result.output
    assert "写周报" in result.output
    assert "P1" in result.output


def test_done_and_all(workdir):
    invoke(workdir, "add", "已完成的任务")
    task_id = _first_task_id(workdir)

    result = invoke(workdir, "done", task_id)
    assert result.exit_code == 0, result.output

    assert "已完成的任务" not in invoke(workdir, "list").output
    assert "已完成的任务" in invoke(workdir, "list", "--all").output


def test_edit_and_show(workdir):
    invoke(workdir, "add", "旧标题")
    task_id = _first_task_id(workdir)

    result = invoke(workdir, "edit", task_id, "--title", "新标题", "--desc", "补充说明")
    assert result.exit_code == 0, result.output

    result = invoke(workdir, "show", task_id)
    assert "新标题" in result.output
    assert "补充说明" in result.output


def test_import_conversation_cli(workdir):
    source = workdir / "chat.txt"
    source.write_text(
        "# 会话: 产品讨论\n[2026-11-29 10:00] 张三: 周五前把方案发我\n",
        encoding="utf-8",
    )

    result = invoke(workdir, "import", str(source))
    assert result.exit_code == 0, result.output

    result = invoke(workdir, "conversations")
    assert "产品讨论" in result.output


def test_import_extract_with_rules(workdir):
    source = workdir / "chat.txt"
    source.write_text(
        "# 会话: 项目群\n[2026-11-25 10:00] 张三: 周五前把方案发我\n",
        encoding="utf-8",
    )

    result = invoke(workdir, "import", str(source), "--extract", "--engine", "rules", "--yes")
    assert result.exit_code == 0, result.output
    assert "已创建" in result.output

    result = invoke(workdir, "list")
    assert "方案" in result.output

    task_id = _first_task_id(workdir)
    result = invoke(workdir, "show", task_id)
    assert "来源会话" in result.output


def test_delete_requires_confirmation(workdir):
    invoke(workdir, "add", "要删除的任务")
    task_id = _first_task_id(workdir)

    result = invoke(workdir, "delete", task_id, input="n\n")
    assert result.exit_code != 0

    result = invoke(workdir, "delete", task_id, "--yes")
    assert result.exit_code == 0, result.output
    assert "要删除的任务" not in invoke(workdir, "list").output


def test_sessions_view(workdir):
    invoke(workdir, "add", "会话任务")
    task_id = _first_task_id(workdir)

    from todolistagent.core.sessions import SessionService
    from todolistagent.store.db import open_db

    conn = open_db(workdir / "tasks.db")
    try:
        service = SessionService(conn)
        session = service.create(task_id)
        service.add_message(session.id, "user", "开始")
        service.add_message(session.id, "assistant", "第一步：准备材料")
        service.end(session.id)
        session_id = session.id
    finally:
        conn.close()

    result = invoke(workdir, "sessions", task_id)
    assert result.exit_code == 0, result.output
    assert "completed" in result.output

    result = invoke(workdir, "session", session_id)
    assert result.exit_code == 0, result.output
    assert "第一步：准备材料" in result.output


def _first_task_id(workdir) -> str:
    from todolistagent.store.db import open_db

    conn = open_db(workdir / "tasks.db")
    try:
        return conn.execute("SELECT id FROM tasks ORDER BY created_at LIMIT 1").fetchone()["id"]
    finally:
        conn.close()
