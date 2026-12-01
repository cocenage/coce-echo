"""A temporary project exercises actual module handoffs and the shipping ZIP."""
import hashlib
import json
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import Thread
from zipfile import ZipFile

import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest

from coce_echo.crawler import storage as crawler
from coce_echo.crawler.ui import _site_options
from coce_echo.database import open_database
from coce_echo.discovery import profiles, queries, registry
from coce_echo.intelligence import store as intelligence
from coce_echo.media import engine, library
from coce_echo.optimizer import exchange, store
from coce_echo.projects import create_project
from coce_echo.semantic import storage as semantic

ROOT = Path(__file__).resolve().parents[1]
BRAND = "Контрольный зал"


class FixtureSite(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/robots.txt":
            body, kind, status = "User-agent: *\nDisallow: /closed\n", "text/plain", 200
        elif self.path == "/":
            title = BRAND if self.headers["Host"].startswith("own.") else "Групповые занятия"
            body = f'<title>{title}</title><h1>{title}</h1><p>Проверка передачи данных.</p><img src="/hall.png">'
            kind, status = "text/html", 200
        else:
            body, kind, status = "", "text/plain", 404
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *_):
        pass


def controlled_scan(db, path, project, url, port):
    scan = crawler.create_scan(db, project, url, crawler.ScanSettings(1, 0, 0, 5))
    # The test subprocess can connect only to our two fixture hosts on this port.
    code = """
import sys
from pathlib import Path
from coce_echo.crawler import transport, worker
def fixture_address(host, port):
    assert host in ('own.example','rival.example') and port == int(sys.argv[4])
    return ['127.0.0.1']
transport.resolve_public = fixture_address
worker.run(Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]))
"""
    subprocess.run([sys.executable, "-c", code, str(path), str(project), str(scan), str(port)],
                   cwd=ROOT, check=True, timeout=30)
    assert crawler.get_scan(db, project, scan)["status"] == "completed"
    return scan


def test_full_lifecycle(tmp_path, monkeypatch):
    if not engine.executable():
        pytest.skip("Complete field scenario requires ExifTool.")
    path = tmp_path / "Полевой тест MVP" / "coce-echo.sqlite3"
    monkeypatch.setenv("COCE_ECHO_DATA_DIR", str(path.parent))
    with open_database(path) as db, ThreadingHTTPServer(("127.0.0.1", 0), FixtureSite) as server:
        port = server.server_port
        own, rival = (f"http://{host}.example:{port}/" for host in ("own", "rival"))
        project = create_project(db, BRAND, "Тестовый город")
        profile = profiles.save_profile(db, project, {"website": own, "services": ["Занятия"]})
        queries.save_queries(db, project, queries.generate_queries(profile))
        org = registry.save_organization(db, project, {"name": "Тестовый конкурент", "city": profile["city"], "website": rival})
        source, = registry.list_sources(db, project)
        assert source["organization_id"] == org
        options = _site_options(db, project)
        assert set(options) == {own, rival}
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            own_scan = controlled_scan(db, path, project, profile["website"], port)
            rival_scan = controlled_scan(db, path, project, source["original_url"], port)
        finally:
            server.shutdown()
            thread.join()
        page, = crawler.list_pages(db, project, own_scan)
        assert page["data"]["title"] == BRAND

    # Run the production Streamlit import handlers (including their source identifiers).
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    from ui_navigation import navigate

    navigate(app, "Semantic")
    app.radio(key=f"semantic_section_{project}").set_value("Импорт и экспорт").run()
    for label in ("Добавить включённые запросы Discovery", "Извлечь кандидатов Crawler"):
        if "Crawler" in label:
            app.selectbox(key=f"extract_{project}").select(own_scan).run()
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception and not app.error

    with open_database(path) as db:
        key = next(k for k in semantic.keywords(db, project) if k["phrase"] == BRAND)
        evidence = {e["source"]: e for e in key["evidence"]}
        query = next(q for q in queries.list_queries(db, project) if q["text"] == BRAND)
        assert evidence["discovery"]["source_ref"] == str(query["id"])
        assert evidence["crawler"]["source_ref"] == f"{own} · снимок №{own_scan}"
        audit = intelligence.create(db, project, own_scan, [rival_scan])
        report = intelligence.load(db, project, audit)
        assert report["comparison"][1]["organization_ids"] == [org]
        assert report["comparison"][0]["matches"][str(key["id"])][0]["url"] == own
        opportunity = next(o for o in report["opportunities"] if o["category"] == "images")
        ref, = opportunity["evidence"]
        assert ref == f'scan:{own_scan}/page:{page["id"]}'
        link = ref + " " + own + "hall.png"
        assert audit in library.missing_alt(db, project)[link]["audits"]
        raw = BytesIO()
        Image.new("RGB", (16, 12), "green").save(raw, "PNG")
        asset, _ = library.add(db, project, "../контроль.png", raw.getvalue())
        library.update(db, project, asset, {"keyword_ids": [key["id"]], "alt": "Зелёный фон",
                                            "missing_alt_ref": link, "target_url": own})
        photo = library.process(db, project, asset, "Website", library.profiles(db, project)["Website"])
        manifest = library.history(db, project)[0]["manifest"]
        pkg = store.create(db, project, audit, "Полевой тест")
        change = store.add(db, project, pkg, dict(platform="website", target=own, field="alt", subject=own+"hall.png",
                           proposed=manifest["alt"], reason=opportunity["description"], keyword_ids=manifest["keyword_ids"],
                           evidence=opportunity["evidence"], priority=opportunity["priority"]))
        store.attach(db, project, pkg, photo, "website", own, profile["services"][0])
        for revision, status in enumerate(("review", "approved"), 1):
            store.status(db, project, pkg, change, revision, status)
        with ZipFile(BytesIO(exchange.approved_zip(db, project, pkg))) as archive:
            assert archive.testzip() is None
            doc = json.loads(archive.read("package.json"))
            exported, = doc["changes"]
            assert exported["id"] == change and exported["status"] == "approved"
            assert exported["basis"]["original"] == {"alt": None}
            assert doc["keywords"][0]["id"] == key["id"]
            assert doc["evidence"][ref]["id"] == page["id"]
            image, = doc["photos"]
            assert image["original_sha256"] == hashlib.sha256(raw.getvalue()).hexdigest()
            assert image["missing_alt_ref"] == link and image["alt"] == exported["proposed"]
            assert archive.read(image["archive_path"]) == library.result_bytes(db, project, photo)
        assert library.original(db, project, asset) == raw.getvalue()
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        for read in (queries.list_queries, registry.list_sources, crawler.list_scans, semantic.keywords,
                     intelligence.history, library.assets, store.packages):
            assert read(db, 1) == []
        with pytest.raises(ValueError):
            exchange.approved_zip(db, 1, pkg)


