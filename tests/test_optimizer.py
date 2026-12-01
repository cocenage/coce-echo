import json
import sqlite3
from contextlib import closing
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest

from coce_echo.crawler import storage as crawl
from coce_echo.database import open_database
from coce_echo.intelligence import store as intelligence
from coce_echo.media import engine, library as media
from coce_echo.migrations import MIGRATIONS
from coce_echo.optimizer import exchange, inputs, store
from coce_echo.projects import create_project
from coce_echo.semantic import storage as semantic

SITE = "https://example.org/"


def scan(db, title):
    ident = crawl.create_scan(db, 1, SITE, crawl.ScanSettings())
    for url, value in [(SITE, title), (SITE + "catalog", "Каталог")]:
        crawl.save_page(db, 1, ident, dict(url=url, final_url=url, page_key=url, depth=0,
                        status_code=200, response_bytes=1, elapsed_ms=10, error="",
                        data={"title": value, "headings": {"h1": ["Услуги"]},
                              "images": [{"url": SITE+"gym.jpg", "alt": None}]}))
    crawl.finish_scan(db, 1, ident, "completed", [])
    return ident


@pytest.fixture
def saved(tmp_path):
    with open_database(tmp_path / "db.sqlite") as db:
        audit = intelligence.create(db, 1, scan(db, "Старый Title"), [])
        package = store.create(db, 1, audit, "Пакет")
        yield db, audit, package


def proposal(**overrides):
    return dict(platform="website", target=SITE, field="title", subject="", proposed="Новый Title",
                reason="Уточнить услугу", keyword_ids=[], evidence=["profile"], priority="normal") | overrides


def transition(db, package, ident, status):
    revision = store.change(db, 1, package, ident)["revision"]
    store.status(db, 1, package, ident, revision, status)


def test_migrate_06_with_saved_media(tmp_path):
    path = tmp_path / "db.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        for migration in MIGRATIONS[:6]:
            for command in migration:
                db.execute(command)
        db.execute("PRAGMA user_version=6")
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        image = BytesIO()
        Image.new("RGB", (10, 10)).save(image, "PNG")
        ident, _ = media.add(db, 1, "test.png", image.getvalue())
    with open_database(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] >= 7
        assert media.original(db, 1, ident) == image.getvalue()
        assert not store.packages(db, 1)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_status_staleness_undo_and_evidence(saved):
    db, _, pid = saved
    semantic.add_keywords(db, 1, [{"phrase": "Тренажёры"}], "manual")
    key = semantic.keywords(db, 1)[0]["id"]
    data = proposal(keyword_ids=[key], evidence=["scan:1/page:1"], proposed="Каталог")
    ident = store.add(db, 1, pid, data)
    assert store.change(db, 1, pid, ident)["basis"]["original"] == "Старый Title"
    report = store.audit(db, 1, pid)
    assert store.duplicates(db, 1, pid, report, data | {"id": ident}) == ["Совпадение Title: " + SITE + "catalog"]
    with pytest.raises(ValueError):
        store.add(db, 1, pid, data)
    with pytest.raises(ValueError):
        transition(db, pid, ident, "implemented")
    transition(db, pid, ident, "review")
    scan(db, "Изменённый Title")
    with pytest.raises(ValueError, match="Исходные"):
        transition(db, pid, ident, "approved")
    with pytest.raises(ValueError, match="обновлено"):
        store.edit(db, 1, pid, ident, 1, data)
    store.edit(db, 1, pid, ident, 2, data, refresh=True)
    transition(db, pid, ident, "review")
    transition(db, pid, ident, "approved")
    transition(db, pid, ident, "implemented")
    transition(db, pid, ident, "verified")
    store.undo(db, 1, pid, ident, 7)
    store.undo(db, 1, pid, ident, 8)
    entries = store.history(db, 1, pid, ident)
    assert [row["status"] for row in entries[:2]] == ["approved", "implemented"]
    assert entries[-1]["basis"]["original"] == "Старый Title"
    assert entries[0]["basis"]["original"] == "Изменённый Title"
    assert entries[0]["keyword_ids"] == [key]


