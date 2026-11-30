import sqlite3

import pytest

from coce_echo import database, projects
from coce_echo.discovery import registry
from coce_echo.discovery.normalization import normalize_url, text_key


@pytest.fixture
def db(tmp_path):
    with database.open_database(tmp_path / 'registry.db') as conn:
        yield conn


def test_url_normalization_preserves_identity():
    assert normalize_url(' HTTPS://WWW.Example.COM:443/club?utm_source=x&id=2#map ') == 'https://example.com/club?id=2'
    assert normalize_url('https://пример.рф/') == 'https://xn--e1afmkfd.xn--p1ai/'
    assert normalize_url('http://example.com:80/') == 'http://example.com/'
    assert normalize_url('https://example.com/?page=1') != normalize_url('https://example.com/?page=2')
    assert normalize_url('https://example.com/Branch') != normalize_url('https://example.com/branch')
    assert text_key('  «Ёлка» — ФИТНЕС! ') == text_key('елка фитнес')


@pytest.mark.parametrize('url', ['javascript:alert(1)', 'file:///etc/passwd', 'ftp://a.ru', 'https://', 'https://user:password@example.com', 'https://a b.ru', 'https://x.ru:99999', 'https://x.ru/\npath'])
def test_rejects_bad_url(url):
    with pytest.raises(ValueError):
        normalize_url(url)


def test_organization_sources_restart_and_project_isolation(db):
    second = projects.create_project(db, 'Другой', 'Омск')
    org = registry.save_organization(db, 1, {'name': 'Ёлка', 'city': 'Пыть-Ях', 'website': 'https://www.gym.ru?utm_campaign=a', 'social_links': ['https://vk.com/gym']})
    assert registry.list_organizations(db, second) == []
    assert registry.list_sources(db, second) == []
    assert {s['normalized_url'] for s in registry.list_sources(db, 1)} == {'https://gym.ru/', 'https://vk.com/gym'}
    registry.save_organization(db, 1, {'comment': 'Комментарий'}, org)
    assert registry.list_organizations(db, 1)[0]['name'] == 'Ёлка'
    with pytest.raises(ValueError):
        registry.save_organization(db, second, {'name': 'Wrong'}, org)
    with pytest.raises(ValueError):
        registry.save_source(db, second, {'original_url': 'https://gym.ru', 'organization_id': org})
    assert registry.list_events(db, 1)
    assert registry.list_events(db, second) == []


def test_duplicates_never_auto_merge_or_reassign(db):
    first = registry.save_organization(db, 1, {'name': 'Ёлка', 'city': 'Пыть-Ях', 'website': 'https://gym.ru'})
    duplicates = registry.find_duplicates(db, 1, {'name': 'ЕЛКА', 'city': 'Пыть Ях'})
    assert duplicates[0]['id'] == first and duplicates[0]['reason']
    second = registry.save_organization(db, 1, {'name': 'Елка', 'city': 'Пыть-Ях', 'website': 'https://www.gym.ru/#top'})
    assert len(registry.list_organizations(db, 1)) == 2
    source, = registry.list_sources(db, 1)
    assert source['organization_id'] == first
    assert registry.save_source(db, 1, {'original_url': 'https://gym.ru/?utm_source=x'}) == source['id']
    with pytest.raises(ValueError):
        registry.save_source(db, 1, {'original_url': 'https://gym.ru', 'organization_id': second})
    assert registry.list_sources(db, 1)[0]['organization_id'] == first


def test_explicit_merge_preserves_conflicts_and_sources(db):
    target = registry.save_organization(db, 1, {'name': 'Зал', 'city': 'Омск', 'website': 'https://first.ru', 'comment': 'Первый'})
    source = registry.save_organization(db, 1, {'name': 'Зал 2', 'city': 'Омск', 'website': 'https://second.ru', 'address': 'Дом 2', 'comment': 'Второй', 'social_links': ['https://vk.com/second']})
    registry.merge_organizations(db, 1, target, source)
    only, = registry.list_organizations(db, 1)
    assert only['id'] == target and only['website'] == 'https://first.ru'
    assert only['address'] == 'Дом 2'
    assert all(part in only['comment'] for part in ['Первый', 'Второй', 'Зал 2', 'https://second.ru'])
    assert only['social_links'] == ['https://vk.com/second']
    assert {s['organization_id'] for s in registry.list_sources(db, 1)} == {target}
    assert db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_schema_rejects_cross_project_source_link(db):
    second = projects.create_project(db, 'Другой', 'Омск')
    org = registry.save_organization(db, 1, {'name': 'Зал', 'city': 'Омск'})
    with pytest.raises(sqlite3.IntegrityError), db:
        db.execute("INSERT INTO discovery_sources (project_id, original_url, normalized_url, source_type, organization_id, added_at, availability_status) VALUES (?, 'https://x.ru', 'https://x.ru/', 'website', ?, 'today', 'unchecked')", (second, org))


def test_outer_transaction_rolls_back_all_registry_operations(db):
    with pytest.raises(ValueError):
        with registry.atomic(db):
            registry.save_organization(db, 1, {'name': 'Зал', 'city': 'Омск', 'website': 'https://gym.ru'})
            registry.save_organization(db, 1, {'name': ''})
    assert registry.list_organizations(db, 1) == []
    assert registry.list_sources(db, 1) == []
    assert registry.list_events(db, 1) == []


def test_invalid_update_preserves_values_and_events(db):
    org = registry.save_organization(db, 1, {'name': 'Зал', 'city': 'Омск'})
    before = registry.list_events(db, 1)
    with pytest.raises(ValueError):
        registry.save_organization(db, 1, {'website': 'javascript:alert(1)'}, org)
    with pytest.raises(ValueError):
        registry.save_organization(db, 1, {'organization_type': 'guess'}, org)
    assert registry.list_events(db, 1) == before
    assert registry.list_organizations(db, 1)[0]['website'] == ''
