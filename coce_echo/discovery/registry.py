"""Project-scoped organization registry and URL sources, without network access."""

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

from .normalization import normalize_url, text_key

ORGANIZATION_TYPES = ('direct', 'indirect', 'reference', 'own')
VERIFICATION_STATUSES = ('unverified', 'verified', 'rejected')
SOURCE_TYPES = ('website', 'maps', 'directory', 'social', 'catalog', 'mention')
AVAILABILITY_STATUSES = ('unchecked', 'available', 'unavailable')
_TEXT_FIELDS = ('name', 'city', 'address', 'category', 'website', 'yandex_maps', 'doublegis',
                'discovery_source', 'discovered_at', 'verification_status', 'comment', 'organization_type')


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


@contextmanager
def atomic(db: sqlite3.Connection) -> Iterator[None]:
    """Commit a standalone operation; preserve an existing caller's transaction."""
    name = 'discovery_' + uuid4().hex
    db.execute(f'SAVEPOINT {name}')
    try:
        yield
    except BaseException:
        db.execute(f'ROLLBACK TO {name}')
        db.execute(f'RELEASE {name}')
        raise
    else:
        db.execute(f'RELEASE {name}')


def _project(db: sqlite3.Connection, project_id: int) -> None:
    if db.execute('SELECT id FROM projects WHERE id=?', (project_id,)).fetchone() is None:
        raise ValueError('Проект не найден.')


def _text(value, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f'Поле {field} должно быть строкой.')
    return value.strip()


def _date(value: str, field: str) -> str:
    if value:
        try:
            datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError as error:
            raise ValueError(f'Поле {field} должно содержать дату ISO 8601.') from error
    return value


def clean_organization(data: Mapping) -> dict:
    if not isinstance(data, Mapping):
        raise ValueError('Организация должна быть объектом.')
    result = {key: _text(data.get(key, ''), key) for key in _TEXT_FIELDS}
    result['discovered_at'] = _date(result['discovered_at'], 'discovered_at') or _now()
    result['verification_status'] = result['verification_status'] or 'unverified'
    result['organization_type'] = result['organization_type'] or 'direct'
    if not result['name'] or not result['city']:
        raise ValueError('Введите название организации и город.')
    if result['verification_status'] not in VERIFICATION_STATUSES or result['organization_type'] not in ORGANIZATION_TYPES:
        raise ValueError('Некорректный статус или тип организации.')
    for field in ('website', 'yandex_maps', 'doublegis'):
        if result[field]:
            normalize_url(result[field])
    social = data.get('social_links', [])
    if not isinstance(social, list):
        raise ValueError('Социальные ссылки должны быть списком URL.')
    result['social_links'] = []
    seen = set()
    for value in social:
        url = _text(value, 'social_links')
        normalized = normalize_url(url)
        if normalized not in seen:
            result['social_links'].append(url)
            seen.add(normalized)
    return result


def clean_source(data: Mapping) -> dict:
    if not isinstance(data, Mapping):
        raise ValueError('Источник должен быть объектом.')
    original = _text(data.get('original_url', data.get('url', '')), 'original_url')
    result = {
        'original_url': original, 'normalized_url': normalize_url(original),
        'source_type': _text(data.get('source_type', 'website'), 'source_type'),
        'organization_id': data.get('organization_id'),
        'added_at': _date(_text(data.get('added_at', ''), 'added_at'), 'added_at') or _now(),
        'availability_status': _text(data.get('availability_status', 'unchecked'), 'availability_status'),
    }
    if result['source_type'] not in SOURCE_TYPES or result['availability_status'] not in AVAILABILITY_STATUSES:
        raise ValueError('Некорректный тип или статус источника.')
    if result['organization_id'] is not None and (type(result['organization_id']) is not int or result['organization_id'] < 1):
        raise ValueError('Некорректная организация источника.')
    return result


