"""规则抽取：没有 LLM 或 LLM 失败时的兜底。

规则只做粗略识别：命中待办关键词的消息生成一条任务，尽量解析日期与时间。
准确率有限，结果置信度标为 0.35，便于人工筛选。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from todolistagent.extraction.models import ExtractedTask
from todolistagent.util import local_tz
from todolistagent.util import now as now_utc

_HINTS = (
    "记得",
    "别忘",
    "之前",
    "截止",
    "deadline",
    "发我",
    "提交",
    "评审",
    "安排",
    "确认",
    "准备",
    "跟进",
    "处理",
    "回复",
    "更新",
    "待办",
    "todo",
    "需要",
    "必须",
    "完成",
)

_ABS_DATE = re.compile(
    r"(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})日?"
    r"(?:[ T]*(上午|下午|晚上)?\s*(\d{1,2})[点:：](\d{1,2})?)?"
)
_MONTH_DAY = re.compile(r"(\d{1,2})月(\d{1,2})日")
_REL_DAY = re.compile(r"(今天|明天|后天)")
_REL_WEEK = re.compile(r"(本周|下周|这周|周)([一二三四五六日天])")
_TIME = re.compile(r"(上午|下午|晚上)?\s*(\d{1,2})[点:：](\d{1,2})?")

_WEEKDAYS = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}


def _as_utc(local_naive: datetime) -> datetime:
    return local_naive.replace(tzinfo=local_tz()).astimezone(UTC)


def _apply_time(base: datetime, period: str | None, hour: str, minute: str | None) -> datetime:
    value = int(hour)
    if period in {"下午", "晚上"} and value < 12:
        value += 12
    return base.replace(hour=min(value, 23), minute=int(minute or 0), second=0, microsecond=0)


def parse_due(text: str, now: datetime | None = None) -> datetime | None:
    """从文本中解析截止时间，返回 UTC；解析不到返回 None。"""
    current = (now or now_utc()).astimezone(local_tz())

    match = _ABS_DATE.search(text)
    if match:
        year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
        try:
            base = current.replace(year=year, month=month, day=day)
        except ValueError:
            return None
        if match.group(5):
            base = _apply_time(base, match.group(4), match.group(5), match.group(6))
        else:
            base = base.replace(hour=18, minute=0)
        return _as_utc(base)

    month_day = _MONTH_DAY.search(text)
    if month_day:
        month, day = int(month_day.group(1)), int(month_day.group(2))
        try:
            base = current.replace(month=month, day=day)
        except ValueError:
            return None
        if base.date() < current.date():
            try:
                base = base.replace(year=base.year + 1)
            except ValueError:
                return None
        time_match = _TIME.search(text)
        if time_match and time_match.group(2):
            base = _apply_time(base, time_match.group(1), time_match.group(2), time_match.group(3))
        else:
            base = base.replace(hour=18, minute=0)
        return _as_utc(base)

    day_match = _REL_DAY.search(text)
    if day_match:
        offset = {"今天": 0, "明天": 1, "后天": 2}[day_match.group(1)]
        base = (current + timedelta(days=offset)).replace(
            hour=18, minute=0, second=0, microsecond=0
        )
        time_match = _TIME.search(text)
        if time_match and time_match.group(2):
            base = _apply_time(base, time_match.group(1), time_match.group(2), time_match.group(3))
        return _as_utc(base)

    week_match = _REL_WEEK.search(text)
    if week_match:
        prefix, weekday = week_match.group(1), week_match.group(2)
        delta = _WEEKDAYS[weekday] - current.weekday()
        if prefix == "下周" or delta < 0:
            delta += 7
        base = (current + timedelta(days=delta)).replace(hour=18, minute=0, second=0, microsecond=0)
        time_match = _TIME.search(text)
        if time_match and time_match.group(2):
            base = _apply_time(base, time_match.group(1), time_match.group(2), time_match.group(3))
        return _as_utc(base)

    return None


def _title_from(content: str) -> str:
    text = content.strip()
    for prefix in ("请记得", "记得", "请", "麻烦", "别忘了"):
        if text.startswith(prefix):
            text = text[len(prefix) :].lstrip("，,：: ")
            break
    text = text.strip("。！!？? ")
    if len(text) > 40:
        text = text[:40] + "…"
    return text


def extract_by_rules(
    messages: list[dict],
    *,
    now: datetime | None = None,
    limit: int = 20,
) -> list[ExtractedTask]:
    results: list[ExtractedTask] = []
    seen: set[str] = set()
    for message in messages:
        content = str(message.get("content", "")).strip()
        if len(content) < 4:
            continue
        lowered = content.lower()
        if not any(hint in lowered for hint in _HINTS):
            continue
        title = _title_from(content)
        key = re.sub(r"\s+", "", title).lower()
        if not key or key in seen:
            continue
        seen.add(key)
        results.append(
            ExtractedTask(
                title=title,
                description=f"来自 {message.get('sender', '')} 的消息",
                due_at=parse_due(content, now),
                priority=None,
                evidence=[str(message.get("id", ""))],
                confidence=0.35,
            )
        )
        if len(results) >= limit:
            break
    return results
