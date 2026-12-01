import json
import os
import sqlite3
import subprocess
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from coce_echo.connect import bridge, local, service, verification
from coce_echo.crawler import storage as crawl
from coce_echo.database import open_database
from coce_echo.intelligence import store as intelligence
from coce_echo.migrations import MIGRATIONS
from coce_echo.optimizer import store as optimizer
from coce_echo.projects import create_project
from coce_echo.watch import timeline

SITE = "https://example.org/"
HTML = b'<!DOCTYPE html>\r\n<html><head><title>Old</title></head><body>Body</body></html>'


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    (root / "index.html").write_bytes(HTML)
    with open_database(tmp_path / "coce-echo.sqlite3") as db:
        scan = snapshot(db, "Old")
        audit = intelligence.create(db, 1, scan, [])
        package = optimizer.create(db, 1, audit, "Release")
        ident = optimizer.add(db, 1, package, dict(platform="website", target=SITE, field="title",
            subject="", proposed="New & safe", reason="Update", keyword_ids=[], evidence=["profile"], priority="normal"))
        optimizer.status(db, 1, package, ident, 1, "review")
        optimizer.status(db, 1, package, ident, 2, "approved")
        cid = service.add_connection(db, 1, "Local", "html", SITE, str(root))
        yield db, root, package, cid


def snapshot(db, title):
    scan = crawl.create_scan(db, 1, SITE, crawl.ScanSettings(max_pages=1))
    crawl.save_page(db, 1, scan, dict(url=SITE, final_url=SITE, page_key=SITE, depth=0, status_code=200,
                                    response_bytes=1, elapsed_ms=1, error="", data={"title": title}))
    crawl.finish_scan(db, 1, scan, "completed", [])
    return scan


def test_preview_apply_backup_verify_rollback_and_timeline(site):
    db, root, pkg, cid = site
    plan = service.preview(db, 1, cid, pkg, {SITE: "index.html"})
    assert not plan["conflicts"] and "New &amp; safe" in plan["files"][0]["diff"]
    op = service.apply_local(db, 1, cid, pkg, {SITE: "index.html"}, plan["token"])
    assert (root / "index.html").read_bytes() == HTML.replace(b"Old", b"New &amp; safe")
    assert service.backups(db, 1, op)[0]["original"] == HTML
    assert verification.verify(db, 1, op)["status"] == "pending"
    snapshot(db, "Wrong")
    assert verification.verify(db, 1, op)["status"] == "mismatch"
    snapshot(db, "New & safe")
    assert verification.verify(db, 1, op)["status"] == "verified"
    assert {"implemented", "connect_verified"} <= {row["kind"] for row in timeline.events(db, 1)}
    with pytest.raises(ValueError):
        service.rollback(db, 1, op, confirmed=False)
    service.rollback(db, 1, op, confirmed=True)
    assert (root / "index.html").read_bytes() == HTML


def test_changed_hash_blocks_write_and_rollback_preserves_user_change(site):
    db, root, pkg, cid = site
    path = root / "index.html"
    plan = service.preview(db, 1, cid, pkg, {SITE: "index.html"})
    path.write_bytes(HTML + b"\n")
    with pytest.raises(ValueError):
        service.apply_local(db, 1, cid, pkg, {SITE: "index.html"}, plan["token"])
    plan = service.preview(db, 1, cid, pkg, {SITE: "index.html"})
    op = service.apply_local(db, 1, cid, pkg, {SITE: "index.html"}, plan["token"])
    path.write_bytes(b"edited")
    with pytest.raises(ValueError):
        service.rollback(db, 1, op, confirmed=True)
    assert path.read_bytes() == b"edited"


def test_scope_and_path_guards(site, tmp_path):
    db, root, pkg, cid = site
    other = create_project(db, "Other", "City")
    with pytest.raises(ValueError):
        service.preview(db, other, cid, pkg, {})
    outside = tmp_path / "outside.html"
    outside.write_bytes(HTML)
    for bad in ("../outside.html", str(outside), "index.html:stream", "index.php"):
        assert service.preview(db, 1, cid, pkg, {SITE: bad})["conflicts"]
    os.link(outside, root / "hard.html")
    assert service.preview(db, 1, cid, pkg, {SITE: "hard.html"})["conflicts"]
    directory = tmp_path / "outside-dir"
    directory.mkdir()
    (directory / "target.html").write_bytes(HTML)
    linked = root / "linked"
    if os.name == "nt":
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                        "New-Item -ItemType Junction -Path $env:COCE_TEST_LINK -Target $env:COCE_TEST_TARGET | Out-Null"],
                       env={**os.environ, "COCE_TEST_LINK": str(linked), "COCE_TEST_TARGET": str(directory)},
                       check=True, timeout=15)
    else:
        linked.symlink_to(directory, target_is_directory=True)
    assert linked.exists()
    assert service.preview(db, 1, cid, pkg, {SITE: "linked/target.html"})["conflicts"]
    assert outside.read_bytes() == HTML