def test_project_boundaries_and_validation(saved):
    db, audit, pkg = saved
    other = create_project(db, "Другой", "Омск")
    semantic.add_keywords(db, other, [{"phrase": "Фитнес"}], "manual")
    other_key = semantic.keywords(db, other)[0]["id"]
    for data in (proposal(keyword_ids=[other_key]), proposal(evidence=["scan:7/page:2"]),
                 proposal(target="https://other.example/"), proposal(field="schema", proposed="не JSON")):
        with pytest.raises(ValueError):
            store.add(db, 1, pkg, data)
    with pytest.raises(ValueError):
        store.create(db, other, audit, "Другой пакет")
    with pytest.raises(ValueError):
        exchange.export_data(db, other, pkg)
    assert not store.changes(db, 1, pkg)


def test_local_facts_discrepancies_and_review_drafts(saved):
    db, _, pkg = saved
    inputs.save_settings(db, 1, "facts", {"name": "Fitnes Sfera", "phone": "+7 900 123-45-67", "address": "Дом 1"})
    inputs.save_settings(db, 1, "brand", {"style": "По существу", "signature": "Команда зала"})
    card = "https://maps.example/card"
    inputs.save_settings(db, 1, "yandex", {"url": card, "name": "Сфера", "phone": "8 900 123 45 67", "address": "Дом 2"})
    assert {entry["field"] for entry in inputs.discrepancies(db, 1)} == {"Адрес", "Название"}
    with pytest.raises(ValueError, match="подтверждённым"):
        store.add(db, 1, pkg, proposal(platform="yandex", target=card, field="name", proposed="Fitnes Sfera Фитнес"))
    ident = store.add(db, 1, pkg, proposal(platform="yandex", target=card, field="name", proposed="Fitnes Sfera"))
    assert store.change(db, 1, pkg, ident)["basis"]["original"] == "Сфера"
    rows = inputs.review_csv("platform,reference,author,body\nyandex,ref-1,Анна,Спасибо за занятие\n")
    assert inputs.add_reviews(db, 1, rows) == 1
    assert inputs.add_reviews(db, 1, rows) == 0
    review = inputs.reviews(db, 1)[0]
    assert "reviews" not in exchange.context(db, 1, pkg)
    ctx = exchange.context(db, 1, pkg, review_ids=[review["id"]])
    assert ctx["reviews"] == [review]
    assert ctx["brand"]["signature"] == "Команда зала"
    response = proposal(platform="yandex", target=str(review["id"]), field="review_response",
                        proposed="Анна, спасибо за отзыв!\nКоманда зала")
    raw = json.dumps({"schema_version": "0.7", "package_token": ctx["package_token"], "proposals": [response]})
    preview = exchange.preview(db, 1, pkg, raw)
    invalid = json.dumps({"schema_version": "0.7", "package_token": ctx["package_token"],
                          "proposals": [response, proposal(platform="foreign")]})
    with pytest.raises(ValueError, match="Строка 2"):
        exchange.import_drafts(db, 1, pkg, invalid, exchange.preview_token(preview))
    assert len(store.changes(db, 1, pkg)) == 1
    inputs.save_settings(db, 1, "brand", {"signature": "Сфера"})
    with pytest.raises(ValueError, match="предварительный"):
        exchange.import_drafts(db, 1, pkg, raw, exchange.preview_token(preview))
    with pytest.raises(ValueError):
        exchange.preview(db, 1, pkg, raw.replace('"0.7"', '"0.8"'))
    preview = exchange.preview(db, 1, pkg, raw)
    response_id, = exchange.import_drafts(db, 1, pkg, raw, exchange.preview_token(preview))
    transition(db, pkg, response_id, "rejected")
    assert store.change(db, 1, pkg, response_id)["origin"] == "chatgpt"


