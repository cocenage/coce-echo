import pytest

from coce_echo.database import open_database
from coce_echo.projects import create_project
from coce_echo.semantic import analysis, exchange, storage


def test_imports_keep_exact_dedup_and_provenance(tmp_path):
    with open_database(tmp_path / "db") as db:
        storage.add_keywords(db, 1, [{"phrase": " Абонементы  в зал "}], "crawler")
        rows = exchange.wordstat("Фраза;Частотность;Регион\nабонементы в зал;1 200;Омск\n".encode(), "report.csv")
        storage.add_keywords(db, 1, rows, "wordstat")
        storage.add_keywords(db, 1, rows, "wordstat")
        key, = storage.keywords(db, 1)
        assert key["phrase"] == " Абонементы  в зал "
        assert key["normalized"] == "абонементы в зал"
        assert key["status"] != "candidate"
        assert [(row["source"], row["frequency"]) for row in key["evidence"]] == [("crawler", None), ("wordstat", 1200)]
        other = create_project(db, "Другой", "Томск")
        assert storage.keywords(db, other) == []
        with pytest.raises(ValueError):
            storage.edit_keyword(db, other, key["id"], None, "normal", "", "candidate", "")


def test_morphology_and_fielded_matching():
    assert analysis.lemmas("Абонементы в залах") == ("абонемент", "в", "зал")
    data = {"title": "Абонемент в зал", "description": "Скидки", "headings": {"h1": ["Абонемент в", "зал"]},
            "text": "Абонементами в зале пользуются каждый день"}
    assert analysis.match_fields("Абонементы в залах", data) == ["Title", "Текст"]
    assert analysis.match_fields("зал", {"text": "вокзал"}) == []
    found = analysis.candidates([{"final_url": "https://example.org/", "status_code": 200, "data": data}], [], ["скидка"])
    assert any(row["phrase"] == "Абонемент в зал" for row in found)
    assert all("скидка" not in analysis.lemmas(row["phrase"]) for row in found)


def test_clustering_undo_preserves_manual_moves(tmp_path):
    with open_database(tmp_path / "db") as db:
        storage.add_keywords(db, 1, [{"phrase": p} for p in ("абонемент фитнес", "фитнес абонементы", "ремонт машины")], "manual")
        assert storage.auto_group(db, 1) == 1
        first, second, third = storage.keywords(db, 1)
        assert first["cluster_id"] == second["cluster_id"] and third["cluster_id"] is None
        manual = storage.save_cluster(db, 1, "Фитнес")
        storage.edit_keyword(db, 1, first["id"], manual, "high", "commercial", "confirmed", "https://example.org/")
        storage.undo_group(db, 1)
        first, second, third = storage.keywords(db, 1)
        assert first["cluster_id"] == manual and second["cluster_id"] is None
        assert first["target_url"] == "https://example.org/"


def test_invalid_import_is_atomic(tmp_path):
    with open_database(tmp_path / "db") as db:
        with pytest.raises(ValueError):
            storage.add_keywords(db, 1, [{"phrase": "первый"}, {"phrase": "второй", "frequency": -1}], "wordstat")
        assert storage.keywords(db, 1) == []
    with pytest.raises(ValueError):
        exchange.chatgpt('{"schema_version":"0.4","keywords":[{"phrase":"зал","frequency":900}]}')


def test_xlsx_and_chatgpt_import(tmp_path):
    from io import BytesIO

    from openpyxl import Workbook

    book = Workbook()
    book.active.append(["Запросы", "Число запросов"])
    book.active.append(["фитнес", 0])
    book.active.append(["йога", None])
    file = BytesIO()
    book.save(file)
    book.close()
    with open_database(tmp_path / "db") as db:
        rows = exchange.wordstat(file.getvalue(), "report.xlsx", "Пыть-Ях")
        storage.add_keywords(db, 1, rows, "wordstat")
        storage.add_keywords(db, 1, exchange.chatgpt(
            '{"schema_version":"0.4","keywords":[{"phrase":"йога для начинающих"}]}'
        ), "chatgpt")
        first, second, third = storage.keywords(db, 1)
        assert first["evidence"][0]["frequency"] == 0
        assert second["evidence"][0]["frequency"] is None
        assert second["evidence"][0]["region"] == "Пыть-Ях"
        assert third["status"] == "candidate" and third["evidence"][0]["frequency"] is None


def test_upgrade_crawler_preserves_scan_and_matches_fields(tmp_path):
    import sqlite3

    from coce_echo.crawler import storage as crawl
    from coce_echo.migrations import MIGRATIONS

    path = tmp_path / "v3.db"
    db = sqlite3.connect(path)
    try:
        with db:
            for migration in MIGRATIONS[:3]:
                for statement in migration:
                    db.execute(statement)
            db.execute("PRAGMA user_version=3")
            db.execute("""
                INSERT INTO crawl_scans(id,project_id,site_url,settings,status,created_at)
                VALUES(1,1,'https://example.org','{}','completed','2026-01-01')
            """)
            crawl.save_page(db, 1, 1, {"url": "https://example.org/", "final_url": "https://example.org/",
                "page_key": "https://example.org/", "depth": 0, "status_code": 200, "response_bytes": 42,
                "elapsed_ms": 100, "error": "", "data": {"title": "Фитнес Клуб", "headings": {"h2": ["Фитнес клубы"]}}})
    finally:
        db.close()
    with open_database(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] >= 4
        storage.add_keywords(db, 1, [{"phrase": "Фитнес клуб"}, {"phrase": "Клубы фитнеса"}], "manual")
        first, second = storage.keywords(db, 1)
        assert analysis.coverage([first, second], crawl.list_pages(db, 1, 1)) == {
            first["id"]: [{"url": "https://example.org/", "fields": ["Title", "H2"]}], second["id"]: []}
        assert analysis.similar(first, [first, second]) == [(100, second)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_semantic_ui_import_and_edit(tmp_path, monkeypatch):
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("COCE_ECHO_DATA_DIR", str(tmp_path))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
    from ui_navigation import navigate

    navigate(app, "Semantic")
    section = lambda: app.radio(key="semantic_section_1")
    section().set_value("Импорт и экспорт").run()
    app.text_area[0].input('{"schema_version":"0.4","keywords":[{"phrase":"спортзал"}]}')
    next(button for button in app.button if button.label == "Импорт кандидатов ChatGPT").click().run()
    assert app.success and not app.exception
    section().set_value("Ключи").run()
    assert app.dataframe[0].value["Статус"].tolist() == ["Кандидат"]
    next(field for field in app.text_input if field.label == "Целевая страница сайта").input("https://example.org/gym")
    next(button for button in app.button if button.label == "Сохранить ключ").click().run()
    assert app.success and not app.exception
    with open_database(tmp_path / "coce-echo.sqlite3") as db:
        assert storage.keywords(db, 1)[0]["target_url"] == "https://example.org/gym"
    for page in ("Кластеры", "Покрытие"):
        section().set_value(page).run()
        assert not app.exception
