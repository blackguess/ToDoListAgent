import pytest

from todolistagent.extraction.llm_extractor import parse_tasks, parse_updates
from todolistagent.llm import LLMError
from todolistagent.util import local_tz


def test_parse_tasks_filters_invalid_fields():
    payload = {
        "tasks": [
            {
                "title": "写周报",
                "due_at": "2026-12-01T18:00:00+08:00",
                "priority": "P1",
                "assignee": "张三",
                "evidence": ["m1", "not-a-message"],
                "confidence": 0.8,
            },
            {"title": "   "},
            {"title": "无截止", "priority": "P9", "confidence": 2},
        ]
    }
    tasks = parse_tasks(payload, {"m1"})

    assert [task.title for task in tasks] == ["写周报", "无截止"]
    assert tasks[0].evidence == ["m1"]
    assert tasks[0].assignee == "张三"
    assert tasks[0].due_at is not None
    assert tasks[0].due_at.astimezone(local_tz()).hour == 18
    assert tasks[1].priority is None
    assert tasks[1].confidence == 1.0


def test_parse_tasks_requires_list():
    with pytest.raises(LLMError):
        parse_tasks({"result": []}, set())


def test_parse_tasks_empty():
    assert parse_tasks({"tasks": []}, set()) == []


def test_parse_updates_filters_unknown_tasks_and_fields():
    payload = {
        "tasks": [],
        "updates": [
            {
                "task_id": "tsk_1",
                "fields": {
                    "due_at": "2026-12-01T18:00:00+08:00",
                    "status": "done",
                    "priority": "P1",
                    "unknown": "x",
                },
                "evidence": ["m1"],
                "confidence": 0.9,
            },
            {"task_id": "tsk_other", "fields": {"title": "越权修改"}},
            {"task_id": "tsk_1", "fields": {}},
        ],
    }
    updates = parse_updates(payload, {"m1"}, {"tsk_1"})

    assert len(updates) == 1
    assert updates[0].task_id == "tsk_1"
    assert updates[0].fields["status"] == "done"
    assert updates[0].fields["priority"] == "P1"
    assert "unknown" not in updates[0].fields


def test_parse_tasks_tolerates_updates_only_response():
    assert parse_tasks({"updates": []}, set()) == []