def test_export_with_approved_materials_and_photo(saved):
    db, _, pkg = saved
    ident = store.add(db, 1, pkg, proposal(proposed="=Title"))
    store.add(db, 1, pkg, proposal(field="alt", subject=SITE+"gym.jpg", proposed="Зал"))
    transition(db, pkg, ident, "review")
    transition(db, pkg, ident, "approved")
    if not engine.executable():
        pytest.skip("ExifTool required for real image integration")
    original = BytesIO()
    Image.new("RGB", (10, 10)).save(original, "PNG")
    asset, _ = media.add(db, 1, "test.png", original.getvalue())
    result = media.process(db, 1, asset, "Website", media.profiles(db, 1)["Website"])
    other = create_project(db, "Другой", "Омск")
    foreign_asset, _ = media.add(db, other, "test.png", original.getvalue())
    foreign_result = media.process(db, other, foreign_asset, "Website", media.profiles(db, other)["Website"])
    with pytest.raises(ValueError, match="не найден"):
        store.attach(db, 1, pkg, foreign_result, "website", SITE, "")
    store.attach(db, 1, pkg, result, "website", SITE, "Тренировки")
    data = exchange.export_data(db, 1, pkg)
    assert "'=Title" in exchange.csv_export(data).decode("utf-8-sig")
    assert "Чек-лист внедрения" in exchange.markdown(data)
    with ZipFile(BytesIO(exchange.approved_zip(db, 1, pkg))) as archive:
        manifest = json.loads(archive.read("photos/manifest.json"))["results"][0]
        assert manifest["placements"] == [{"platform": "website", "target": SITE, "service": "Тренировки"}]
        assert archive.read(manifest["archive_path"]) == media.result_bytes(db, 1, result)
        assert manifest["archive_path"] in archive.read("photos/manifest.csv").decode()
        doc = json.loads(archive.read("package.json"))
        assert [row["id"] for row in doc["changes"]] == [ident]
    scan(db, "Другое значение")
    with ZipFile(BytesIO(exchange.approved_zip(db, 1, pkg))) as archive:
        assert json.loads(archive.read("package.json"))["changes"] == []


def test_optimizer_workspace_in_app(tmp_path, monkeypatch):
    monkeypatch.setenv("COCE_ECHO_DATA_DIR", str(tmp_path))
    with open_database(tmp_path / "coce-echo.sqlite3") as db:
        intelligence.create(db, 1, scan(db, "Старый Title"), [])
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
    from ui_navigation import navigate

    navigate(app, "Optimizer")
    def field(widgets, label):
        return next(widget for widget in widgets if widget.label == label)
    field(app.text_input, "Название пакета").input("Пакет для разработчика")
    field(app.button, "Создать пакет").click().run()
    assert not app.exception and not app.error
    field(app.radio, "Изменения").set_value("Новый черновик").run()
    field(app.text_area, "Предлагаемое значение").input("Новый Title")
    field(app.text_area, "Обоснование").input("Уточнить услугу")
    field(app.button, "Сохранить черновик").click().run()
    assert not app.exception and not app.error
    field(app.radio, "Изменения").set_value("Чек-лист").run()
    for status in ("review", "approved"):
        field(app.selectbox, "Следующий статус").select(status)
        field(app.button, "Установить статус").click().run()
        assert not app.exception and not app.error
    field(app.radio, "Раздел пакета").set_value("Экспорт").run()
    assert not app.exception and not app.error
    assert any("для ZIP: 1" in caption.value for caption in app.caption)


def test_zip_excludes_keywords_used_only_by_drafts(saved):
    db, _, pkg = saved
    semantic.add_keywords(db, 1, [{"phrase": "Только для черновика"}], "manual")
    key, = semantic.keywords(db, 1)
    store.add(db, 1, pkg, proposal(keyword_ids=[key["id"]]))
    with ZipFile(BytesIO(exchange.approved_zip(db, 1, pkg))) as archive:
        assert json.loads(archive.read("package.json"))["keywords"] == []


def test_stale_after_scan_started_at_target_page(saved):
    db, _, pkg = saved
    target = SITE + "catalog"
    ident = store.add(db, 1, pkg, proposal(target=target))
    latest = crawl.create_scan(db, 1, target, crawl.ScanSettings())
    crawl.save_page(db, 1, latest, dict(url=target, final_url=target, page_key=target, depth=0,
                    status_code=200, response_bytes=30, elapsed_ms=10, error="", data={"title": "Новый каталог"}))
    crawl.finish_scan(db, 1, latest, "completed", [])
    assert store.stale(db, 1, store.audit(db, 1, pkg), store.change(db, 1, pkg, ident))


def test_database_rejects_foreign_photo_placement(saved):
    db, _, pkg = saved
    # A direct SQL write exercises the FK separately from the application-level ownership check.
    other = create_project(db, "Второй", "Омск")
    raw = BytesIO()
    Image.new("RGB", (1, 1)).save(raw, "PNG")
    asset, _ = media.add(db, other, "test.png", raw.getvalue())
    with db:
        result = db.execute("""INSERT INTO media_results(project_id,asset_id,size,filename,manifest,output)
                               VALUES(?,?,?,?,'{}',?)""", (other, asset, len(raw.getvalue()), "test.png", raw.getvalue())).lastrowid
    with pytest.raises(sqlite3.IntegrityError), db:
        db.execute("INSERT INTO optimizer_media VALUES(?,?,?,?,?,?)", (1, pkg, result, "website", SITE, ""))
