import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from coce_echo import research
from coce_echo.automation import actions, batch, brand, reviews, workflows
from coce_echo.database import open_database
from coce_echo.discovery import registry
from coce_echo.migrations import MIGRATIONS
from coce_echo.optimizer import inputs
from coce_echo.projects import create_project


def source(db):
    org = registry.save_organization(db, 1, {"name": "Клуб", "city": "Омск"})
    return registry.save_source(db, 1, {"original_url": "https://example.org/", "organization_id": org})


def test_workflow_resume_and_cancel(tmp_path):
    path = tmp_path / "workflow.db"
    with open_database(path) as db:
        run = workflows.create(db, 1, "initial")
        first = workflows.advance(db, 1, run, "queries", {})
        workflows.cancel(db, 1, run)
    with open_database(path) as db:
        workflows.resume(db, 1, run)
        assert workflows.advance(db, 1, run, "queries", {}) == first
        assert [row["state"] for row in workflows.get(db, 1, run)["steps"]][:2] == ["done", "waiting"]
        other = create_project(db, "Другой", "Омск")
        with pytest.raises(ValueError):
            workflows.advance(db, other, run, "queries", {})


def test_research_batch_atomic_and_reuses_bridge(tmp_path):
    with open_database(tmp_path / "research.db") as db:
        sid = source(db)
        task = batch.create(db, 1, [sid])
        content = {"schema_version": "0.8.1", "source_id": sid,
                   "researched_at": datetime.now(timezone.utc).isoformat(),
                   "information_source": "Площадка", "facts": {"name": "Клуб"}, "limitations": ""}
        row = {"job_id": task["items"][0]["job_id"], "research": content}
        response = {"schema_version": "0.11", "token": task["token"], "results": [row]}
        with pytest.raises(ValueError):
            batch.apply(db, 1, task["id"], json.dumps({**response, "results": [row, row]}))
        assert research.list_results(db, 1) == []
        assert len(batch.apply(db, 1, task["id"], json.dumps(response))) == 1
        assert batch.apply(db, 1, task["id"], json.dumps(response)) == []
        assert len(research.list_results(db, 1)) == 1


def test_action_dedup_and_brand_legacy_facts(tmp_path):
    with open_database(tmp_path / "brand.db") as db:
        inputs.save_settings(db, 1, "facts", {"name": "Официальное название"})
        brand.save(db, 1, {"tone": "Спокойно", "signature": "Команда клуба"})
        assert brand.get(db, 1)["official_name"] == "Официальное название"
        assert brand.get(db, 1)["signature"] == "Команда клуба"
        source(db)
        first = actions.sync(db, 1)
        second = actions.sync(db, 1)
        assert first and [row["id"] for row in first] == [row["id"] for row in second]
        actions.decide(db, 1, first[0]["id"], "dismissed", "Не актуально")
        assert actions.sync(db, 1)[0]["status"] == "dismissed"


