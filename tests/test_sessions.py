import pytest

from todolistagent.core.sessions import SessionError, SessionService
from todolistagent.core.tasks import TaskService


def test_create_add_messages_and_end(conn):
    task = TaskService(conn).create("执行测试")
    service = SessionService(conn)

    session = service.create(task.id)
    assert session.status == "running"
    assert session.task_id == task.id

    service.add_message(session.id, "user", "开始吧")
    service.add_message(session.id, "assistant", "好的")
    messages = service.messages(session.id)
    assert [message.role for message in messages] == ["user", "assistant"]

    ended = service.end(session.id)
    assert ended.status == "completed"
    assert ended.ended_at is not None


def test_multiple_sessions_per_task(conn):
    task = TaskService(conn).create("多次执行")
    service = SessionService(conn)

    first = service.create(task.id)
    service.end(first.id)
    second = service.create(task.id)

    sessions = service.list_for_task(task.id)
    assert len(sessions) == 2
    assert {first.id, second.id} == {session.id for session in sessions}


def test_cannot_append_after_end(conn):
    task = TaskService(conn).create("结束后追加")
    service = SessionService(conn)
    session = service.create(task.id)
    service.end(session.id)

    with pytest.raises(SessionError):
        service.add_message(session.id, "user", "还能说话吗")


def test_resolve_session_prefix(conn):
    task = TaskService(conn).create("前缀")
    service = SessionService(conn)
    session = service.create(task.id)

    assert service.get(session.id[:8]).id == session.id
