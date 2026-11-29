"""运行配置：数据库路径等。"""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_DB_PATH = Path("data") / "tasks.db"
DB_ENV_VAR = "TODOLIST_DB_PATH"


def resolve_db_path(override: str | Path | None = None) -> Path:
    """确定数据库文件路径。

    优先级：显式参数 > 环境变量 TODOLIST_DB_PATH > 当前目录 data/tasks.db。
    相对路径按当前工作目录解析。
    """
    raw = override if override is not None else os.environ.get(DB_ENV_VAR)
    path = Path(raw) if raw else DEFAULT_DB_PATH
    path = path.expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    return path
