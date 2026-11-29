"""SQLite 连接与初始化。"""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

from todolistagent.config import resolve_db_path

SCHEMA_VERSION = 2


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
    else:
        current = int(row["version"])
        if current > SCHEMA_VERSION:
            raise RuntimeError(
                f"数据库结构版本比程序新：数据库 {current}，程序 {SCHEMA_VERSION}。"
                "请升级程序，或备份后重建。"
            )
        if current < SCHEMA_VERSION:
            # 目前的结构变更为新增表，schema.sql 已用 IF NOT EXISTS 补齐；
            # 后续若涉及改列，需要在这里追加迁移步骤。
            conn.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION,))
    conn.commit()


def open_db(path: str | Path | None = None) -> sqlite3.Connection:
    """打开（必要时创建）数据库并确保结构就绪。"""
    resolved = resolve_db_path(path)
    conn = connect(resolved)
    initialize(conn)
    return conn