def test_upgrade_07_keeps_attached_media_and_audit(tmp_path, monkeypatch):
    from coce_echo import database

    path = tmp_path / "0.7.sqlite3"
    with monkeypatch.context() as patch:
        patch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:7])
        with open_database(path) as db, db:
            scan = crawler.create_scan(db, 1, "https://example.org", crawler.ScanSettings())
            crawler.finish_scan(db, 1, scan, "failed", ["Контроль миграции"])
            audit = intelligence.create(db, 1, scan, [])
            pkg = store.create(db, 1, audit, "Существующий пакет")
            raw = BytesIO()
            Image.new("RGB", (4, 4)).save(raw, "PNG")
            asset, _ = library.add(db, 1, "зал.png", raw.getvalue())
            ident = db.execute("""INSERT INTO media_results(project_id,asset_id,size,filename,manifest,output)
                                  VALUES(1,?,?,?,'{}',?)""",
                               (asset, len(raw.getvalue()), "зал.png", raw.getvalue())).lastrowid
            store.attach(db, 1, pkg, ident, "website", "https://example.org", "Занятия")
            before = store.photos(db, 1, pkg)
    with open_database(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == len(database.MIGRATIONS)
        assert store.photos(db, 1, pkg) == before
        assert intelligence.load(db, 1, audit)["inputs"]["sites"][0]["scan"]["id"] == scan
        assert library.result_bytes(db, 1, ident) == library.original(db, 1, asset) == raw.getvalue()
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_file_boundaries():
    from coce_echo.discovery import exchange as discovery
    from coce_echo.semantic import exchange as words

    with pytest.raises(ValueError, match="2 МБ"):
        discovery.parse_import(b"x" * (discovery.MAX_FILE_BYTES + 1), "csv")
    with pytest.raises(ValueError, match="5 МиБ"):
        words.wordstat(b"x" * (words.MAX_BYTES + 1), "book.xlsx")
    with pytest.raises(ValueError, match="прочитать XLSX"):
        words.wordstat(b"not a workbook", "book.xlsx")
    with pytest.raises(ValueError, match="40 МиБ"):
        engine.identify(b"x" * (40 * 1024 * 1024 + 1))
