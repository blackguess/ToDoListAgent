import pytest

from todolistagent.core.models import Priority, Status
from todolistagent.core.tasks import InvalidTransition, TaskError, TaskNotFound, TaskService


def test_create_and_get(conn):
    service = TaskService(conn)
    task = service.create("写周报", description="本周进展", priority="P1")

    assert task.id.startswith("tsk_")
    assert task.status is Status.INBOX
    assert task.priority is Priority.P1
    assert task.revision == 1

    fetched = service.get(task.id)
    assert fetched.title == "写周报"
    assert fetched.description == "本周进展"


def test_create_requires_title(conn):
    with pytest.raises(TaskError):
        TaskService(conn).create("   ")


def test_update_records_event_and_revision(conn):
    service = TaskService(conn)
    task = service.create("原标题")
    updated = service.update(task.id, {"title": "新标题"}, actor="user")

    assert updated.title == "新标题"
    assert updated.revision == 2
    types = [event["type"] for event in service.events(task.id)]
    assert types == ["task.created", "task.updated"]


def test_user_edit_locks_field_against_agent(conn):
    service = TaskService(conn)
    task = service.create("原标题")
    service.update(task.id, {"title": "人工标题"}, actor="user")

    assert "title" in service.locked_fields(task.id)

    service.update(task.id, {"title": "agent 的标题", "description": "agent 补充"}, actor="agent")
    refreshed = service.get(task.id)

    assert refreshed.title == "人工标题"
    assert refreshed.description == "agent 补充"


def test_resolve_by_unique_prefix(conn):
    service = TaskService(conn)
    task = service.create("按前缀查找")

    assert service.resolve(task.id[:8]).id == task.id


def test_soft_delete_hides_task_but_keeps_events(conn):
    service = TaskService(conn)
    task = service.create("要删除的任务")
    service.delete(task.id)

    assert service.list() == []
    with pytest.raises(TaskNotFound):
        service.get(task.id)

    event_types = [event["type"] for event in service.events(task.id)]
    assert "task.deleted" in event_types


def test_restore(conn):
    service = TaskService(conn)
    task = service.create("先删再恢复")
    service.delete(task.id)
    restored = service.restore(task.id)

    assert restored.deleted_at is None
    assert service.get(task.id).id == task.id


def test_invalid_transition_rejected(conn):
    service = TaskService(conn)
    task = service.create("状态测试")

    with pytest.raises(InvalidTransition):
        service.set_status(task.id, Status.DOING)


def test_full_lifecycle(conn):
    service = TaskService(conn)
    task = service.create("状态流转")

    assert service.set_status(task.id, Status.TODO).status is Status.TODO
    assert service.set_status(task.id, Status.DOING).status is Status.DOING
    assert service.set_status(task.id, Status.DONE).status is Status.DONE

    with pytest.raises(InvalidTransition):
        service.set_status(task.id, Status.DOING)

    assert service.set_status(task.id, Status.TODO).status is Status.TODO