def _organization(row) -> dict:
    result = dict(row)
    result['social_links'] = json.loads(result['social_links'])
    return result


def list_organizations(db: sqlite3.Connection, project_id: int) -> list[dict]:
    return [_organization(row) for row in db.execute('SELECT * FROM discovery_organizations WHERE project_id=? ORDER BY id', (project_id,))]


def list_sources(db: sqlite3.Connection, project_id: int) -> list[dict]:
    return [dict(row) for row in db.execute('SELECT * FROM discovery_sources WHERE project_id=? ORDER BY id', (project_id,))]


def list_events(db: sqlite3.Connection, project_id: int) -> list[dict]:
    return [dict(row) for row in db.execute('SELECT * FROM discovery_journal WHERE project_id=? ORDER BY id DESC', (project_id,))]


def log_event(db: sqlite3.Connection, project_id: int, action: str, details) -> None:
    _project(db, project_id)
    action = _text(action, 'action')
    if not action:
        raise ValueError('Укажите действие журнала.')
    if not isinstance(details, str):
        details = json.dumps(details, ensure_ascii=False)
    with atomic(db):
        db.execute('INSERT INTO discovery_journal(project_id, created_at, action, details) VALUES (?, ?, ?, ?)',
                   (project_id, _now(), action, details))


def _get_organization(db, project_id, organization_id) -> dict:
    row = db.execute('SELECT * FROM discovery_organizations WHERE project_id=? AND id=?', (project_id, organization_id)).fetchone()
    if row is None:
        raise ValueError('Организация не найдена в выбранном проекте.')
    return _organization(row)


def _urls(data: Mapping) -> list[tuple[str, str]]:
    return ([(data[key], kind) for key, kind in (('website', 'website'), ('yandex_maps', 'maps'), ('doublegis', 'maps')) if data.get(key)]
            + [(url, 'social') for url in data.get('social_links', [])])


def find_duplicates(db: sqlite3.Connection, project_id: int, data: Mapping) -> list[dict]:
    """Return candidates only. Matching never mutates or merges organizations."""
    candidate_urls = {normalize_url(url) for url, _ in _urls(data)}
    sources = list_sources(db, project_id)
    results = []
    for org in list_organizations(db, project_id):
        if org['id'] == data.get('id'):
            continue
        reasons = []
        known_urls = {normalize_url(url) for url, _ in _urls(org)}
        known_urls.update(s['normalized_url'] for s in sources if s['organization_id'] == org['id'])
        if candidate_urls & known_urls:
            reasons.append('Совпадает URL')
        if (text_key(data.get('name', '')) and text_key(data.get('name', '')) == text_key(org['name'])
                and text_key(data.get('city', '')) == text_key(org['city'])):
            reasons.append('Совпадают название и город')
        if (text_key(data.get('address', '')) and text_key(data.get('address', '')) == text_key(org['address'])
                and text_key(data.get('city', '')) == text_key(org['city'])):
            reasons.append('Совпадают адрес и город')
        if reasons:
            results.append({**org, 'reason': '; '.join(reasons)})
    return results


