import json

import pytest

from coce_echo.database import open_database
from coce_echo.discovery.exchange import export_data, import_data, preview_import, research_prompt
from coce_echo.discovery.providers import search_links
from coce_echo.discovery.registry import list_organizations, list_sources, save_organization, save_source
from coce_echo.projects import create_project


def test_json_preview_import_export_and_retry(tmp_path):
    with open_database(tmp_path / 'db') as db:
        payload = json.dumps({'schema_version': '0.2', 'organizations': [
            {'ref': 'a', 'name': 'Ёлка', 'city': 'Омск', 'website': 'https://www.elka.ru/?utm_source=x'}],
            'sources': [{'organization_ref': 'a', 'original_url': 'https://elka.ru/reviews', 'source_type': 'mention'}]}, ensure_ascii=False)
        preview = preview_import(db, 1, payload)
        assert preview['organizations'][0]['action'] == 'create'
        assert list_organizations(db, 1) == []
        assert import_data(db, 1, payload)['created'] == 1
        assert import_data(db, 1, payload)['skipped'] == 1
        assert len(list_organizations(db, 1)) == 1
        assert len(list_sources(db, 1)) == 2
        exported = export_data(db, 1)
        second = create_project(db, 'Другой', 'Тюмень')
        assert import_data(db, second, exported)['created'] == 1
        assert len(list_sources(db, second)) == 2
        assert all(row['project_id'] == second for row in list_sources(db, second))


def test_csv_and_invalid_document_preserve_data(tmp_path):
    with open_database(tmp_path / 'db') as db:
        csv = 'name,city,website\n"Зал",Омск,https://zal.ru\n'
        assert import_data(db, 1, csv, 'csv')['created'] == 1
        before = list_organizations(db, 1)
        invalid = {'schema_version': '0.2', 'organizations': [
            {'name': 'Другой', 'city': 'Омск'}, {'name': 'Неисправный', 'city': 'Омск', 'website': 'file:///etc/passwd'}], 'sources': []}
        with pytest.raises(ValueError):
            import_data(db, 1, json.dumps(invalid, ensure_ascii=False))
        assert list_organizations(db, 1) == before
        with pytest.raises(ValueError):
            import_data(db, 1, json.dumps({**invalid, 'organizations': [], 'project_id': 99}))


def test_duplicate_preview_and_prompt(tmp_path):
    with open_database(tmp_path / 'db') as db:
        save_organization(db, 1, {'name': 'Ёлка', 'city': 'Омск', 'address': 'ул. Мира, 1'})
        payload = json.dumps({'schema_version': '0.2', 'organizations': [
            {'ref': 'a', 'name': 'Елка', 'city': 'Омск', 'address': 'ул. Мира 1'},
            {'ref': 'b', 'name': 'Елка', 'city': 'Омск'}],
            'sources': [{'organization_ref': 'a', 'original_url': 'https://x.ru'}]}, ensure_ascii=False)
        preview = preview_import(db, 1, payload)
        assert all(row['action'] == 'skip' and row['duplicates'] for row in preview['organizations'])
        assert import_data(db, 1, payload)['created'] == 0
        assert len(list_organizations(db, 1)) == 1
        prompt = research_prompt(db, 1)
        assert 'Fitnes Sfera' in prompt and 'schema_version' in prompt and 'не выдумывай' in prompt.lower()
        assert 'text=%D1%91' in search_links('ёлка')['Яндекс'].lower() or 'text=%D1%91' in search_links('ёлка')['Яндекс']


def test_repeat_import_attaches_only_unowned_source(tmp_path):
    with open_database(tmp_path / 'db') as db:
        org_id = save_organization(db, 1, {'name': 'Зал', 'city': 'Омск'})
        source_id = save_source(db, 1, {'original_url': 'https://zal.example/', 'source_type': 'website'})
        document = json.dumps({'schema_version': '0.2', 'organizations': [
            {'ref': 'club', 'name': 'Зал', 'city': 'Омск'}],
            'sources': [{'organization_ref': 'club', 'original_url': 'https://zal.example/', 'source_type': 'website'}]}, ensure_ascii=False)
        first = import_data(db, 1, document)
        second = import_data(db, 1, document)
        assert first['sources_skipped'] == second['sources_skipped'] == 1
        assert next(row for row in list_sources(db, 1) if row['id'] == source_id)['organization_id'] == org_id
