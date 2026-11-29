from todolistagent.channels.generic import import_conversation, parse_text
from todolistagent.core.tasks import TaskService
from todolistagent.extraction.models import ExtractedTask
from todolistagent.extraction.service import apply_extraction, extract_conversation
from todolistagent.util import parse_datetime

SAMPLE = """# 会话: 测试群
[2026-11-25 10:00] 张三: 周五前把方案发我
"""


def _setup(conn):
    conversation = parse_text(SAMPLE, default_title="x", external_id="conv-x")
    return import_conversation(conn, conversation).conversation_id


def _fake_extractor(conversation, messages):
    return [
        ExtractedTask(
            title="发方案",
            description="来自 张三",
            due_at=parse_datetime("2026-11-27 18:00"),
            priority="P1",
            evidence=[messages[0]["id"]],
            confidence=0.9,
        )
    ]


def test_extract_and_apply_links_source(conn):
    conversation_id = _setup(conn)
    run = extract_conversation(conn, conversation_id, extractor=_fake_extractor)

    assert run.engine == "custom"
    assert len(run.proposals) == 1
    assert run.duplicates == []

    created = apply_extraction(conn, conversation_id, run.proposals)
    assert len(created) == 1
    assert created[0].created_by == "agent"

    sources = TaskService(conn).sources_for(created[0].id)
    assert len(sources) == 1
    assert sources[0]["conversation_id"] == conversation_id
    assert sources[0]["title"] == "测试群"


def test_second_extract_is_deduped(conn):
    conversation_id = _setup(conn)
    first = extract_conversation(conn, conversation_id, extractor=_fake_extractor)
    apply_extraction(conn, conversation_id, first.proposals)

    second = extract_conversation(conn, conversation_id, extractor=_fake_extractor)
    assert second.proposals == []
    assert len(second.duplicates) == 1


def test_rules_fallback_without_llm(conn):
    conversation_id = _setup(conn)
    run = extract_conversation(conn, conversation_id, engine="rules")

    assert run.engine == "rules"
    assert len(run.proposals) == 1
    assert run.proposals[0].evidence
