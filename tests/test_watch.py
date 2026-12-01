import json
import sqlite3
from datetime import date
from io import BytesIO

import pytest
from openpyxl import Workbook

from coce_echo.database import open_database
from coce_echo.migrations import MIGRATIONS
from coce_echo.discovery import registry
from coce_echo.semantic import storage as semantic
from coce_echo import research
from coce_echo.watch import storage, exchange, changes, timeline, report


@pytest.fixture
def db(tmp_path):
    with open_database(tmp_path / "watch.sqlite3") as connection:
        yield connection


def organization(db, pid=1, url="https://club.example/"):
    oid = registry.save_organization(db, pid, {"name": "Клуб", "city": "Пыть-Ях"})
    sid = registry.save_source(db, pid, {"original_url": url, "source_type": "website", "organization_id": oid})
    return oid, sid


def metric(**overrides):
    return {"platform": "yandex_business", "metric": "views", "value": 100,
            "unit": "count", "period_start": "2026-11-01", "period_end": "2026-11-30",
            "source": "Экспорт Яндекс Бизнес", "organization_id": None, **overrides}


def position(keyword_id, **overrides):
    return {"keyword_id": keyword_id, "platform": "yandex", "result_type": "organic",
            "region": "Пыть-Ях", "device": "desktop", "observed_on": "2026-11-30",
            "position": 3, "found_url": "https://club.example/", "organization_id": None,
            "method": "manual", "source": "Ручная проверка", **overrides}


def document(kind, rows):
    return json.dumps({"schema_version": "0.9", "kind": kind, "observations": rows}, ensure_ascii=False)


def test_metric_import_is_atomic_scoped_and_idempotent(db):
    oid, _ = organization(db)
    raw = document("metrics", [metric(organization_id=oid), metric(metric="calls", value=None, organization_id=oid)])
    preview = exchange.preview(db, 1, raw, "metrics.json", "metrics")
    assert [row["action"] for row in preview["rows"]] == ["create", "create"]
    assert exchange.apply(db, 1, raw, "metrics.json", "metrics")["created"] == 2
    again = exchange.apply(db, 1, raw, "metrics.json", "metrics")
    assert again["skipped"] == 2 and all(row["reason"] for row in again["rows"])
    assert storage.metrics(db, 1)[0]["value"] is None
    assert storage.metrics(db, 2) == []
    invalid = document("metrics", [metric(), metric(platform="invalid")])
    with pytest.raises(ValueError):
        exchange.apply(db, 1, invalid, "bad.json", "metrics")
    assert len(storage.metrics(db, 1)) == 2


def test_metric_csv_and_xlsx_preview(db):
    row = metric()
    header = list(row)
    csv = ",".join(header) + "\n" + ",".join(str(row[key]) if row[key] is not None else "" for key in header)
    assert exchange.preview(db, 1, csv.encode(), "metrics.csv", "metrics")["rows"][0]["action"] == "create"
    book = Workbook()
    sheet = book.active
    sheet.append(header)
    sheet.append([row[key] for key in header])
    output = BytesIO()
    book.save(output)
    assert exchange.apply(db, 1, output.getvalue(), "metrics.xlsx", "metrics")["created"] == 1


def test_comparison_requires_same_dimensions_and_duration(db):
    storage.add_metric(db, 1, metric(period_start="2026-10-02", period_end="2026-10-31", value=80))
    storage.add_metric(db, 1, metric(value=100))
    storage.add_metric(db, 1, metric(platform="2gis", value=500))
    result = storage.compare_metrics(db, 1, "yandex_business", "views", "count",
                                     "2026-10-02", "2026-10-31", "2026-11-01", "2026-11-30")
    assert result["delta"] == 20 and result["causal_claim"] is False
    with pytest.raises(ValueError, match="сопоставим"):
        storage.compare_metrics(db, 1, "yandex_business", "views", "count",
                                "2026-10-01", "2026-10-31", "2026-11-01", "2026-11-15")
    with pytest.raises(ValueError, match="сопоставим"):
        storage.compare_metrics(db, 1, "yandex_business", "views", "count",
                                "2026-10-01", "2026-10-31", "2026-10-20", "2026-11-19")


