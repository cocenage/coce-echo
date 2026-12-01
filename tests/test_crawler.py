import gzip
import json
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from coce_echo.crawler import storage, transport
from coce_echo.crawler.extract import extract_html
from coce_echo.database import open_database
from coce_echo.projects import create_project


@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.1.1", "169.254.169.254", "::1", "fec0::1", "::ffff:192.168.0.1", "ff02::1"])
def test_dns_rejects_nonpublic_answers(monkeypatch, address):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_, **__: [(0, 0, 0, "", ("8.8.8.8", 443)), (0, 0, 0, "", (address, 443))])
    with pytest.raises(ValueError, match="публич"):
        transport.resolve_public("site.example", 443)


def test_extraction():
    html = """<title>Тест</title><meta name="description" content="Описание">
    <meta name="robots" content="noindex"><link rel="canonical" href="/doc">
    <h1>Статья</h1><h2>Раздел</h2><h3>Подраздел</h3>
    <p>Основной текст статьи и её подробности.</p>
    <a href="/a">Внутри</a><a href="https://other.example/b">Снаружи</a>
    <img src="/i.png" alt="Картинка">
    <script type="application/ld+json">{"@type":"Article","name":"Статья"}</script>"""
    data = extract_html(html, "https://site.example/")
    assert data["title"] == "Тест" and data["description"] == "Описание"
    assert data["headings"] == {"h1": ["Статья"], "h2": ["Раздел"], "h3": ["Подраздел"]}
    assert "Основной текст" in data["text"]
    assert data["internal_links"] == ["https://site.example/a"]
    assert data["external_links"] == ["https://other.example/b"]
    assert data["images"] == [{"url": "https://site.example/i.png", "alt": "Картинка"}]
    assert data["canonical"] == "https://site.example/doc" and data["meta_robots"] == ["noindex"]
    assert data["structured_data"]["json-ld"][0]["@type"] == "Article"


def test_local_controlled_crawl(tmp_path):
    visited = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            visited.append(self.path)
            status, mime, body = {
                "/robots.txt": (200, "text/plain", "User-agent: *\nDisallow: /private\n"),
                "/sitemap.xml": (200, "application/xml", f"<urlset><url><loc>http://site.example:{self.server.server_port}/sitemap-page</loc></url></urlset>"),
                "/": (200, "text/html", '<title>Root</title><a rel="nofollow" href="/nofollow">Nofollow</a><a href="/again">Again</a><a href="/private">Private</a><a href="/missing">Missing</a><a href="/outside">Outside</a><a href="/redirect">Redirect</a><a href="/slow">Slow</a>'),
                "/sitemap-page": (200, "text/html", '<h1>Found</h1><a href="/">Root</a><a href="/deep">Deep</a>'),
                "/slow": (200, "text/html", "<title>Slow</title>"),
                "/new-target": (200, "text/html", "<title>Redirected</title>"),
                "/missing": (404, "text/html", "<p>Missing"),
            }.get(self.path, (302, "text/plain", ""))
            if self.path == "/slow":
                time.sleep(1.5)
            self.send_response(status)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("X-Robots-Tag", "noindex")
            if status == 302:
                location = {"/again": "/", "/redirect": "/new-target"}.get(self.path, "http://127.0.0.1/private")
                self.send_header("Location", location)
            payload = body.encode()
            if self.path == "/new-target":
                payload = gzip.compress(payload)
                self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_):
            pass

    path = tmp_path / "crawl.db"
    with ThreadingHTTPServer(("127.0.0.1", 0), Site) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with open_database(path) as db:
                url = f"http://site.example:{server.server_port}/"
                first = storage.create_scan(db, 1, url, storage.ScanSettings(8, 1, 0, 1))
                second = storage.create_scan(db, 1, url, storage.ScanSettings(1, 0, 0, 3))
                cancelled = storage.create_scan(db, 1, url, storage.ScanSettings())
                interrupted = storage.create_scan(db, 1, url, storage.ScanSettings(8, 1, 0.6, 3))
                other = create_project(db, "Другой", "Пермь")
                storage.cancel_scan(db, other, first)
                assert not storage.get_scan(db, 1, first)["cancel_requested"]
                storage.cancel_scan(db, 1, cancelled)
                assert storage.list_scans(db, other) == []
            # Only this test process injects a controlled TCP endpoint after URL validation.
            worker_code = """
import sys
from pathlib import Path
from coce_echo.crawler import transport, worker
transport.resolve_public = lambda host, port: ['127.0.0.1']
worker.run(Path(sys.argv[1]), 1, int(sys.argv[2]))
"""
            command = [sys.executable, "-c", worker_code, str(path)]
            root = Path(__file__).resolve().parents[1]
            for scan_id in (first, second, cancelled):
                subprocess.run([*command, str(scan_id)], check=True, timeout=25, cwd=root)
            worker = subprocess.Popen([*command, str(interrupted)], cwd=root)
            try:
                with open_database(path) as db:
                    deadline = time.monotonic() + 15
                    while not storage.list_pages(db, 1, interrupted):
                        assert worker.poll() is None and time.monotonic() < deadline
                        time.sleep(0.05)
                    storage.cancel_scan(db, 1, interrupted)
                assert worker.wait(timeout=5) == 0
            finally:
                if worker.poll() is None:
                    worker.kill()
                    worker.wait()
        finally:
            server.shutdown()
            thread.join()
    with open_database(path) as db:
        rows = storage.list_pages(db, 1, first)
        assert sorted(row["status_code"] for row in rows if row["status_code"]) == [200, 200, 200, 302, 404]
        assert any(row["url"].endswith("/outside") and row["error"] for row in rows)
        assert any(row["url"].endswith("/private") and "robots.txt" in row["error"] for row in rows)
        assert not any(row["url"].endswith(("/again", "/deep")) for row in rows)
        redirected = next(row for row in rows if row["url"].endswith("/redirect"))
        assert redirected["final_url"].endswith("/new-target")
        assert redirected["response_bytes"] > 0 and redirected["elapsed_ms"] >= 0
        assert redirected["data"]["title"] == "Redirected"
        assert any(row["url"].endswith("/slow") and row["error"] for row in rows)
        assert rows[0]["data"]["x_robots_tag"] == ["noindex"]
        assert storage.get_scan(db, 1, first)["status"] == "partial"
        assert len(storage.list_pages(db, 1, second)) == 1
        assert storage.get_scan(db, 1, cancelled)["status"] == "cancelled"
        assert storage.list_pages(db, other, first) == []
        assert storage.get_scan(db, 1, interrupted)["status"] == "cancelled"
        kept, = storage.list_pages(db, 1, interrupted)
        assert kept["data"]["title"] == "Root"
    assert not {"/private", "/deep", "/nofollow"} & set(visited)