def save_organization(db: sqlite3.Connection, project_id: int, data: Mapping, organization_id: int | None = None) -> int:
    with atomic(db):
        _project(db, project_id)
        previous = _get_organization(db, project_id, organization_id) if organization_id is not None else {}
        values = clean_organization({**previous, **data})
        stored = {**values, 'social_links': json.dumps(values['social_links'], ensure_ascii=False)}
        if organization_id is None:
            keys = ['project_id', *stored]
            cursor = db.execute(f'INSERT INTO discovery_organizations ({", ".join(keys)}) VALUES ({", ".join("?" for _ in keys)})', (project_id, *stored.values()))
            organization_id = cursor.lastrowid
        else:
            db.execute(f'UPDATE discovery_organizations SET {", ".join(key + "=?" for key in stored)} WHERE project_id=? AND id=?', (*stored.values(), project_id, organization_id))
        for url, kind in _urls(values):
            existing = db.execute('SELECT id, organization_id FROM discovery_sources WHERE project_id=? AND normalized_url=?', (project_id, normalize_url(url))).fetchone()
            if existing is None:
                save_source(db, project_id, {'original_url': url, 'source_type': kind, 'organization_id': organization_id})
            elif existing['organization_id'] is None:
                save_source(db, project_id, {'organization_id': organization_id}, source_id=existing['id'])
            elif existing['organization_id'] != organization_id:
                log_event(db, project_id, 'shared_source', {'organization_id': organization_id, 'source_id': existing['id'], 'linked_organization_id': existing['organization_id']})
        log_event(db, project_id, 'organization_updated' if previous else 'organization_created', {'organization_id': organization_id})
    return organization_id


def save_source(db: sqlite3.Connection, project_id: int, data: Mapping, source_id: int | None = None) -> int:
    with atomic(db):
        _project(db, project_id)
        previous = {}
        if source_id is not None:
            row = db.execute('SELECT * FROM discovery_sources WHERE project_id=? AND id=?', (project_id, source_id)).fetchone()
            if row is None:
                raise ValueError('Источник не найден в выбранном проекте.')
            previous = dict(row)
        values = clean_source({**previous, **data})
        if values['organization_id'] is not None:
            _get_organization(db, project_id, values['organization_id'])
        existing = db.execute('SELECT id, organization_id FROM discovery_sources WHERE project_id=? AND normalized_url=?', (project_id, values['normalized_url'])).fetchone()
        if existing is not None and existing['id'] != source_id:
            if source_id is not None or (values['organization_id'] is not None and existing['organization_id'] not in (None, values['organization_id'])):
                raise ValueError('Этот URL уже сохранён; изменение связи требует явного редактирования или объединения.')
            return existing['id']
        if source_id is None:
            keys = ['project_id', *values]
            cursor = db.execute(f'INSERT INTO discovery_sources ({", ".join(keys)}) VALUES ({", ".join("?" for _ in keys)})', (project_id, *values.values()))
            source_id = cursor.lastrowid
        else:
            db.execute(f'UPDATE discovery_sources SET {", ".join(key + "=?" for key in values)} WHERE project_id=? AND id=?', (*values.values(), project_id, source_id))
        log_event(db, project_id, 'source_updated' if previous else 'source_created', {'source_id': source_id})
    return source_id


def merge_organizations(db: sqlite3.Connection, project_id: int, target_id: int, source_id: int) -> int:
    if target_id == source_id:
        raise ValueError('Выберите две разные организации.')
    with atomic(db):
        target = _get_organization(db, project_id, target_id)
        source = _get_organization(db, project_id, source_id)
        combined = dict(target)
        notes = [target['comment']]
        if source['comment'] and source['comment'] != target['comment']:
            notes.append(source['comment'])
        conflicts = []
        for field in _TEXT_FIELDS:
            if field == 'comment':
                continue
            if not target[field] and source[field]:
                combined[field] = source[field]
            elif source[field] and target[field] != source[field]:
                conflicts.append(f'{field}: {source[field]}')
        combined['social_links'] = target['social_links'] + source['social_links']
        if conflicts:
            notes.append(f'Объединено с организацией #{source_id}:\n' + '\n'.join(conflicts))
        combined['comment'] = '\n\n'.join(note for note in notes if note)
        db.execute('UPDATE discovery_sources SET organization_id=? WHERE project_id=? AND organization_id=?', (target_id, project_id, source_id))
        save_organization(db, project_id, combined, target_id)
        db.execute('DELETE FROM discovery_organizations WHERE project_id=? AND id=?', (project_id, source_id))
        log_event(db, project_id, 'organizations_merged', {'target_id': target_id, 'source_id': source_id, 'source_snapshot': source})
    return target_id
