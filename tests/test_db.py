from todolistagent.store.db import open_db


def test_upgrade_v1_database_adds_new_tables(workdir):
    path = workdir / "old.db"
    conn = open_db(path)
    conn.execute("DROP TABLE extracted_messages")
    conn.execute("DROP TABLE task_evidence")
    conn.execute("UPDATE schema_version SET version = 1")
    conn.commit()
    conn.close()

    reopened = open_db(path)
    try:
        version = reopened.execute("SELECT version FROM schema_version").fetchone()["version"]
        names = {
            row["name"]
            for row in reopened.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
    finally:
        reopened.close()

    assert version == 2
    assert {"extracted_messages", "task_evidence"} <= names
