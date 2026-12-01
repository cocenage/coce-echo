import json

import pytest

from coce_echo.crawler import storage as crawl
from coce_echo.database import open_database
from coce_echo.discovery.profiles import save_profile
from coce_echo.projects import create_project
from coce_echo.semantic import storage as semantic
from coce_echo.intelligence import engine, store, exchange


def page(i, url, data, status=200):
    return dict(id=i, url=url, final_url=url, data=data, status_code=status, depth=0,
                page_key=url, response_bytes=None, elapsed_ms=None, error="")


def html(title):
    return dict(title=title, description="Описание", headings={"h1": [title], "h2": [], "h3": []},
                text="Текст страницы", internal_links=[], images=[], canonical="", meta_robots=[], x_robots_tag=[],
                structured_data={"json-ld": [], "microdata": [], "rdfa": []}, warnings=[])


def test_rules_use_only_observations():
    url = "https://example.org/"
    data = html("Зал")
    data.update(internal_links=[url+"bad", url+"unknown"], images=[{"url":url+"img", "alt":None},
                {"url":url+"decorative", "alt":""}], meta_robots=["noindex"], canonical=url+"bad")
    second = html(" Зал ")
    second["headings"]["h1"] = ["Зал", "Занятия"]
    pages = [page(1, url, data), page(2, url+"two", second),
             page(3,url+"bad",{},404), page(4,url+"unknown",{},None)]
    scan = dict(id=7, site_url=url, notes=["Ошибка Sitemap (https://example.org/sitemap.xml): XML"])
    findings = engine.audit_site(scan, pages)
    codes = {f["rule"] for f in findings}
    assert {"http_error", "broken_link", "canonical_http", "noindex", "multiple_h1", "duplicate_title",
            "duplicate_description", "missing_alt", "sitemap"} <= codes
    links = [f for f in findings if f["rule"]=="broken_link"]
    assert len(links)==1 and "scan:7/page:3" in links[0]["evidence"]
    assert not any("scan:7/page:4" in f["evidence"] for f in findings)
    assert next(f for f in findings if f["rule"]=="multiple_h1")["severity"] == "warning"
    assert not engine.audit_site({**scan,"notes":[]}, [page(8,url,{"title": "Есть"})])


def test_comparison_history_and_import(tmp_path):
    with open_database(tmp_path/"audit.db") as db:
        own_url, rival_url = "https://own.example/", "https://other.example/"
        save_profile(db,1,{"website":own_url,"services":["Йога"]})
        semantic.add_keywords(db,1,[{"phrase":"Йога"}],"manual")
        ids = []
        for url, title in [(own_url,"Зал"),(rival_url,"Йога")]:
            sid = crawl.create_scan(db,1,url,crawl.ScanSettings())
            crawl.save_page(db,1,sid,page(1,url,html(title)))
            crawl.finish_scan(db,1,sid,"completed",[])
            ids.append(sid)
        audit = store.create(db,1,ids[0],ids[1:])
        report = store.load(db,1,audit)
        assert [site["keywords_covered"] for site in report["comparison"]] == [0,1]
        ops = report["opportunities"]
        gap = next(o for o in ops if o["category"]=="keyword")
        assert gap["priority"]=="high" and gap["origin"]=="local"
        assert any(o["category"]=="service" for o in ops)
        assert all(o["evidence"] for o in ops)
        save_profile(db,1,{"services":["Бокс"]})
        assert store.load(db,1,audit)["inputs"]["profile"]["services"] == ["Йога"]
        other = create_project(db,"Второй","Омск")
        assert store.history(db,other)==[]
        with pytest.raises(ValueError):
            store.create(db,other,ids[0],[])
        with pytest.raises(ValueError):
            store.load(db,other,audit)
        item = dict(description="Проверить раздел услуг", evidence=gap["evidence"],
                    priority="normal", complexity="low", target_url=own_url)
        payload = dict(schema_version="0.5", audit_token=report["audit_token"], recommendations=[item])
        raw = json.dumps(payload)
        assert len(exchange.preview(report,raw))==1
        assert store.load(db,1,audit)["opportunities"]==ops
        with pytest.raises(ValueError):
            exchange.apply(db,1,audit,json.dumps({**payload,"recommendations":[item,{**item,"evidence":["fake"]}]}))
        assert exchange.apply(db,1,audit,raw)==1
        assert exchange.apply(db,1,audit,raw)==0
        rec = store.load(db,1,audit)["opportunities"][-1]
        assert rec["origin"]=="external"
        store.set_status(db,1,audit,rec["id"],"done")
        assert store.load(db,1,audit)["opportunities"][-1]["status"]=="done"


