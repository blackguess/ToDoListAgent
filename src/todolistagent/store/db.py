"""SQLite 连接与初始化。"""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

from todolistagent.config import resolve_db_path

SCHEMA_VERSION = 1


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def initialize(conn: sqlite3.Connection) -> None:
    schema = (
        resources.files("todolistagent.store").joinpath("schema.sql").read_text(encoding="utf-8")
    )
    conn.executescript(schema)
    row = conn.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
    if row is None:
        conn.execute("INSERT INTO schema_version(version) VALUES (?)", (SCHEMA_VERSION,))
    elif row["version"] != SCHEMA_VERSION:
        raise RuntimeError(
            f"数据库结构版本不匹配：期望 {SCHEMA_VERSION}，实际 {row['version']}。"
            "请备份后重建，或等待迁移脚本。"
        )
    conn.commit()


def open_db(path: str | Path | None = None) -> sqlite3.Connection:
    """打开（必要时创建）数据库并确保结构就绪。"""
    resolved = resolve_db_path(path)
    conn = connect(resolved)
    initialize(conn)
    return conn
