import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from coce_echo import database, projects


def test_first_start_seeds_one_active_project(tmp_path):
    path = tmp_path / "nested" / "db.sqlite3"
    for _ in range(2):
        with database.open_database(path) as db:
            only, = projects.list_projects(db)
            assert (only.name, only.city) == ("Fitnes Sfera", "Пыть-Ях")
            assert projects.active_project_id(db) == only.id
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_create_edit_and_switch_survive_restart(tmp_path):
    path = tmp_path / "db.sqlite3"
    with database.open_database(path) as db:
        first = projects.active_project_id(db)
        second = projects.create_project(db, "  Второй  ", "  Пермь  ")
        assert projects.active_project_id(db) == second
        assert projects.list_projects(db)[1].city == "Пермь"
        projects.update_project(db, first, "Новое название", "Сургут")
        projects.switch_project(db, first)
    with database.open_database(path) as db:
        assert projects.active_project_id(db) == first
        assert [(p.name, p.city) for p in projects.list_projects(db)] == [
            ("Новое название", "Сургут"), ("Второй", "Пермь")
        ]


@pytest.mark.parametrize(("name", "city"), [(" \t", "Омск"), ("Зал", "  ")])
def test_invalid_input_preserves_saved_project(tmp_path, name, city):
    with database.open_database(tmp_path / "db") as db:
        original = projects.list_projects(db)
        with pytest.raises(ValueError):
            projects.create_project(db, name, city)
        with pytest.raises(ValueError):
            projects.update_project(db, original[0].id, name, city)
        assert projects.list_projects(db) == original
        assert projects.active_project_id(db) == original[0].id


def test_missing_project_preserves_selection(tmp_path):
    with database.open_database(tmp_path / "db") as db:
        active = projects.active_project_id(db)
        with pytest.raises(ValueError):
            projects.switch_project(db, active + 99)
        with pytest.raises(ValueError):
            projects.update_project(db, active + 99, "Зал", "Омск")
        assert projects.active_project_id(db) == active


def test_newer_schema_is_left_intact(tmp_path):
    path = tmp_path / "db"
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA user_version = 999")
    conn.close()
    with pytest.raises(database.SchemaError):
        with database.open_database(path):
            pytest.fail("Opened a newer database")
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 999
        assert conn.execute("SELECT name FROM sqlite_schema").fetchall() == []
    conn.close()


def test_failed_upgrade_rolls_back_and_can_be_retried(tmp_path, monkeypatch):
    path = tmp_path / "db"
    with database.open_database(path) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
    statements = ("CREATE TABLE upgrade_probe (value TEXT)", "INVALID STATEMENT")
    monkeypatch.setattr(database, "MIGRATIONS", (*database.MIGRATIONS, statements))
    with pytest.raises(sqlite3.OperationalError):
        with database.open_database(path):
            pytest.fail("Incomplete migration succeeded")
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == version
        assert conn.execute("SELECT name FROM sqlite_schema WHERE name='upgrade_probe'").fetchone() is None
    conn.close()
    monkeypatch.setattr(database, "MIGRATIONS", (*database.MIGRATIONS[:-1], statements[:1]))
    with database.open_database(path) as db:
        assert db.execute("SELECT * FROM upgrade_probe").fetchall() == []
        assert db.execute("PRAGMA user_version").fetchone()[0] == version + 1
        assert projects.list_projects(db)[0].name == "Fitnes Sfera"


def test_parallel_first_start_seeds_once(tmp_path):
    def start(_):
        with database.open_database(tmp_path / "db") as db:
            return projects.active_project_id(db)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(start, range(8)))) == 1
    with database.open_database(tmp_path / "db") as db:
        assert len(projects.list_projects(db)) == 1
