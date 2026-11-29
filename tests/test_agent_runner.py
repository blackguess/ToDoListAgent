import pytest

from todolistagent.agent import runner
from todolistagent.core.sessions import SessionError, SessionService
from todolistagent.core.tasks import TaskService
from todolistagent.llm import LLMError, LLMSettings

SETTINGS = LLMSettings(api_key="test-key")


def _patch_chat(monkeypatch, replies: list[str]):
    calls: list[list[dict]] = []

    def fake_chat(settings, messages, **kwargs):
        calls.append(messages)
        return replies[len(calls) - 1]

    monkeypatch.setattr(runner, "chat_text", fake_chat)
    return calls


def test_start_session_records_messages(conn, monkeypatch):
    calls = _patch_chat(monkeypatch, ["第一步：准备材料"])
    task = TaskService(conn).create("写周报")

    session, reply = runner.start_session(conn, task.id, SETTINGS)

    assert reply == "第一步：准备材料"
    assert session.status == "running"
    messages = SessionService(conn).messages(session.id)
    assert [message.role for message in messages] == ["system", "user", "assistant"]
    assert "写周报" in messages[0].content
    assert calls[0][0]["role"] == "system"


def test_continue_session_keeps_history(conn, monkeypatch):
    calls = _patch_chat(monkeypatch, ["计划如下", "好的，继续"])
    task = TaskService(conn).create("准备评审")
    session, _ = runner.start_session(conn, task.id, SETTINGS)

    reply = runner.continue_session(conn, session.id, "初稿写完了", SETTINGS)

    assert reply == "好的，继续"
    messages = SessionService(conn).messages(session.id)
    assert [message.role for message in messages] == [
        "system",
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert calls[1][-1] == {"role": "user", "content": "初稿写完了"}
    assert any(message["content"] == "计划如下" for message in calls[1])


def test_llm_failure_marks_session_failed(conn, monkeypatch):
    def boom(settings, messages, **kwargs):
        raise LLMError("boom")

    monkeypatch.setattr(runner, "chat_text", boom)
    task = TaskService(conn).create("失败会话")

    with pytest.raises(LLMError):
        runner.start_session(conn, task.id, SETTINGS)

    sessions = SessionService(conn).list_for_task(task.id)
    assert len(sessions) == 1
    assert sessions[0].status == "failed"


def test_cannot_continue_ended_session(conn, monkeypatch):
    _patch_chat(monkeypatch, ["计划"])
    task = TaskService(conn).create("结束会话")
    session, _ = runner.start_session(conn, task.id, SETTINGS)
    SessionService(conn).end(session.id)

    with pytest.raises(SessionError):
        runner.continue_session(conn, session.id, "继续", SETTINGS)
