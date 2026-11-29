"""时间、ID 等通用工具。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime


def now() -> datetime:
    """当前时间（UTC，带时区）。"""
    return datetime.now(UTC)


def local_tz():
    """本机时区。"""
    return datetime.now().astimezone().tzinfo


def to_db(value: datetime | None) -> str | None:
    """把 datetime 规范化为 UTC ISO 字符串，用于入库。"""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=local_tz())
    return value.astimezone(UTC).isoformat(timespec="seconds")


def from_db(value: str | None) -> datetime | None:
    """解析入库的 ISO 字符串。"""
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def parse_datetime(value: str) -> datetime:
    """解析用户输入的时间，按本机时区理解，返回 UTC。

    支持 ``2026-12-01``、``2026-12-01 18:00`` 以及带时区的 ISO 格式。
    """
    text = value.strip()
    if not text:
        raise ValueError("时间不能为空")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"无法解析时间 {value!r}，支持 2026-12-01 或 2026-12-01 18:00") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=local_tz())
    return parsed.astimezone(UTC)


def format_datetime(value: datetime | None, *, date_only_if_midnight: bool = False) -> str:
    """按本机时区展示时间。"""
    if value is None:
        return "-"
    local = value.astimezone(local_tz())
    if date_only_if_midnight and local.hour == 0 and local.minute == 0:
        return local.strftime("%Y-%m-%d")
    return local.strftime("%Y-%m-%d %H:%M")


def new_id(prefix: str) -> str:
    """生成带前缀的短 ID，例如 ``tsk_1a2b3c4d5e``。"""
    return f"{prefix}_{uuid.uuid4().hex[:10]}"
