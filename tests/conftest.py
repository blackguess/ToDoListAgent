import shutil
import uuid
from pathlib import Path

import pytest

from todolistagent.store.db import open_db


@pytest.fixture
def workdir():
    """仓库内的临时工作目录。

    不使用 pytest 的 tmp_path：它以 0o700 创建目录，在受限环境里会导致
    目录不可读。这里用默认权限创建，并在用例结束后清理。
    """
    base = Path.cwd() / ".test-tmp"
    base.mkdir(parents=True, exist_ok=True)
    path = base / uuid.uuid4().hex
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def conn(workdir):
    connection = open_db(workdir / "test.db")
    yield connection
    connection.close()
