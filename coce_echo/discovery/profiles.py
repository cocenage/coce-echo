"""Project-owned research inputs; no inferred business facts."""

import json
import sqlite3
from collections.abc import Mapping

from .normalization import normalize_url, text_key

SCHEMA = (
    """CREATE TABLE discovery_profiles (
        project_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
        organization_name TEXT NOT NULL,
        aliases TEXT NOT NULL DEFAULT '[]',
        city TEXT NOT NULL,
        region TEXT NOT NULL DEFAULT '',
        categories TEXT NOT NULL DEFAULT '[]',
        services TEXT NOT NULL DEFAULT '[]',
        website TEXT NOT NULL DEFAULT '',
        yandex_maps TEXT NOT NULL DEFAULT '',
        doublegis TEXT NOT NULL DEFAULT '',
        geography TEXT NOT NULL DEFAULT ''
    )""",
)

LIST_FIELDS = ('aliases', 'categories', 'services')
TEXT_FIELDS = ('organization_name', 'city', 'region', 'geography')
URL_FIELDS = ('website', 'yandex_maps', 'doublegis')


def get_profile(db: sqlite3.Connection, project_id: int) -> dict:
    project = db.execute('SELECT name, city FROM projects WHERE id = ?', (project_id,)).fetchone()
    if project is None:
        raise ValueError('Проект не найден.')
    stored = db.execute('SELECT * FROM discovery_profiles WHERE project_id = ?', (project_id,)).fetchone()
    if stored is None:
        return dict(name=project['name'], organization_name=project['name'], aliases=[], city=project['city'], region='', categories=[], services=[], website='', yandex_maps='', doublegis='', geography='')
    result = dict(stored)
    result.pop('project_id')
    result['name'] = project['name']
    for field in LIST_FIELDS:
        result[field] = json.loads(result[field])
    return result


def _items(value, field: str) -> list[str]:
    if not isinstance(value, (list, tuple)) or any(not isinstance(item, str) for item in value):
        raise ValueError(f'Поле «{field}» должно содержать список строк.')
    result, seen = [], set()
    for item in value:
        item = ' '.join(item.split())
        key = text_key(item)
        if key and key not in seen:
            seen.add(key)
            result.append(item)
    return result


def save_profile(db: sqlite3.Connection, project_id: int, data: Mapping) -> dict:
    values = {**get_profile(db, project_id), **data}
    for field in TEXT_FIELDS:
        if not isinstance(values[field], str):
            raise ValueError(f'Поле «{field}» должно быть строкой.')
        values[field] = values[field].strip()
    if not values['organization_name'] or not values['city']:
        raise ValueError('Введите название организации и город.')
    for field in LIST_FIELDS:
        values[field] = json.dumps(_items(values[field], field), ensure_ascii=False)
    for field in URL_FIELDS:
        value = values[field]
        if not isinstance(value, str):
            raise ValueError(f'Поле «{field}» должно содержать URL.')
        values[field] = normalize_url(value) if value.strip() else ''
    fields = (*TEXT_FIELDS, *LIST_FIELDS, *URL_FIELDS)
    placeholders = ', '.join('?' for _ in fields)
    updates = ', '.join(f'{field}=excluded.{field}' for field in fields)
    with db:
        db.execute(f'INSERT INTO discovery_profiles (project_id, {", ".join(fields)}) VALUES (?, {placeholders}) ON CONFLICT(project_id) DO UPDATE SET {updates}', (project_id, *(values[field] for field in fields)))
    return get_profile(db, project_id)
