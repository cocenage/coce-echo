"""Streamlit controls and snapshot views."""

import csv
import json
from io import StringIO
from pathlib import Path

import streamlit as st
from coce_echo import research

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
BATCH_STATUSES = {"queued": "Ожидает", "running": "Исследуется", "data": "Получены данные",
                  "partial": "Частичные данные", "robots_denied": "Запрещено robots.txt",
                  "unavailable": "Недоступен", "external_required": "Требуется внешнее исследование"}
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
            if st.button("Отменить сканирование"):
                storage.cancel_scan(db, project_id, scan_id)
                st.rerun(scope="app")

    status = STATUSES[scan["status"]]
    excluded = st.checkbox("Исключить этот снимок из Semantic и Intelligence", value=bool(scan["excluded_from_analysis"]),
                           key=f"exclude_scan_{project_id}_{scan_id}")
    if excluded != bool(scan["excluded_from_analysis"]):
        with open_database(path) as db:
            research.set_scan_excluded(db, project_id, scan_id, excluded)
        st.rerun(scope="app")
    attempted, maximum = scan["attempted"], scan["settings"]["max_pages"]
    fraction = 1.0 if scan["status"] == "completed" else min(1.0, attempted / maximum)
    st.progress(fraction, text=f"{status} · обработано {attempted} из {maximum} · снимков {len(pages)}")
    if scan["notes"]:
        with st.expander("Robots.txt, Sitemap и ошибки"):
            for note in scan["notes"]:
                st.text(note)
    elif scan["status"] == "failed":
        st.warning("Сканирование завершилось без данных. Проверьте доступность сайта и журнал приложения.")
    if pages:
        st.dataframe([{label: row[key] for key, label in PAGE_COLUMNS.items()} for row in pages], hide_index=True)
        rows = {row["id"]: row for row in pages}
        selected = st.selectbox("Снимок страницы", list(rows), format_func=lambda key: rows[key]["url"], key=f"page_{project_id}_{scan_id}")
        data = rows[selected]["data"]
        extracted = []
        for key, label in EXTRACTED.items():
            if key not in data:
                continue
            value = data[key]
            if isinstance(value, (dict, list)):
                value = "; ".join(map(str, value))
            extracted.append({"Поле": label, "Содержание": value})
        st.dataframe(extracted, hide_index=True)
    csv_button, json_button = st.columns(2)
    csv_button.download_button("Экспорт CSV", lambda: _csv(pages), file_name=f"crawl-{scan_id}.csv", mime="text/csv")
    json_button.download_button(
        "Экспорт JSON", lambda: json.dumps({"scan": scan, "pages": pages}, ensure_ascii=False, indent=2),
        file_name=f"crawl-{scan_id}.json", mime="application/json",
    )
    if was_active and scan["status"] not in ACTIVE:
        st.rerun(scope="app")


def _batch_results(path, project_id, bid):
    with open_database(path) as db:
        items = research.batch_items(db, project_id, bid)
    st.dataframe([{"Источник": row["original_url"], "Состояние": BATCH_STATUSES[row["state"]],
                   "Снимок №": row["scan_id"], "Причина": row["reason"]} for row in items], hide_index=True)
    if any(row["state"] in {"queued", "running"} for row in items):
        st.caption("Пакет выполняется: состояние обновляется автоматически.")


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
    with st.expander("Пакетное исследование источников Discovery"):
        sources = {row["id"]: row for row in list_sources(db, project_id)}
        selected_sources = st.multiselect("Источники", list(sources),
                                          format_func=lambda i: f"№{i} · {sources[i]['original_url']} ({sources[i]['source_type']})",
                                          key=f"batch_sources_{project_id}")
        st.caption("Сайты сканируются последовательно с проверкой robots.txt. Карты, соцсети, справочники и каталоги получают статус внешнего исследования.")
        if st.button("Начать пакетное исследование", disabled=busy or not selected_sources):
            batch_id = research.create_batch(db, project_id, selected_sources)
            research.launch_batch(path, project_id, batch_id, storage.ScanSettings(max_pages, max_depth, delay, timeout))
            st.session_state[f"batch_history_{project_id}"] = batch_id
            st.rerun()
        batches = research.list_batches(db, project_id)
        if batches:
            bid = st.selectbox("История пакетов", [b["id"] for b in batches],
                               format_func=lambda i: f"Пакет №{i}", key=f"batch_history_{project_id}")
            items = research.batch_items(db, project_id, bid)
            active = any(row["state"] in {"queued", "running"} for row in items)
            st.fragment(_batch_results, run_every=1 if active else None)(path, project_id, bid)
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
