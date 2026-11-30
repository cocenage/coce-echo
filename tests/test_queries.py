import sqlite3

import pytest

from coce_echo.discovery import profiles, queries


@pytest.fixture
def db(tmp_path):
    with sqlite3.connect(tmp_path / 'research.db') as connection:
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys = ON')
        connection.execute('CREATE TABLE projects (id INTEGER PRIMARY KEY, name TEXT, city TEXT)')
        connection.executemany('INSERT INTO projects VALUES (?, ?, ?)', [(1, 'Fitnes Sfera', 'Пыть-Ях'), (2, 'Другой', 'Омск')])
        for statement in (*profiles.SCHEMA, *queries.SCHEMA):
            connection.execute(statement)
        yield connection


def test_profile_defaults_and_saved_fields_are_project_scoped(db):
    default = profiles.get_profile(db, 1)
    assert default['organization_name'] == 'Fitnes Sfera'
    assert default['city'] == 'Пыть-Ях'
    assert default['services'] == []
    saved = profiles.save_profile(db, 1, {**default, 'organization_name': ' Сфера ', 'aliases': ['СФЕРА', 'Сфера', 'Фитнес'], 'website': 'https://example.org/', 'categories': ['Фитнес-клуб'], 'services': ['Йога']})
    assert saved['organization_name'] == 'Сфера'
    assert saved['aliases'] == ['СФЕРА', 'Фитнес']
    assert profiles.get_profile(db, 1)['services'] == ['Йога']
    assert profiles.get_profile(db, 2)['organization_name'] == 'Другой'
    with pytest.raises(ValueError):
        profiles.get_profile(db, 999)


@pytest.mark.parametrize('change', [{'organization_name': ' '}, {'city': ''}, {'website': 'javascript:alert(1)'}, {'services': [1]}])
def test_invalid_profile_does_not_change_saved_values(db, change):
    original = profiles.save_profile(db, 1, profiles.get_profile(db, 1))
    with pytest.raises(ValueError):
        profiles.save_profile(db, 1, {**original, **change})
    assert profiles.get_profile(db, 1) == original


def test_generate_queries_uses_profile_and_seven_categories():
    profile = {'organization_name': 'Сфера', 'aliases': ['СФЕРА', 'Ёлка', 'елка'], 'city': 'Пыть-Ях', 'region': 'Югра', 'categories': ['Фитнес-клуб'], 'services': ['Йога'], 'geography': 'Центр'}
    generated = queries.generate_queries(profile)
    assert {row['category'] for row in generated} == set(queries.QUERY_CATEGORIES)
    assert all(row['enabled'] is True for row in generated)
    assert any('Йога' in row['text'] and 'Пыть-Ях' in row['text'] for row in generated)
    assert len({row['text'].casefold().replace('ё', 'е') for row in generated}) == len(generated)


def test_generate_queries_does_not_repeat_city_inside_geography():
    profile = {'organization_name': 'Зал', 'city': 'Пыть-Ях', 'geography': 'Пыть-ях',
               'region': 'ХМАО', 'categories': ['Фитнес Пыть-Ях']}
    generated = queries.generate_queries(profile)
    assert all(row['text'].casefold().count('пыть-ях') <= 1 for row in generated)


def test_saving_queries_deduplicates_and_preserves_user_edits(db):
    generated = [{'text': ' Ёлка   Пыть-Ях ', 'category': 'Брендовые', 'enabled': True}]
    only, = queries.save_queries(db, 1, generated + [{'text': 'елка пыть-ях', 'category': 'Брендовые', 'enabled': True}])
    edited = queries.save_query(db, 1, {**only, 'text': 'Мой особый запрос', 'enabled': False}, only['id'])
    assert edited['enabled'] is False
    only, = queries.save_queries(db, 1, generated)
    assert only['text'] == 'Мой особый запрос'
    assert only['enabled'] is False
    assert queries.list_queries(db, 2) == []


def test_query_batch_is_atomic_and_cannot_edit_another_project(db):
    other = queries.save_query(db, 2, {'text': 'Другой запрос', 'category': 'Коммерческие'})
    with pytest.raises(ValueError):
        queries.save_queries(db, 1, [{'text': 'Новый', 'category': 'Брендовые'}, {**other, 'text': 'Взлом'}])
    assert queries.list_queries(db, 1) == []
    assert queries.list_queries(db, 2)[0]['text'] == 'Другой запрос'
    with pytest.raises(ValueError):
        queries.save_queries(db, 999, [])


def test_query_edit_rejects_duplicates_without_losing_original(db):
    rows = queries.save_queries(db, 1, [{'text': 'Один', 'category': 'Брендовые'}, {'text': 'Два', 'category': 'Брендовые'}])
    with pytest.raises(ValueError):
        queries.save_query(db, 1, {**rows[1], 'text': 'ОДИН'}, rows[1]['id'])
    assert [row['text'] for row in queries.list_queries(db, 1)] == ['Один', 'Два']