def test_search_position_is_linked_and_never_uses_chatgpt_search_as_rank(db):
    key = semantic.add_keywords(db, 1, [{"phrase": "фитнес зал"}], "manual")
    kid = semantic.keywords(db, 1)[0]["id"]
    raw = document("positions", [position(kid)])
    assert exchange.apply(db, 1, raw, "positions.json", "positions")["created"] == 1
    assert storage.positions(db, 1)[0]["result_type"] == "organic"
    with pytest.raises(ValueError, match="ChatGPT"):
        storage.add_position(db, 1, position(kid, method="chatgpt_web_search"))
    with pytest.raises(ValueError, match="ChatGPT"):
        storage.add_position(db, 1, position(kid, method="external_report", source="ChatGPT web search"))
    with pytest.raises(ValueError):
        storage.add_position(db, 2, position(kid))
    with pytest.raises(ValueError, match="Позиция"):
        storage.add_position(db, 1, position(kid, position=2**70))
    with pytest.raises(ValueError, match="Semantic"):
        storage.add_position(db, 1, position(None))


def test_research_changes_keep_unknown_values_unknown(db):
    oid, sid = organization(db)
    def imported(day, facts):
        research.import_result(db, 1, json.dumps({"schema_version": "0.8.1", "source_id": sid,
            "researched_at": day, "information_source": "Карточка", "facts": facts,
            "limitations": ""}, ensure_ascii=False))
    imported("2026-11-01", {"services": ["Йога"], "hours": "09:00-20:00", "rating": {"value": 4.2, "reviews": 10}})
    imported("2026-11-20", {"services": ["Йога", "Пилатес"], "rating": {"value": 4.5, "reviews": 12}})
    found = changes.research_changes(db, 1, oid)
    assert any(row["field"] == "services" and "Пилатес" in str(row["after"]) for row in found)
    assert any(row["field"] == "rating" and row["before"]["reviews"] == 10 for row in found)
    assert not any(row["field"] == "hours" for row in found)
    assert all(row["source_url"] and row["evidence"] for row in found)


def test_crawler_changes_report_title_and_new_page(db):
    from coce_echo.crawler import storage as crawler
    oid, _ = organization(db)
    for title, extra in (("Старый", False), ("Новый", True)):
        scan = crawler.create_scan(db, 1, "https://club.example/", crawler.ScanSettings(max_pages=2))
        crawler.save_page(db, 1, scan, {"url": "https://club.example/", "final_url": "https://club.example/",
            "page_key": "https://club.example/", "depth": 0, "status_code": 200,
            "response_bytes": 1, "elapsed_ms": 1, "error": "", "data": {"title": title, "description": "Описание", "headings": {"h1": [title]}}})
        if extra:
            crawler.save_page(db, 1, scan, {"url": "https://club.example/new", "final_url": "https://club.example/new",
                "page_key": "https://club.example/new", "depth": 1, "status_code": 200,
                "response_bytes": 1, "elapsed_ms": 1, "error": "", "data": {"title": "Новая"}})
        crawler.finish_scan(db, 1, scan, "completed", [])
    found = changes.crawler_changes(db, 1, oid)
    assert any(row["field"] == "title" and row["before"] == "Старый" and row["after"] == "Новый" for row in found)
    assert any(row["field"] == "new_page" for row in found)


def test_timeline_queue_and_project_isolation(db):
    oid, sid = organization(db)
    storage.add_metric(db, 1, metric(organization_id=oid))
    storage.add_event(db, 1, {"kind": "campaign", "occurred_on": "2026-11-15", "title": "Акция", "details": "Тест"})
    monitor = storage.add_monitor(db, 1, sid, "crawl", 7)
    status = storage.monitor_status(db, 1, monitor, today=date(2026, 12, 1))
    assert status["overdue"] is True and status["last_observed"] is None
    action = storage.trigger_monitor(db, 1, monitor)
    assert action["batch_id"]
    assert storage.metrics(db, 2) == [] and timeline.events(db, 2) == []
    kinds = {row["kind"] for row in timeline.events(db, 1)}
    assert "metric" in kinds and "campaign" in kinds


