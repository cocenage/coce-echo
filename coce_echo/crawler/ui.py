"""Streamlit controls and snapshot views."""

import csv
import json
from io import StringIO
from pathlib import Path

import streamlit as st

from coce_echo.database import open_database
from coce_echo.discovery.profiles import get_profile
from coce_echo.discovery.registry import list_sources

from . import storage
from .transport import checked_url
from .worker import launch

STATUSES = {
    "queued": "В очереди", "running": "Идёт обход", "completed": "Завершено",
    "partial": "Завершено частично", "cancelled": "Отменено", "failed": "Ошибка",
}
ACTIVE = {"queued", "running"}
PAGE_COLUMNS = {
    "url": "URL", "final_url": "Конечный URL", "status_code": "HTTP",
    "depth": "Глубина", "response_bytes": "Размер, байт", "elapsed_ms": "Время, мс", "error": "Ошибка",
}
EXTRACTED = {
    "title": "Title", "description": "Meta Description", "headings": "Заголовки H1–H3",
    "text": "Основной текст", "internal_links": "Внутренние ссылки", "external_links": "Внешние ссылки",
    "images": "Изображения и ALT", "canonical": "Canonical", "meta_robots": "Meta Robots",
    "x_robots_tag": "X-Robots-Tag", "structured_data": "Schema.org и JSON-LD", "warnings": "Ошибки извлечения",
}


def _site_options(db, project_id):
    options = {}
    profile_url = get_profile(db, project_id)["website"]
    candidates = [(profile_url, "Собственный сайт")] if profile_url else []
    candidates += [(row["original_url"], "Discovery") for row in list_sources(db, project_id)
                   if row["source_type"] == "website"]
    for url, label in candidates:
        try:
            options.setdefault(checked_url(url), f"{label} · {url}")
        except ValueError:
            continue
    return options


def _csv(pages):
    file = StringIO()
    columns = [*PAGE_COLUMNS, *EXTRACTED]
    writer = csv.DictWriter(file, fieldnames=columns)
    writer.writeheader()
    for page in pages:
        values = {}
        for field in columns:
            value = page.get(field, page["data"].get(field))
            if isinstance(value, (list, dict)):
                value = json.dumps(value, ensure_ascii=False)
            elif isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                value = "'" + value
            values[field] = value
        writer.writerow(values)
    return file.getvalue().encode("utf-8-sig")


def _results(path, project_id, scan_id, was_active):
    with open_database(path) as db:
        scan = storage.get_scan(db, project_id, scan_id)
        pages = storage.list_pages(db, project_id, scan_id)
        if scan["status"] in ACTIVE:
            if st.button("Отменить сканирование", disabled=bool(scan["cancel_requested"])):
                storage.cancel_scan(db, project_id, scan_id)
                st.rerun(scope="app")

    status = STATUSES[scan["status"]]
    attempted, maximum = scan["attempted"], scan["settings"]["max_pages"]
    fraction = 1.0 if scan["status"] == "completed" else min(1.0, attempted / maximum)
    st.progress(fraction, text=f"{status} · обработано {attempted} из {maximum} · снимков {len(pages)}")
    if scan["status"] in ACTIVE and scan["cancel_requested"]:
        st.caption("Запрошена отмена. Приложение ожидает завершения текущего запроса.")
    if scan["notes"]:
        with st.expander("Robots.txt, Sitemap и ошибки"):
            for note in scan["notes"]:
                st.text(note)
    if pages:
        st.dataframe([{label: row[key] for key, label in PAGE_COLUMNS.items()} for row in pages], hide_index=True)
        rows = {row["id"]: row for row in pages}
        selected = st.selectbox("Снимок страницы", list(rows), format_func=lambda key: rows[key]["url"], key=f"page_{project_id}_{scan_id}")
        data = rows[selected]["data"]
        st.json({label: data[key] for key, label in EXTRACTED.items() if key in data})
    csv_button, json_button = st.columns(2)
    csv_button.download_button("Экспорт CSV", lambda: _csv(pages), file_name=f"crawl-{scan_id}.csv", mime="text/csv")
    json_button.download_button(
        "Экспорт JSON", lambda: json.dumps({"scan": scan, "pages": pages}, ensure_ascii=False, indent=2),
        file_name=f"crawl-{scan_id}.json", mime="application/json",
    )
    if was_active and scan["status"] not in ACTIVE:
        st.rerun(scope="app")


def render_crawler(db, project_id, logger):
    st.title("Crawler")
    path = Path(db.execute("PRAGMA database_list").fetchone()["file"])
    scans = storage.list_scans(db, project_id)
    options = _site_options(db, project_id)
    busy = any(scan["status"] in ACTIVE for scan in scans)
    site = st.selectbox("Сайт", ["", *options], format_func=lambda key: options.get(key, "Ввести URL вручную"),
                        key=f"crawler_site_{project_id}")
    with st.form(f"crawler_settings_{project_id}"):
        url = site or st.text_input("URL сайта", placeholder="https://example.org")
        a, b = st.columns(2)
        max_pages = a.number_input("Максимум страниц", min_value=1, max_value=1000, value=50)
        max_depth = b.number_input("Глубина", min_value=0, max_value=20, value=3)
        delay = a.number_input("Задержка, с", min_value=0.0, max_value=120.0, value=1.0, step=0.5)
        timeout = b.number_input("Таймаут запроса, с", min_value=1, max_value=120, value=15)
        start = st.form_submit_button("Начать сканирование", type="primary", disabled=busy)
    if start:
        try:
            scan_id = storage.create_scan(db, project_id, url, storage.ScanSettings(max_pages, max_depth, delay, timeout))
        except ValueError as error:
            st.error(str(error))
        else:
            launch(path, project_id, scan_id, logger)
            st.session_state[f"crawl_history_{project_id}"] = scan_id
            st.rerun()
    if scans:
        histories = {row["id"]: row for row in scans}
        selected = st.selectbox(
            "История сканирований", list(histories),
            format_func=lambda key: f"№{key} · {histories[key]['site_url']} · {histories[key]['created_at']}",
            key=f"crawl_history_{project_id}",
        )
        active = histories[selected]["status"] in ACTIVE
        st.fragment(_results, run_every=1 if active else None)(path, project_id, selected, active)
    else:
        st.info("Сканирований пока нет.")