def test_upgrade_010_preserves_research(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        for group in MIGRATIONS[:11]:
            for command in group:
                db.execute(command)
        db.execute("PRAGMA user_version=11")
        sid = source(db)
        research.save_manual_fact(db, 1, sid, "name", "Записано ранее", "2026-01-01", "Ручной ввод")
    with open_database(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 12
        assert research.list_results(db, 1)[0]["facts"] == {"name": "Записано ранее"}
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_review_exchange_retains_duplicates_and_requires_approval(tmp_path):
    with open_database(tmp_path / "reviews.db") as db:
        body = "Спасибо за тренировку"
        inputs.add_reviews(db, 1, [{"platform": platform, "reference": "1", "author": "Profile42", "body": body}
                                   for platform in ("yandex", "doublegis")])
        rows = reviews.queue(db, 1)
        assert all(row["possible_duplicate"] for row in rows)
        brand.save(db, 1, {"tone": "Уважительный", "forbidden": "Гарантируем"})
        first, second = [row["id"] for row in rows]
        task = reviews.create(db, 1, [first, second])
        assert "Уважительный" in reviews.prompt(db, 1, task)
        token = db.execute("SELECT token FROM automation_review_batches WHERE id=?", (task,)).fetchone()[0]
        response = {"schema_version": "0.11", "token": token,
                    "answers": [{"review_id": rid, "text": "Благодарим за отзыв."} for rid in (first, second)]}
        assert reviews.apply(db, 1, task, json.dumps(response)) == 2
        pending = reviews.history(db, 1, first)[0]
        assert pending["state"] == "draft"
        with pytest.raises(ValueError):
            reviews.revise(db, 1, first, "handled", pending["id"])
        approval = reviews.revise(db, 1, first, "approved", pending["id"])
        reviews.revise(db, 1, first, "handled", approval)
        assert [row["state"] for row in reviews.history(db, 1, first)] == ["handled", "approved", "draft"]
        assert reviews.history(db, 2, first) == []
        with pytest.raises(ValueError):
            reviews.apply(db, 1, task, json.dumps(response))


def test_local_workflow_links_but_does_not_repeat_connect(tmp_path):
    from coce_echo.connect import bridge, service
    from coce_echo.crawler import storage as crawler
    from coce_echo.intelligence import store as intelligence
    from coce_echo.optimizer import store as optimizer

    url = "https://example.org/"
    with open_database(tmp_path / "local.db") as db:
        scan = crawler.create_scan(db, 1, url, crawler.ScanSettings())
        crawler.finish_scan(db, 1, scan, "completed", [])
        audit_run = workflows.create(db, 1, "audit")
        workflows.advance(db, 1, audit_run, "scans", {"own": scan, "rivals": []})
        audit_id = workflows.advance(db, 1, audit_run, "audit", {})["audit_id"]
        assert len(intelligence.history(db, 1)) == 1
        run = workflows.create(db, 1, "local")
        workflows.advance(db, 1, run, "audit_ref", {"audit_id": audit_id})
        first = workflows.advance(db, 1, run, "package", {"name": "Пакет"})
        assert workflows.advance(db, 1, run, "package", {}) == first
        assert len(optimizer.packages(db, 1)) == 1
        with pytest.raises(ValueError):
            workflows.advance(db, 1, run, "connect", {"operation_id": 1})
        assert workflows.get(db, 1, run)["steps"][-1]["state"] == "error"
        package = first["package_id"]
        change = optimizer.add(db, 1, package, dict(platform="website", target=url, field="title",
            subject="", proposed="Новый", reason="Проверка", keyword_ids=[], evidence=["profile"], priority="normal"))
        optimizer.status(db, 1, package, change, 1, "review")
        optimizer.status(db, 1, package, change, 2, "approved")
        cid = service.add_connection(db, 1, "Ручной", "manual", url)
        plan = service.preview(db, 1, cid, package)
        operation = service.prepare(db, 1, cid, package, plan["token"])
        bridge.record(db, 1, operation, note="Внедрено владельцем")
        result = workflows.advance(db, 1, run, "connect", {"operation_id": operation})
        assert workflows.advance(db, 1, run, "connect", {}) == result
        assert len([row for row in service.events(db, 1, operation) if row["status"] == "implemented"]) == 1
        assert workflows.get(db, 1, run)["state"] == "done"


def test_automation_sections_and_workflow_ui(tmp_path, monkeypatch):
    monkeypatch.setenv("COCE_ECHO_DATA_DIR", str(tmp_path))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=15).run()
    from ui_navigation import navigate

    navigate(app, "Automation")
    for section in ("Обзор", "Очередь действий", "Пакетное исследование", "Бренд", "Отзывы", "Сценарии"):
        navigate(app, section)
        assert not app.exception and not app.error
    next(button for button in app.button if button.label == "Начать новый запуск").click().run()
    next(button for button in app.button if button.label == "Выполнить шаг").click().run()
    assert not app.exception and not app.error
    with open_database(tmp_path / "coce-echo.sqlite3") as db:
        assert workflows.get(db, 1, 1)["steps"][0]["state"] == "done"
        registry.save_source(db, 1, {"original_url": "https://maps.example.org/club", "source_type": "maps"})
    app.run()
    navigate(app, "Обзор")
    next(button for button in app.button if button.label == "Открыть Research Bridge").click().run()
    assert not app.exception and not app.error
    assert app.radio(key="workspace").value == "Research"
    assert app.radio(key="section").value == "Discovery"
    assert app.radio(key="discovery_section_1").value == "Исследования источников"
