from todolistagent.channels.generic import import_conversation, parse_text
from todolistagent.core.models import Status
from todolistagent.core.tasks import TaskService
from todolistagent.extraction.models import ExtractedTask, ExtractionRun, TaskUpdate
from todolistagent.extraction.service import (
    _filter_locked_updates,
    apply_run,
    extract_conversation,
)
from todolistagent.util import parse_datetime

BASE = """# 会话: 增量测试
[2026-11-25 10:00] 张三: 周五前把方案发我
"""

EXTENDED = BASE + "[2026-11-25 11:00] 李四: 另外把预算表也带上\n"


class _RecordingExtractor:
    def __init__(self):
        self.calls: list[int] = []

    def __call__(self, conversation, messages):
        self.calls.append(len(messages))
        first = messages[0]
        return [
            ExtractedTask(
                title=f"任务-{first['content'][:8]}",
                evidence=[first["id"]],
                confidence=0.8,
            )
        ]


def _conversation_id(conn, text, external_id="conv-inc"):
    conversation = parse_text(text, default_title="x", external_id=external_id)
    return import_conversation(conn, conversation).conversation_id


def test_incremental_extraction_only_new_messages(conn):
    conversation_id = _conversation_id(conn, BASE)
    extractor = _RecordingExtractor()

    first = extract_conversation(conn, conversation_id, extractor=extractor)
    apply_run(conn, first)
    assert extractor.calls == [1]

    _conversation_id(conn, EXTENDED)
    second = extract_conversation(conn, conversation_id, extractor=extractor)

    assert extractor.calls == [1, 1]
    assert len(second.message_ids) == 1
    assert len(second.proposals) == 1


def test_update_respects_locked_fields(conn):
    conversation_id = _conversation_id(conn, BASE)
    created = apply_run(
        conn, extract_conversation(conn, conversation_id, extractor=_RecordingExtractor())
    )
    task = created.created[0]

    service = TaskService(conn)
    service.update(task.id, {"description": "人工补充"}, actor="user")
    assert "description" in service.locked_fields(task.id)

    run = ExtractionRun(
        conversation_id=conversation_id,
        engine="custom",
        updates=[
            TaskUpdate(
                task_id=task.id,
                fields={"description": "agent 想覆盖", "priority": "P0"},
                confidence=0.9,
            )
        ],
    )
    result = apply_run(conn, run)

    refreshed = service.get(task.id)
    assert refreshed.description == "人工补充"
    assert refreshed.priority is not None
    assert refreshed.priority.value == "P0"
    assert any(item.id == task.id for item in result.updated)


def test_update_can_change_status(conn):
    conversation_id = _conversation_id(conn, BASE)
    created = apply_run(
        conn, extract_conversation(conn, conversation_id, extractor=_RecordingExtractor())
    )
    task = created.created[0]

    run = ExtractionRun(
        conversation_id=conversation_id,
        engine="custom",
        updates=[TaskUpdate(task_id=task.id, fields={"status": "done"})],
    )
    apply_run(conn, run)

    assert TaskService(conn).get(task.id).status is Status.DONE


def test_locked_fields_are_filtered_from_updates(conn):
    conversation_id = _conversation_id(conn, BASE)
    created = apply_run(
        conn, extract_conversation(conn, conversation_id, extractor=_RecordingExtractor())
    )
    task = created.created[0]
    service = TaskService(conn)
    service.update(task.id, {"due_at": parse_datetime("2026-12-10 18:00")}, actor="user")

    kept, skipped = _filter_locked_updates(
        conn,
        [
            TaskUpdate(
                task_id=task.id,
                fields={"due_at": parse_datetime("2026-12-07 18:00"), "priority": "P0"},
            )
        ],
    )
    assert skipped == 0
    assert set(kept[0].fields) == {"priority"}

    kept, skipped = _filter_locked_updates(
        conn,
        [TaskUpdate(task_id=task.id, fields={"due_at": parse_datetime("2026-12-11 18:00")})],
    )
    assert kept == []
    assert skipped == 1


def test_apply_run_does_not_report_locked_only_update(conn):
    conversation_id = _conversation_id(conn, BASE)
    created = apply_run(
        conn, extract_conversation(conn, conversation_id, extractor=_RecordingExtractor())
    )
    task = created.created[0]
    service = TaskService(conn)
    service.update(task.id, {"due_at": parse_datetime("2026-12-10 18:00")}, actor="user")

    result = apply_run(
        conn,
        ExtractionRun(
            conversation_id=conversation_id,
            engine="custom",
            updates=[
                TaskUpdate(task_id=task.id, fields={"due_at": parse_datetime("2026-12-11 18:00")})
            ],
        ),
    )

    assert result.updated == []
    assert service.get(task.id).due_at == parse_datetime("2026-12-10 18:00")