def test_content_metadata_policy_and_local_schema_context():
    url = "https://own.example/"
    long_text = " ".join(["Тренировка в спортивном зале"] * 6)
    data = {**html(""), "description": "", "headings": {"h1": []}, "text": long_text}
    second = {**html("Новости"), "text": long_text, "warnings": ["Не удалось разобрать разметку json-ld."]}
    pages = [page(1, url, data), page(2, url+"news", second)]
    scan = dict(id=1, site_url=url, notes=["robots: DNS timeout", "Sitemap: HTTP 200, найдено адресов: 2 (url)"])
    findings = engine.audit_site(scan, pages, local_business=True)
    rules = {item["rule"] for item in findings}
    assert {"missing_title","missing_description","missing_h1","duplicate_text","schema_parse","robots","local_schema"} <= rules
    assert "sitemap" not in rules
    assert next(f for f in findings if f["rule"]=="duplicate_text")["evidence"] == ["scan:1/page:1","scan:1/page:2"]
    assert "local_schema" not in {f["rule"] for f in engine.audit_site(scan, pages)}


def test_unknown_content_and_partial_cluster_coverage():
    url = "https://site.example/"
    inputs = {"profile":{"services":["Йога"],"website":url}, "organizations":[],
              "keywords":[{"id":1,"status":"confirmed","phrase":"йога","cluster_id":1,
                           "target_url":"","priority":"normal"},
                          {"id":2,"status":"confirmed","phrase":"бассейн","cluster_id":1,
                           "target_url":"","priority":"normal"}],
              "clusters":[{"id":1,"name":"Спорт"}],
              "sites":[{"role":"own","scan":{"id":3,"site_url":url,"notes":[]},
                        "pages":[page(1,url,{"title":"Есть заголовок", "headings":None, "description":None, "text":None})]}]}
    comparisons, findings, ops = engine.analyze(inputs)
    assert not findings and comparisons[0]["keywords_covered"] is None
    assert comparisons[0]["clusters"][0]["covered"] is None
    assert not {"keyword","service","cluster"} & {o["category"] for o in ops}
    inputs["sites"][0]["pages"][0]["data"] = html("Йога")
    comparisons, _, ops = engine.analyze(inputs)
    topic, = comparisons[0]["clusters"]
    assert (topic["covered"],topic["total"]) == (1,2)
    assert comparisons[0]["matches"]["1"][0]["fields"] == ["Title","H1"]
    gap = next(o for o in ops if o["category"]=="keyword")
    assert gap["priority"] == "normal"
    assert any(o["category"]=="cluster" and "cluster:1" in o["evidence"] for o in ops)


def test_upgrade_04_preserves_keywords_and_audit_history(tmp_path):
    import sqlite3
    from coce_echo.migrations import MIGRATIONS

    path = tmp_path / "v4.sqlite3"
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    try:
        with db:
            for migration in MIGRATIONS[:4]:
                for statement in migration:
                    db.execute(statement)
            db.execute("PRAGMA user_version=4")
        semantic.add_keywords(db,1,[{"phrase":"спортзал"}],"manual")
        scan = crawl.create_scan(db,1,"https://own.example/",crawl.ScanSettings())
        crawl.finish_scan(db,1,scan,"failed",["robots: timeout"])
    finally:
        db.close()
    with open_database(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] >= 5
        first = store.create(db,1,scan,[])
        second = store.create(db,1,scan,[])
        a, b = store.load(db,1,first), store.load(db,1,second)
        assert a["inputs"]["keywords"][0]["phrase"] == "спортзал"
        assert a["inputs"] == b["inputs"] and a["findings"] == b["findings"]
        assert a["audit_token"] != b["audit_token"]
        assert [row["id"] for row in store.history(db,1)] == [second,first]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_intelligence_ui(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("COCE_ECHO_DATA_DIR",str(tmp_path))
    url = "https://own.example/"
    with open_database(tmp_path/"coce-echo.sqlite3") as db:
        save_profile(db,1,{"website":url})
        scan = crawl.create_scan(db,1,url,crawl.ScanSettings())
        crawl.save_page(db,1,scan,page(1,url,html("")))
        crawl.finish_scan(db,1,scan,"completed",[])
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py")).run()
    from ui_navigation import navigate

    navigate(app, "Intelligence")
    next(b for b in app.button if b.label=="Создать аудит").click().run()
    assert not app.exception and app.dataframe
    for section in ("Сравнение сайтов","Покрытие кластеров","Технический аудит","Возможности","Обмен с ChatGPT"):
        app.radio(key="int_section_1").set_value(section).run()
        assert not app.exception
    with open_database(tmp_path/"coce-echo.sqlite3") as db:
        audit = store.load(db,1,1)
    payload = {"schema_version":"0.5","audit_token":audit["audit_token"],"recommendations":[
        {"description":"Проверить главную","priority":"normal","complexity":"low","target_url":url,"evidence":["scan:1/page:1"]}]}
    app.text_area[0].input(json.dumps(payload)).run()
    assert app.dataframe and not app.exception
    next(b for b in app.button if b.label=="Импортировать рекомендации").click().run()
    assert app.success and not app.exception
