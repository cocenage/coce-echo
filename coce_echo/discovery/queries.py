"""Editable search plans. Queries are suggestions, never search results."""

import sqlite3
from collections.abc import Iterable, Mapping

from .normalization import text_key
from .registry import atomic

QUERY_CATEGORIES = (
    'Брендовые', 'Коммерческие', 'Географические', 'По услугам',
    'По конкурентам', 'По отзывам', 'По городским справочникам',
)

SCHEMA = (
    """CREATE TABLE discovery_queries (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        text TEXT NOT NULL CHECK(length(trim(text)) > 0),
        text_key TEXT NOT NULL,
        origin_key TEXT NOT NULL,
        category TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
        UNIQUE(project_id, text_key),
        UNIQUE(project_id, origin_key)
    )""",
)


def generate_queries(profile: Mapping) -> list[dict]:
    """Build deterministic Russian query templates from explicitly supplied inputs."""
    name = profile.get('organization_name') or profile.get('name', '')
    city = profile.get('city', '')
    categories = profile.get('categories') or []
    services = profile.get('services') or []
    subjects = categories or services or [name]
    rows, seen = [], set()

    def add(text: str, category: str) -> None:
        text = ' '.join(text.split())
        key = text_key(text)
        if key and key not in seen:
            seen.add(key)
            rows.append(dict(text=text, category=category, enabled=True))

    def located(subject: str, area: str = '') -> str:
        parts = [subject]
        for place in (city, area):
            if place and f' {text_key(place)} ' not in f" {text_key(' '.join(parts))} ":
                parts.append(place)
        return ' '.join(parts)

    for brand in [name, *(profile.get('aliases') or [])]:
        if brand:
            add(brand, 'Брендовые')
            add(located(brand), 'Брендовые')
    for subject in subjects:
        if not subject:
            continue
        add(f'{located(subject)} цены', 'Коммерческие')
        add(f'{located(subject)} адрес', 'Географические')
        for area in (profile.get('region', ''), profile.get('geography', '')):
            if area:
                add(located(subject, area), 'Географические')
        add(f'{located(subject)} конкуренты', 'По конкурентам')
        add(f'{located(subject)} отзывы', 'По отзывам')
        add(f'{located(subject)} Яндекс Карты', 'По городским справочникам')
        add(f'{located(subject)} 2ГИС', 'По городским справочникам')
    for service in services or subjects:
        if service:
            add(f'{located(service)} услуги', 'По услугам')
    return rows


def _require_project(db: sqlite3.Connection, project_id: int) -> None:
    if db.execute('SELECT 1 FROM projects WHERE id = ?', (project_id,)).fetchone() is None:
        raise ValueError('Проект не найден.')


def list_queries(db: sqlite3.Connection, project_id: int) -> list[dict]:
    _require_project(db, project_id)
    return [dict(id=row['id'], project_id=row['project_id'], text=row['text'], category=row['category'], enabled=bool(row['enabled'])) for row in db.execute('SELECT * FROM discovery_queries WHERE project_id = ? ORDER BY id', (project_id,))]


def _validated(data: Mapping) -> tuple[str, str, str, bool]:
    text = data.get('text', '')
    if not isinstance(text, str) or not text.strip():
        raise ValueError('Введите текст поискового запроса.')
    text = ' '.join(text.split())
    category = data.get('category', QUERY_CATEGORIES[0])
    if category not in QUERY_CATEGORIES:
        raise ValueError('Неизвестная категория поискового запроса.')
    enabled = data.get('enabled', True)
    if not isinstance(enabled, bool):
        raise ValueError('Состояние запроса должно быть логическим значением.')
    return text, text_key(text), category, enabled


def _save_row(db: sqlite3.Connection, project_id: int, data: Mapping) -> int:
    text, key, category, enabled = _validated(data)
    query_id = data.get('id')
    if query_id is not None:
        existing = db.execute('SELECT id FROM discovery_queries WHERE id = ? AND project_id = ?', (query_id, project_id)).fetchone()
        if existing is None:
            raise ValueError('Запрос не найден в выбранном проекте.')
        duplicate = db.execute('SELECT id FROM discovery_queries WHERE project_id = ? AND (text_key = ? OR origin_key = ?) AND id != ?', (project_id, key, key, query_id)).fetchone()
        if duplicate is not None:
            raise ValueError('Такой поисковый запрос уже существует.')
        db.execute('UPDATE discovery_queries SET text = ?, text_key = ?, category = ?, enabled = ? WHERE id = ? AND project_id = ?', (text, key, category, enabled, query_id, project_id))
        return query_id
    duplicate = db.execute('SELECT id FROM discovery_queries WHERE project_id = ? AND (text_key = ? OR origin_key = ?)', (project_id, key, key)).fetchone()
    if duplicate is not None:
        return duplicate['id']
    cursor = db.execute('INSERT INTO discovery_queries (project_id, text, text_key, origin_key, category, enabled) VALUES (?, ?, ?, ?, ?, ?)', (project_id, text, key, key, category, enabled))
    return cursor.lastrowid


def save_queries(db: sqlite3.Connection, project_id: int, rows: Iterable[Mapping]) -> list[dict]:
    """Atomically edit owned IDs and append new queries without resetting saved work."""
    _require_project(db, project_id)
    with atomic(db):
        for row in rows:
            _save_row(db, project_id, row)
    return list_queries(db, project_id)


def save_query(db: sqlite3.Connection, project_id: int, data: Mapping, query_id: int | None = None) -> dict:
    _require_project(db, project_id)
    row = dict(data)
    if query_id is not None:
        row['id'] = query_id
    with atomic(db):
        saved_id = _save_row(db, project_id, row)
    return next(row for row in list_queries(db, project_id) if row['id'] == saved_id)