def test_migration_from_09(tmp_path):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as old:
        for group in MIGRATIONS[:10]:
            for command in group:
                old.execute(command)
        old.execute("PRAGMA user_version=10")
        old.execute("INSERT INTO watch_events(project_id,kind,occurred_on,title,details,created_at) VALUES(1,'other','2026-11-01','Saved','','2026-11-01')")
    with open_database(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
        assert db.execute("SELECT title FROM watch_events").fetchone()[0] == "Saved"
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_html_fields_and_untrusted_markup():
    raw = (b'<!doctype html><html><head><title>Old</title><meta name="description" content="Before">'
           b'<link rel="canonical" href="/old"><script type="application/ld+json">{"name":"Old"}</script>'
           b'</head><body><h1>One</h1><h2>Two</h2><h3>Three</h3><img src="pic.jpg"></body></html>')
    values = {"description": ("Before", 'Use "quotes"'), "canonical": (SITE + "old", SITE + "new"),
              "schema": ({"json-ld": [{"name": "Old"}]}, '{"name":"</script><script>unsafe</script>"}'),
              "alt": ({"alt": None}, "Photo"), "h1": (["One"], "First"),
              "h2": (["Two"], "Second"), "h3": (["Three"], "Third")}
    changes = [dict(platform="website", target=SITE, field=field, subject=SITE + "pic.jpg",
                    basis={"original": old}, proposed=new) for field, (old, new) in values.items()]
    edited = local.edit(raw, changes)
    assert b'content="Use &quot;quotes&quot;"' in edited
    assert b'href="https://example.org/new"' in edited
    assert b'<h1>First</h1><h2>Second</h2><h3>Third</h3><img src="pic.jpg" alt="Photo">' in edited
    assert b'</script><script>' not in edited
    from coce_echo.crawler.extract import extract_html
    observed = extract_html(edited.decode(), SITE)
    for row in changes:
        actual, expected = verification._values(row, observed)
        assert actual == expected
    for unsupported in (b"<script>code()</script>", b"{{ template }}", b"<?php text(); ?>"):
        with pytest.raises(ValueError):
            local.edit(raw.replace(b"</body>", unsupported + b"</body>"), changes)


def test_mid_package_write_failure_restores_first_file(site, monkeypatch):
    db, root, pkg, cid = site
    (root / "second.html").write_bytes(HTML)
    # Give the audit an observation for a separate approved target.
    op = optimizer.changes(db, 1, pkg)[0]
    with db:
        payload = {key: op[key] for key in optimizer.FIELDS | {"basis", "origin"}}
        payload["target"] = SITE + "second"
        payload["proposed"] = "Second"
        db.execute("""INSERT INTO optimizer_changes(package_id,payload,status,revision)
            VALUES(?,?,'approved',3)""", (pkg, json.dumps(payload)))
        audit_id = optimizer.package(db, 1, pkg)["audit_id"]
        row = json.loads(db.execute("SELECT report FROM intelligence_audits WHERE id=?", (audit_id,)).fetchone()[0])
        page = row["inputs"]["sites"][0]["pages"][0]
        row["inputs"]["sites"][0]["pages"].append({**page, "id": page["id"] + 100, "url": SITE + "second", "final_url": SITE + "second"})
        db.execute("UPDATE intelligence_audits SET report=? WHERE id=?", (json.dumps(row), audit_id))
    mapping = {SITE: "index.html", SITE + "second": "second.html"}
    plan = service.preview(db, 1, cid, pkg, mapping)
    assert not plan["conflicts"] and len(plan["files"]) == 2
    replace = local.replace

    def failed(root, path, expected, raw):
        if path == "second.html":
            raise OSError("test write failure")
        replace(root, path, expected, raw)

    monkeypatch.setattr(local, "replace", failed)
    with pytest.raises(ValueError, match="test write failure"):
        service.apply_local(db, 1, cid, pkg, mapping, plan["token"])
    assert (root / "index.html").read_bytes() == (root / "second.html").read_bytes() == HTML
    cancelled = service.operations(db, 1)[0]
    assert cancelled["status"] == "cancelled" and len(service.backups(db, 1, cancelled["id"])) == 2


def test_bridge_report_requires_link_and_exact_revisions(site):
    db, _, pkg, _ = site
    cid = service.add_connection(db, 1, "Codex", "codex", SITE)
    plan = service.preview(db, 1, cid, pkg)
    oid = service.prepare(db, 1, cid, pkg, plan["token"])
    operation = service.operation(db, 1, oid)
    assert "New & safe" in bridge.prompt(operation)
    report = bridge.report_template(operation)
    report["changes"][0]["evidence"] = "index.html and passing checks"
    with pytest.raises(ValueError):
        bridge.record(db, 1, oid, json.dumps({**report, "operation_token": "unrelated"}))
    with pytest.raises(ValueError):
        bridge.record(db, 1, oid, json.dumps({**report, "changes": report["changes"] * 2}))
    assert bridge.record(db, 1, oid, json.dumps(report))
    assert verification.verify(db, 1, oid)["status"] == "pending"


def test_manual_external_card_scope_and_verification(site):
    from coce_echo.optimizer.inputs import save_settings

    db, _, pkg, _ = site
    card = "https://yandex.ru/maps/org/42/"
    save_settings(db, 1, "yandex", {"url": card, "description": "Старое"})
    ident = optimizer.add(db, 1, pkg, dict(platform="yandex", target=card, field="description",
        subject="", proposed="Новое", reason="Update", keyword_ids=[], evidence=["profile"], priority="normal"))
    optimizer.status(db, 1, pkg, ident, 1, "review")
    optimizer.status(db, 1, pkg, ident, 2, "approved")
    other = service.add_connection(db, 1, "Other card", "manual", "https://yandex.ru/maps/org/43/")
    assert service.preview(db, 1, other, pkg)["conflicts"]
    cid = service.add_connection(db, 1, "Card", "manual", card)
    plan = service.preview(db, 1, cid, pkg)
    oid = service.prepare(db, 1, cid, pkg, plan["token"])
    assert bridge.record(db, 1, oid, note="Владелец сохранил текст в карточке")
    assert verification.verify_manual(db, 1, oid, {ident: ("Новое", card)})["status"] == "verified"


def test_verification_starts_standard_crawler_after_deployment(site, monkeypatch):
    db, _, pkg, cid = site
    mapping = {SITE: "index.html"}
    plan = service.preview(db, 1, cid, pkg, mapping)
    oid = service.apply_local(db, 1, cid, pkg, mapping, plan["token"])
    calls = []

    class ImmediateThread:
        def __init__(self, target, daemon):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(verification, "Thread", ImmediateThread)
    monkeypatch.setattr(verification, "_supervise", lambda path, pid, ident, logger: calls.append((pid, ident)))
    ident, = verification.start(db, 1, oid, None)
    assert calls == [(1, ident)] and crawl.get_scan(db, 1, ident)["site_url"] == SITE
    assert service.operation(db, 1, oid)["status"] == "pending"
    with pytest.raises(ValueError):
        verification.start(db, 1, oid, None)


def test_connect_sections_render(tmp_path, monkeypatch):
    monkeypatch.setenv("COCE_ECHO_DATA_DIR", str(tmp_path))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=15).run()
    app.radio(key="section").set_value("Connect").run()
    for section in ("Подключения", "Пакеты к внедрению", "Предварительный просмотр", "История операций",
                    "Проверка результатов", "Резервные копии"):
        app.radio(key="connect_section_1").set_value(section).run()
        assert not app.exception


def test_connect_ui_applies_selected_file(site, monkeypatch):
    _, root, _, _ = site
    monkeypatch.setenv("COCE_ECHO_DATA_DIR", str(root.parent))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=15).run()
    app.radio(key="section").set_value("Connect").run()
    app.radio(key="connect_section_1").set_value("Предварительный просмотр").run()
    app.text_input(key="connect_plan_1_1_1_path_0").set_value("index.html")
    next(button for button in app.button if button.label == "Проверить и показать разницу").click().run()
    assert app.checkbox and not app.exception
    app.checkbox[0].check().run()
    next(button for button in app.button if button.label == "Применить с резервной копией").click().run()
    assert not app.exception and not app.error
    assert b"<title>New &amp; safe</title>" in (root / "index.html").read_bytes()
