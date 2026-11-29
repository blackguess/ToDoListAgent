import pytest

from todolistagent.channels.generic import import_conversation, parse_text

SAMPLE = """# 会话: 产品讨论
[2026-11-29 10:00] 张三: 周五前把方案发我
[2026-11-29 10:05] 李四: 收到，周四给初稿
"""


def test_parse_text():
    conversation = parse_text(SAMPLE, default_title="忽略", external_id="conv-1")

    assert conversation.title == "产品讨论"
    assert [message.sender for message in conversation.messages] == ["张三", "李四"]
    assert conversation.participants == ["张三", "李四"]
    assert conversation.messages[0].content == "周五前把方案发我"


def test_parse_multiline_message():
    text = """# 会话: 长消息
[2026-11-29 10:00] 张三: 第一行
第二行继续
"""
    conversation = parse_text(text, default_title="x", external_id="conv-2")

    assert len(conversation.messages) == 1
    assert conversation.messages[0].content == "第一行\n第二行继续"


def test_parse_rejects_empty():
    with pytest.raises(ValueError):
        parse_text("没有消息", default_title="x", external_id="conv-3")


def test_import_is_idempotent(conn):
    conversation = parse_text(SAMPLE, default_title="x", external_id="conv-4")

    first = import_conversation(conn, conversation)
    assert first.added == 2
    assert first.skipped == 0

    second = import_conversation(conn, conversation)
    assert second.added == 0
    assert second.skipped == 2
    assert second.conversation_id == first.conversation_id


def test_incremental_import_adds_only_new_messages(conn):
    conversation = parse_text(SAMPLE, default_title="x", external_id="conv-5")
    import_conversation(conn, conversation)

    extended = SAMPLE + "[2026-11-29 11:00] 张三: 另外把预算表也带上\n"
    updated = parse_text(extended, default_title="x", external_id="conv-5")
    result = import_conversation(conn, updated)

    assert result.added == 1
    row = conn.execute(
        "SELECT COUNT(*) AS count FROM messages WHERE conversation_id = ?",
        (result.conversation_id,),
    ).fetchone()
    assert row["count"] == 3
