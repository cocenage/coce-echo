import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class Project:
    id: int
    name: str
    city: str


def _fields(name: str, city: str) -> tuple[str, str]:
    name, city = name.strip(), city.strip()
    if not name or not city:
        raise ValueError("Введите название проекта и город.")
    return name, city


def list_projects(db: sqlite3.Connection) -> list[Project]:
    rows = db.execute("SELECT id, name, city FROM projects ORDER BY id")
    return [Project(**row) for row in rows]


def active_project_id(db: sqlite3.Connection) -> int:
    return db.execute("SELECT active_project_id FROM workspace WHERE id = 1").fetchone()[0]


def create_project(db: sqlite3.Connection, name: str, city: str) -> int:
    with db:
        cursor = db.execute("INSERT INTO projects (name, city) VALUES (?, ?)", _fields(name, city))
        project_id = cursor.lastrowid
        db.execute("UPDATE workspace SET active_project_id = ? WHERE id = 1", (project_id,))
    return project_id


def update_project(db: sqlite3.Connection, project_id: int, name: str, city: str) -> None:
    with db:
        cursor = db.execute(
            "UPDATE projects SET name = ?, city = ? WHERE id = ?",
            (*_fields(name, city), project_id),
        )
        if cursor.rowcount == 0:
            raise ValueError("Проект не найден.")


def switch_project(db: sqlite3.Connection, project_id: int) -> None:
    with db:
        cursor = db.execute(
            """UPDATE workspace SET active_project_id = ?
               WHERE id = 1 AND EXISTS (SELECT 1 FROM projects WHERE id = ?)""",
            (project_id, project_id),
        )
        if cursor.rowcount == 0:
            raise ValueError("Проект не найден.")
