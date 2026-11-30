import sqlite3

from coce_echo.database import open_database
from coce_echo.migrations import MIGRATIONS


def test_upgrade_foundation_preserves_user_data(tmp_path):
    path = tmp_path / "old.sqlite3"
    db = sqlite3.connect(path)
    for statement in MIGRATIONS[0]:
        db.execute(statement)
    db.execute("UPDATE projects SET name='Правки пользователя', city='Омск' WHERE id=1")
    db.execute("INSERT INTO projects VALUES(2,'Второй','Тюмень')")
    db.execute("UPDATE workspace SET active_project_id=2")
    db.execute("PRAGMA user_version=1")
    db.commit()
    db.close()
    with open_database(path) as upgraded:
        assert [tuple(r) for r in upgraded.execute("SELECT * FROM projects ORDER BY id")] == [(1,"Правки пользователя","Омск"),(2,"Второй","Тюмень")]
        assert upgraded.execute("SELECT active_project_id FROM workspace").fetchone()[0] == 2
        assert upgraded.execute("PRAGMA foreign_key_check").fetchall() == []
        assert upgraded.execute("SELECT count(*) FROM discovery_organizations").fetchone()[0] == 0
