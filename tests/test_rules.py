from todolistagent.extraction.rules import extract_by_rules, parse_due
from todolistagent.util import local_tz, parse_datetime


def _now():
    return parse_datetime("2026-11-25 10:00")  # 周三


def test_parse_due_weekday():
    due = parse_due("周五前把方案发我", now=_now())
    assert due is not None
    local = due.astimezone(local_tz())
    assert (local.month, local.day, local.hour) == (11, 27, 18)


def test_parse_due_absolute_date():
    due = parse_due("2026-12-01 18:00 之前提交", now=_now())
    assert due is not None
    local = due.astimezone(local_tz())
    assert (local.year, local.month, local.day, local.hour) == (2026, 12, 1, 18)


def test_parse_due_none():
    assert parse_due("天气不错", now=_now()) is None


def test_extract_by_rules_ignores_chatter():
    messages = [
        {"id": "m1", "sender": "张三", "content": "在吗", "sent_at": _now()},
        {"id": "m2", "sender": "张三", "content": "周五前把方案发我", "sent_at": _now()},
    ]
    tasks = extract_by_rules(messages, now=_now())

    assert len(tasks) == 1
    assert tasks[0].title == "周五前把方案发我"
    assert tasks[0].evidence == ["m2"]
    assert tasks[0].due_at is not None


def test_extract_by_rules_dedupes_same_title():
    messages = [
        {"id": "m1", "sender": "张三", "content": "记得提交周报", "sent_at": _now()},
        {"id": "m2", "sender": "李四", "content": "记得提交周报", "sent_at": _now()},
    ]
    tasks = extract_by_rules(messages, now=_now())
    assert len(tasks) == 1