def test_version_9_upgrade_preserves_research(tmp_path):
    path = tmp_path / "v9.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        for group in MIGRATIONS[:9]:
            for statement in group:
                db.execute(statement)
        db.execute("PRAGMA user_version=9")
        db.execute("INSERT INTO discovery_organizations(project_id,name,city,discovered_at) VALUES(1,'Существующий','Пыть-Ях','2026-11-01')")
        oid = db.execute("SELECT id FROM discovery_organizations WHERE name='Существующий'").fetchone()[0]
        db.execute("""INSERT INTO discovery_sources(project_id,original_url,normalized_url,source_type,organization_id,added_at)
                      VALUES(1,'https://existing.example/','https://existing.example/','website',?,'2026-11-01')""", (oid,))
        sid = db.execute("SELECT id FROM discovery_sources WHERE organization_id=?", (oid,)).fetchone()[0]
        facts = json.dumps({"services": ["Йога"]}, ensure_ascii=False)
        db.execute("""INSERT INTO research_results(project_id,source_id,researched_at,information_source,origin,facts,limitations,imported_at)
                      VALUES(1,?,'2026-11-01','Карточка','chatgpt_research',?,'','2026-11-01')""", (sid, facts))
    with open_database(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
        assert db.execute("SELECT name FROM discovery_organizations WHERE project_id=1").fetchone()[0] == "Существующий"
        assert json.loads(db.execute("SELECT facts FROM research_results WHERE project_id=1").fetchone()[0]) == {"services": ["Йога"]}
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_report_never_sums_platforms_or_unknown_values(db):
    storage.add_metric(db, 1, metric(period_start="2026-10-02", period_end="2026-10-31", value=80))
    storage.add_metric(db, 1, metric(value=100))
    storage.add_metric(db, 1, metric(platform="2gis", value=500))
    storage.add_metric(db, 1, metric(metric="calls", value=None))
    storage.add_event(db, 1, {"kind": "campaign", "occurred_on": "2026-11-15", "title": "Акция", "details": ""})
    result = report.build(db, 1, "2026-11-01", "2026-11-30")
    assert len(result["comparisons"]) == 3
    yandex = next(row for row in result["comparisons"] if row["platform"] == "yandex_business" and row["metric"] == "views")
    assert yandex["delta"] == 20
    assert next(row for row in result["comparisons"] if row["metric"] == "calls")["delta"] is None
    assert "2gis" in report.markdown(result)
    assert "platform" in report.csv_bytes(result).decode("utf-8-sig")
    assert "Акция" in report.csv_bytes(result).decode("utf-8-sig")
    assert "Акция" in report.markdown(result)


def test_unknown_old_scan_does_not_invent_new_page(db):
    from coce_echo.crawler import storage as crawler
    oid, _ = organization(db)
    empty = crawler.create_scan(db, 1, "https://club.example/", crawler.ScanSettings(max_pages=1))
    crawler.finish_scan(db, 1, empty, "partial", ["Недоступно"])
    later = crawler.create_scan(db, 1, "https://club.example/", crawler.ScanSettings(max_pages=1))
    crawler.save_page(db, 1, later, {"url": "https://club.example/", "final_url": "https://club.example/",
        "page_key": "https://club.example/", "depth": 0, "status_code": 200,
        "response_bytes": 1, "elapsed_ms": 1, "error": "", "data": {"title": "Сайт"}})
    crawler.finish_scan(db, 1, later, "completed", [])
    assert changes.crawler_changes(db, 1, oid) == []


def test_timeline_links_approved_and_implemented_revisions(db):
    db.execute("INSERT INTO intelligence_audits(project_id,site_url,token,report) VALUES(1,'https://club.example/','audit-t','{}')")
    aid = db.execute("SELECT id FROM intelligence_audits WHERE token='audit-t'").fetchone()[0]
    db.execute("INSERT INTO optimizer_packages(project_id,audit_id,name,token) VALUES(1,?,'Пакет','pkg-t')", (aid,))
    package = db.execute("SELECT id FROM optimizer_packages WHERE token='pkg-t'").fetchone()[0]
    change = db.execute("INSERT INTO optimizer_changes(package_id,payload,status) VALUES(?,'{}','implemented')", (package,)).lastrowid
    db.execute("INSERT INTO optimizer_history(change_id,revision,event,payload,status,created_at) VALUES(?,1,'status','{}','approved','2026-11-01')", (change,))
    db.execute("INSERT INTO optimizer_history(change_id,revision,event,payload,status,created_at) VALUES(?,2,'status','{}','implemented','2026-11-02')", (change,))
    kinds = {row["kind"] for row in timeline.events(db, 1)}
    assert {"approved", "implemented"}.issubset(kinds)


def test_before_after_implementation_is_not_causal(db):
    storage.add_metric(db, 1, metric(period_start="2026-10-02", period_end="2026-10-31", value=80))
    storage.add_metric(db, 1, metric(value=100))
    result = timeline.before_after_implementation(db, 1, "2026-11-01", "yandex_business", "views", "count")
    assert result["delta"] == 20 and result["causal_claim"] is False


def test_comparison_rejects_different_source_even_when_metric_matches(db):
    storage.add_metric(db, 1, metric(period_start="2026-10-02", period_end="2026-10-31", source="Первый отчёт"))
    storage.add_metric(db, 1, metric(source="Другой отчёт"))
    with pytest.raises(ValueError, match="сопоставим"):
        storage.compare_metrics(db, 1, "yandex_business", "views", "count",
                                "2026-10-02", "2026-10-31", "2026-11-01", "2026-11-30")
