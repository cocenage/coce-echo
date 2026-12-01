import json
import sqlite3

import pytest

from coce_echo.database import open_database
from coce_echo.migrations import MIGRATIONS
from coce_echo.discovery import registry
from coce_echo import research


@pytest.fixture
def db(tmp_path):
    with open_database(tmp_path / "bridge.sqlite3") as connection:
        yield connection


def source(db, pid=1, kind="website", url="https://example.org/"):
    org = registry.save_organization(db, pid, {"name": "Тестовый клуб", "city": "Пыть-Ях"})
    sid = registry.save_source(db, pid, {"original_url": url, "source_type": kind, "organization_id": org})
    return org, sid


def payload(source_id, **facts):
    return json.dumps({"schema_version": "0.8.1", "source_id": source_id,
                       "researched_at": "2026-12-01", "information_source": "Публичная карточка",
                       "facts": facts, "limitations": "Часы не подтверждены"}, ensure_ascii=False)


def test_research_job_import_profile_and_provenance(db):
    org, sid = source(db, kind="maps", url="https://yandex.ru/maps/org/123/")
    job = research.create_job(db, 1, sid)
    assert "https://yandex.ru/maps/org/123/" in job["prompt"]
    preview = research.preview_result(db, 1, payload(sid, services=["Йога"], rating={"value": 4.7, "reviews": 12}))
    assert preview["source_id"] == sid
    result = research.import_result(db, 1, payload(sid, services=["Йога"], rating={"value": 4.7, "reviews": 12}), job["id"])
    assert result["job_id"] == job["id"]
    assert research.list_jobs(db, 1)[0]["result_id"] == result["id"]
    profile = research.organization_profile(db, 1, org)
    assert profile["facts"]["services"][0]["value"] == "Йога"
    assert profile["facts"]["services"][0]["origin"] == "chatgpt_research"
    assert profile["facts"]["rating"][0]["source_url"] == "https://yandex.ru/maps/org/123/"
    assert research.semantic_rows(db, 1)[0]["phrase"] == "Йога"


def test_research_import_is_scoped_and_rejects_bad_json(db):
    _, sid = source(db)
    with pytest.raises(ValueError, match="JSON"):
        research.preview_result(db, 1, "{broken")
    with pytest.raises(ValueError, match="[Ии]сточник"):
        research.preview_result(db, 2, payload(sid, services=["Йога"]))
    with pytest.raises(ValueError, match="неизвестное поле"):
        research.preview_result(db, 1, payload(sid, secret="x"))
    assert research.list_results(db, 1) == []


def test_manual_fact_is_distinct_from_external_research(db):
    org, sid = source(db)
    research.save_manual_fact(db, 1, sid, "hours", "09:00–21:00", "2026-12-01", "Оператор")
    profile = research.organization_profile(db, 1, org)
    assert profile["facts"]["hours"][0]["origin"] == "manual"


def test_conflicting_facts_remain_separate(db):
    org, sid = source(db)
    research.import_result(db, 1, payload(sid, address="Улица 1"))
    research.import_result(db, 1, payload(sid, address="Улица 2"))
    profile = research.organization_profile(db, 1, org)
    assert {row["value"] for row in profile["facts"]["address"]} >= {"Улица 1", "Улица 2"}
    assert "address" in profile["conflicts"]


def test_http_snapshot_keeps_its_own_provenance(db):
    from coce_echo.crawler import storage
    org, _ = source(db)
    scan_id = storage.create_scan(db, 1, "https://example.org/", storage.ScanSettings(max_pages=1))
    storage.save_page(db, 1, scan_id, {"url": "https://example.org/", "final_url": "https://example.org/",
        "page_key": "https://example.org/", "depth": 0, "status_code": 200,
        "response_bytes": 100, "elapsed_ms": 20, "error": "",
        "data": {"description": "Фитнес зал", "headings": {"h1": ["Фитнес"]},
                 "images": [{"url": "https://example.org/a.jpg", "alt": "Зал"}]}})
    profile = research.organization_profile(db, 1, org)
    assert any(row["origin"] == "http_crawler" for row in profile["facts"]["descriptions"])
    research.set_scan_excluded(db, 1, scan_id, True)
    profile = research.organization_profile(db, 1, org)
    assert "descriptions" not in profile["facts"]


def test_batch_tracks_non_sites_and_exclusions(db):
    _, website = source(db)
    _, maps = source(db, kind="maps", url="https://2gis.ru/example/firm/1")
    batch = research.create_batch(db, 1, [website, maps])
    rows = research.batch_items(db, 1, batch)
    assert [row["state"] for row in rows] == ["queued", "external_required"]
    assert rows[1]["scan_id"] is None
    with pytest.raises(ValueError):
        research.set_scan_excluded(db, 1, 999, True)


def test_batch_continues_after_one_site_fails(tmp_path):
    path = tmp_path / "batch.sqlite3"
    with open_database(path) as db:
        _, first = source(db, url="https://first.example/")
        _, second = source(db, url="https://second.example/")
        batch = research.create_batch(db, 1, [first, second])
    called = []

    def runner(path, pid, scan_id):
        from coce_echo.crawler import storage
        called.append(scan_id)
        with open_database(path) as db:
            if len(called) == 2:
                storage.save_page(db, pid, scan_id, {"url": "https://second.example/", "final_url": "https://second.example/",
                    "page_key": "https://second.example/", "depth": 0, "status_code": 200,
                    "response_bytes": 10, "elapsed_ms": 3, "error": "", "data": {"title": "OK"}})
            storage.finish_scan(db, pid, scan_id, "failed" if len(called) == 1 else "completed", [])

    research.run_batch(path, 1, batch, runner=runner)
    with open_database(path) as db:
        rows = research.batch_items(db, 1, batch)
        assert len(called) == 2
        assert [row["state"] for row in rows] == ["unavailable", "data"]
        research.set_scan_excluded(db, 1, rows[1]["scan_id"], True)
        assert db.execute("SELECT excluded_from_analysis FROM crawl_scans WHERE id=?", (rows[1]["scan_id"],)).fetchone()[0] == 1


def test_upgrade_from_version_8_preserves_registry_and_scans(tmp_path):
    path = tmp_path / "existing-v8.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        for group in MIGRATIONS[:8]:
            for statement in group:
                db.execute(statement)
        db.execute("PRAGMA user_version=8")
        db.execute("INSERT INTO discovery_organizations(project_id,name,city,discovered_at) VALUES(1,'Существующий зал','Пыть-Ях','2026-11-30')")
        db.execute("INSERT INTO crawl_scans(project_id,site_url,settings,created_at) VALUES(1,'https://example.org/','{}','2026-11-30')")
    with open_database(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
        assert db.execute("SELECT name FROM discovery_organizations WHERE project_id=1").fetchone()[0] == 'Существующий зал'
        assert db.execute("SELECT excluded_from_analysis FROM crawl_scans WHERE project_id=1").fetchone()[0] == 0
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