def test_upgrade_discovery_preserves_source(tmp_path):
    import sqlite3

    from coce_echo.migrations import MIGRATIONS
    from coce_echo.discovery.registry import list_sources

    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    try:
        with db:
            for migration in MIGRATIONS[:2]:
                for statement in migration:
                    db.execute(statement)
            db.execute("PRAGMA user_version=2")
            db.execute("""INSERT INTO discovery_sources (project_id, original_url, normalized_url, added_at)
                          VALUES (1, 'https://example.org/', 'https://example.org/', '2025-01-01')""")
    finally:
        db.close()
    with open_database(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] >= 3
        assert list_sources(db, 1)[0]["original_url"] == "https://example.org/"
        assert storage.list_scans(db, 1) == []
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_crawler_ui_rejects_private_address_and_opens_history(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("COCE_ECHO_DATA_DIR", str(tmp_path))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
    from ui_navigation import navigate

    navigate(app, "Crawler")
    assert app.number_input[0].value == 50
    app.text_input[0].input("http://127.0.0.1/")
    app.button[0].click().run()
    assert app.error and not app.exception
    with open_database(tmp_path / "coce-echo.sqlite3") as db:
        assert storage.list_scans(db, 1) == []
        scan = storage.create_scan(db, 1, "https://example.org", storage.ScanSettings())
        storage.save_page(db, 1, scan, {
            "url": "https://example.org/", "final_url": "https://example.org/", "page_key": "https://example.org/",
            "depth": 0, "status_code": 200, "response_bytes": 30, "elapsed_ms": 44, "error": "",
            "data": {"title": "Снимок для теста"},
        })
        storage.finish_scan(db, 1, scan, "completed", [])
    app.run()
    assert not app.exception and app.dataframe
    assert "Снимок для теста" in str([table.value for table in app.dataframe])


def test_cancel_after_worker_disappears_keeps_only_committed_pages(tmp_path):
    path = tmp_path / "interrupted.sqlite3"
    url = "https://site.example/"
    page = dict(url=url, final_url=url, page_key=url, depth=0, status_code=200,
                response_bytes=42, elapsed_ms=5, error="", data={"title": "Сохранено"})
    with open_database(path) as db:
        scan = storage.create_scan(db, 1, url, storage.ScanSettings())
        assert storage.begin_scan(db, 1, scan)
        storage.save_page(db, 1, scan, page)
    with open_database(path) as db:
        storage.cancel_scan(db, 1, scan)
        assert storage.get_scan(db, 1, scan)["status"] == "cancelled"
        storage.save_page(db, 1, scan, {**page, "page_key": url+"late"})
        storage.finish_scan(db, 1, scan, "completed", [])
        assert len(storage.list_pages(db, 1, scan)) == 1
        assert storage.get_scan(db, 1, scan)["status"] == "cancelled"
