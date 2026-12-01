"""Compact Streamlit workflow for local Watch observations."""

import json
from datetime import date, timedelta
from pathlib import Path

import streamlit as st

from coce_echo import research
from coce_echo.discovery import registry
from coce_echo.semantic import storage as semantic
from . import changes, exchange, report, storage, timeline

SECTIONS = ("Обзор", "Метрики", "Поисковая видимость", "Изменения конкурентов", "Хронология", "Мониторинг")
PLATFORM_LABELS = {"yandex_business": "Яндекс Бизнес", "yandex_webmaster": "Яндекс Вебмастер",
                   "2gis": "2ГИС", "gsc": "Google Search Console", "google_business": "Google Business Profile",
                   "website": "Собственный сайт", "other": "Другой источник"}
METRIC_LABELS = {"impressions": "Показы", "views": "Просмотры", "clicks": "Переходы",
                 "search_queries": "Поисковые запросы", "calls": "Звонки", "routes": "Маршруты",
                 "actions": "Целевые действия", "rating": "Рейтинг", "reviews": "Отзывы"}
EVENT_LABELS = {"campaign": "Рекламная кампания", "price_change": "Изменение цен",
                "publication": "Публикация", "listing_update": "Обновление карточки",
                "seasonal_offer": "Сезонная акция", "other": "Другое"}


def _value(value):
    if value is None:
        return "Нет данных"
    return json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)


def _filters(db, pid):
    observations = storage.metrics(db, pid)
    dates = [row["period_end"] for row in observations]
    dates += [row["observed_on"] for row in storage.positions(db, pid)]
    latest = date.fromisoformat(max(dates)) if dates else date.today()
    start = st.date_input("С", value=latest - timedelta(days=90), key=f"watch_start_{pid}")
    end = st.date_input("По", value=latest, key=f"watch_end_{pid}")
    if start > end:
        st.error("Начало периода позже окончания.")
        return None
    platforms = st.multiselect("Площадки", sorted(storage.PLATFORMS | storage.POSITION_PLATFORMS),
                               format_func=lambda key: PLATFORM_LABELS.get(key, key), key=f"watch_platforms_{pid}")
    orgs = {row["id"]: row["name"] for row in registry.list_organizations(db, pid)}
    oid = st.selectbox("Организация", [None, *orgs], format_func=lambda key: orgs.get(key, "Все организации"),
                       key=f"watch_org_{pid}")
    return start.isoformat(), end.isoformat(), set(platforms), oid


def _filtered_metrics(db, pid, filters):
    start, end, platforms, oid = filters
    return [row for row in storage.metrics(db, pid) if row["period_start"] >= start and row["period_end"] <= end
            and (not platforms or row["platform"] in platforms)
            and (oid is None or row["organization_id"] == oid)]


def _import_widget(db, pid, kind):
    upload = st.file_uploader("Импорт CSV, XLSX или JSON", type=["csv", "xlsx", "json"],
                              max_upload_size=5, key=f"watch_{kind}_upload_{pid}")
    pasted = st.text_area("Или вставьте JSON", key=f"watch_{kind}_text_{pid}")
    raw, filename = (upload.getvalue(), upload.name) if upload else (pasted, "")
    if not raw:
        return
    try:
        preview = exchange.preview(db, pid, raw, filename, kind)
    except ValueError as error:
        st.error(str(error))
        return
    st.subheader("Предварительный просмотр")
    st.dataframe([{"Строка": row["number"], "Действие": "Добавить" if row["action"] == "create" else "Пропустить",
                   "Причина": row["reason"], "Данные": json.dumps(row["data"], ensure_ascii=False)}
                  for row in preview["rows"]], hide_index=True)
    if st.button("Импортировать наблюдения", key=f"watch_{kind}_apply_{pid}"):
        result = exchange.apply(db, pid, raw, filename, kind)
        st.success(f"Добавлено: {result['created']}; пропущено как дубли: {result['skipped']}.")
        st.rerun()


def _overview(db, pid, filters):
    rows = _filtered_metrics(db, pid, filters)
    start, end, platforms, oid = filters
    pos = [row for row in storage.positions(db, pid) if start <= row["observed_on"] <= end
           and (not platforms or row["platform"] in platforms)
           and (oid is None or row["organization_id"] == oid)]
    detected = [row for row in changes.all_changes(db, pid, oid) if start <= row["observed_on"] <= end]
    a, b, c = st.columns(3)
    a.metric("Наблюдений метрик", len(rows))
    b.metric("Наблюдений позиций", len(pos))
    c.metric("Изменений источников", len(detected))
    if not rows and not pos:
        st.info("Истории пока нет. Добавьте наблюдения в разделах «Метрики» и «Поисковая видимость».")
        return
    series = {(row["platform"], row["metric"], row["unit"]) for row in rows if row["value"] is not None}
    if series:
        chosen = st.selectbox("Динамика показателя", sorted(series),
                              format_func=lambda key: f"{PLATFORM_LABELS.get(key[0], key[0])} · {METRIC_LABELS.get(key[1], key[1])} · {key[2]}")
        points = [{"Дата": row["period_end"], "Значение": row["value"]} for row in rows
                  if (row["platform"], row["metric"], row["unit"]) == chosen and row["value"] is not None]
        st.line_chart(sorted(points, key=lambda row: row["Дата"]), x="Дата", y="Значение")
        st.caption("График показывает только выбранную площадку, показатель и единицу измерения.")


def _metrics(db, pid, filters):
    with st.expander("Добавить показатель вручную"):
        with st.form(f"watch_metric_form_{pid}"):
            platform = st.selectbox("Площадка", sorted(storage.PLATFORMS), format_func=lambda key: PLATFORM_LABELS.get(key, key))
            metric = st.selectbox("Показатель", sorted(storage.METRICS), format_func=METRIC_LABELS.get)
            value = st.text_input("Значение (пусто, если неизвестно)")
            unit = st.text_input("Единица измерения", value="score" if metric == "rating" else "count")
            start = st.date_input("Начало периода", value=date.today() - timedelta(days=7))
            end = st.date_input("Конец периода", value=date.today())
            source = st.text_input("Источник сведений")
            organizations = {None: "Не указана", **{r["id"]: r["name"] for r in registry.list_organizations(db, pid)}}
            oid = st.selectbox("Организация наблюдения", list(organizations), format_func=organizations.get)
            if st.form_submit_button("Сохранить показатель"):
                storage.add_metric(db, pid, {"platform": platform, "metric": metric, "value": value, "unit": unit,
                    "period_start": start.isoformat(), "period_end": end.isoformat(), "source": source,
                    "organization_id": oid})
                st.success("Наблюдение сохранено.")
                st.rerun()
    with st.expander("Импорт показателей"):
        _import_widget(db, pid, "metrics")
    rows = _filtered_metrics(db, pid, filters)
    if not rows:
        st.info("За выбранный период показателей нет.")
        return
    st.dataframe([{"№": row["id"], "Площадка": PLATFORM_LABELS.get(row["platform"], row["platform"]),
                   "Показатель": METRIC_LABELS.get(row["metric"], row["metric"]),
                   "Значение": _value(row["value"]), "Единица": row["unit"],
                   "Период": f"{row['period_start']} — {row['period_end']}", "Источник": row["source"],
                   "Импортировано": row["imported_at"]} for row in rows], hide_index=True)
    if len(rows) >= 2:
        first = st.selectbox("Период до", [row["id"] for row in rows], key=f"watch_before_{pid}")
        second = st.selectbox("Период после", [row["id"] for row in rows], key=f"watch_after_{pid}")
        if st.button("Сравнить периоды"):
            left, right = (next(row for row in rows if row["id"] == ident) for ident in (first, second))
            if any(left[key] != right[key] for key in ("platform", "metric", "unit", "organization_id", "source_id", "source")):
                raise ValueError("Выберите один показатель, площадку, единицу, организацию и источник.")
            result = storage.compare_metrics(db, pid, left["platform"], left["metric"], left["unit"],
                left["period_start"], left["period_end"], right["period_start"], right["period_end"],
                left["organization_id"], left["source"], left["source_id"])
            st.info(f"До: {_value(result['before']['value'])}; после: {_value(result['after']['value'])}; "
                    f"разница: {_value(result['delta'])}. Сравнение не доказывает причину изменения.")


def _positions(db, pid, filters):
    keywords = {row["id"]: row["phrase"] for row in semantic.keywords(db, pid)}
    with st.expander("Добавить позицию вручную"):
        if not keywords:
            st.info("Сначала добавьте запрос в Semantic.")
        else:
            with st.form(f"watch_position_form_{pid}"):
                kid = st.selectbox("Запрос Semantic", list(keywords), format_func=keywords.get)
                platform = st.selectbox("Поисковая площадка", sorted(storage.POSITION_PLATFORMS))
                result_type = st.selectbox("Тип размещения", sorted(storage.RESULT_TYPES))
                region = st.text_input("Регион")
                device = st.selectbox("Устройство", sorted(storage.DEVICES))
                observed = st.date_input("Дата наблюдения")
                rank = st.text_input("Позиция (пусто, если неизвестна)")
                url = st.text_input("Найденный URL")
                organizations = {None: "Не указана", **{r["id"]: r["name"] for r in registry.list_organizations(db, pid)}}
                oid = st.selectbox("Организация результата", list(organizations), format_func=organizations.get)
                method = st.selectbox("Метод получения", sorted(storage.METHODS))
                source = st.text_input("Источник наблюдения")
                if st.form_submit_button("Сохранить позицию"):
                    storage.add_position(db, pid, {"keyword_id": kid, "platform": platform, "result_type": result_type,
                        "region": region, "device": device, "observed_on": observed.isoformat(), "position": rank,
                        "found_url": url, "organization_id": oid, "method": method, "source": source})
                    st.success("Позиция сохранена.")
                    st.rerun()
    with st.expander("Импорт поисковых позиций"):
        st.caption("Обычный веб-поиск ChatGPT не подтверждает точную позицию в Яндексе или Google.")
        _import_widget(db, pid, "positions")
    start, end, platforms, oid = filters
    rows = [row for row in storage.positions(db, pid) if start <= row["observed_on"] <= end
            and (not platforms or row["platform"] in platforms)
            and (oid is None or row["organization_id"] == oid)]
    if not rows:
        st.info("За выбранный период наблюдений позиций нет.")
        return
    st.dataframe([{"Запрос": keywords.get(row["keyword_id"], row["keyword_id"]), "Площадка": row["platform"],
                   "Тип": row["result_type"], "Регион": row["region"], "Устройство": row["device"],
                   "Дата": row["observed_on"], "Позиция": _value(row["position"]),
                   "URL": row["found_url"], "Метод": row["method"], "Источник": row["source"]}
                  for row in rows], hide_index=True)
    groups = sorted({(row["keyword_id"], row["platform"], row["result_type"]) for row in rows if row["position"] is not None})
    if groups:
        chosen = st.selectbox("Динамика позиции", groups,
                              format_func=lambda key: f"{keywords.get(key[0], key[0])} · {key[1]} · {key[2]}")
        st.line_chart(sorted([{"Дата": row["observed_on"], "Позиция": row["position"]} for row in rows
                              if (row["keyword_id"], row["platform"], row["result_type"]) == chosen
                              and row["position"] is not None], key=lambda row: row["Дата"]), x="Дата", y="Позиция")
        st.caption("Меньшее число означает более высокую позицию. Органическая выдача, карты и реклама разделены.")


def _changes(db, pid, filters):
    start, end, _, oid = filters
    rows = [row for row in changes.all_changes(db, pid, oid) if start <= row["observed_on"] <= end]
    if not rows:
        st.info("Изменения за выбранный период не обнаружены. Для сравнения нужны повторные наблюдения.")
        return
    field = st.multiselect("Поля", sorted({row["field"] for row in rows}))
    st.dataframe([{"Дата": row["observed_on"], "Поле": row["field"],
                   "Было": _value(row["before"]), "Стало": _value(row["after"]),
                   "URL": row["source_url"], "Доказательство": row["evidence"]}
                  for row in rows if not field or row["field"] in field], hide_index=True)
    st.caption("Отсутствующее поле в новом наблюдении не считается удалением старого значения.")


def _timeline(db, pid, filters):
    with st.expander("Добавить отметку события"):
        with st.form(f"watch_event_form_{pid}"):
            kind = st.selectbox("Событие", list(EVENT_LABELS), format_func=EVENT_LABELS.get)
            occurred = st.date_input("Дата события")
            title = st.text_input("Название")
            details = st.text_area("Подробности")
            if st.form_submit_button("Добавить отметку"):
                storage.add_event(db, pid, {"kind": kind, "occurred_on": occurred.isoformat(),
                                            "title": title, "details": details})
                st.rerun()
    start, end, _, _ = filters
    rows = timeline.events(db, pid, start, end)
    if rows:
        st.dataframe([{"Дата": row["date"], "Событие": row["title"], "Тип": row["kind"],
                       "Источник": row["source"], "Доказательство": row["evidence"],
                       "Подробности": row["details"]} for row in rows], hide_index=True)
    else:
        st.info("За выбранный период событий нет.")
    implementations = [row for row in rows if row["kind"] == "implemented"]
    series = sorted({(row["platform"], row["metric"], row["unit"], row["organization_id"])
                     for row in storage.metrics(db, pid)})
    if implementations and series:
        with st.expander("До и после внедрения"):
            event = st.selectbox("Отметка внедрения", implementations,
                                 format_func=lambda row: f"{row['date']} · {row['evidence']}")
            chosen = st.selectbox("Показатель", series,
                                  format_func=lambda row: f"{row[0]} · {row[1]} · {row[2]} · организация {row[3] or 'не указана'}")
            if st.button("Сравнить до и после"):
                result = timeline.before_after_implementation(db, pid, event["date"], *chosen)
                st.info(f"До: {_value(result['before']['value'])}; после: {_value(result['after']['value'])}; "
                        f"разница: {_value(result['delta'])}. Это временное сопоставление, а не доказательство эффекта.")


def _monitoring(db, pid):
    sources = {row["id"]: row for row in registry.list_sources(db, pid)}
    if not sources:
        st.info("Сначала добавьте источники в Discovery.")
        return
    with st.form(f"watch_monitor_form_{pid}"):
        sid = st.selectbox("Источник", list(sources), format_func=lambda i: sources[i]["original_url"])
        kinds = ["crawl", "research"] if sources[sid]["source_type"] == "website" else ["research"]
        kind = st.selectbox("Проверка", kinds,
                            format_func=lambda key: "HTTP Crawler" if key == "crawl" else "Внешнее исследование ChatGPT")
        days = st.number_input("Периодичность, дней", min_value=1, max_value=365, value=30)
        if st.form_submit_button("Добавить в очередь"):
            storage.add_monitor(db, pid, sid, kind, int(days))
            st.rerun()
    monitors = storage.monitors(db, pid)
    if not monitors:
        st.info("Очередь повторных проверок пуста.")
        return
    statuses = [storage.monitor_status(db, pid, row["id"]) for row in monitors]
    st.dataframe([{"№": row["id"], "Источник": row["original_url"], "Проверка": row["kind"],
                   "Последнее наблюдение": row["last_observed"] or "Нет данных",
                   "Следующая проверка": row["next_check"], "Просрочено": row["overdue"],
                   "Изменений": row["changes"], "Ошибка или ограничение": row["last_error"]} for row in statuses], hide_index=True)
    selected = st.selectbox("Ручной запуск проверки", [row["id"] for row in monitors],
                            format_func=lambda i: f"№{i} · {next(row for row in monitors if row['id']==i)['original_url']}")
    if st.button("Запустить выбранную проверку"):
        action = storage.trigger_monitor(db, pid, selected)
        if "batch_id" in action:
            path = Path(db.execute("PRAGMA database_list").fetchone()["file"])
            research.launch_batch(path, pid, action["batch_id"])
            st.success(f"Пакет №{action['batch_id']} запущен. Состояние доступно в Crawler.")
        else:
            st.success(f"Задание №{action['job']['id']} создано. Скопируйте его ниже.")
            st.code(action["job"]["prompt"], language=None)
            st.download_button("Скачать задание", action["job"]["prompt"], file_name="watch-research.txt")
    st.caption("Проверки выполняются только после ручного запуска. При выключенном приложении мониторинг не работает.")


def render_watch(db, pid):
    st.title("Watch")
    section = st.radio("Раздел Watch", SECTIONS, horizontal=True, label_visibility="collapsed",
                       key=f"watch_section_{pid}")
    try:
        if section == "Мониторинг":
            _monitoring(db, pid)
            return
        filters = _filters(db, pid)
        if filters is None:
            return
        pages = {"Обзор": _overview, "Метрики": _metrics, "Поисковая видимость": _positions,
                 "Изменения конкурентов": _changes, "Хронология": _timeline}
        pages[section](db, pid, filters)
        with st.expander("Отчёт и контекст для ChatGPT"):
            data = report.build(db, pid, filters[0], filters[1], filters[2], filters[3])
            st.caption("Сравнение относится к двум соседним интервалам одинаковой длины; разные площадки не суммируются.")
            st.download_button("Скачать CSV", report.csv_bytes(data), file_name="watch-report.csv", mime="text/csv")
            st.download_button("Скачать JSON", report.json_text(data), file_name="watch-report.json", mime="application/json")
            st.download_button("Скачать Markdown", report.markdown(data), file_name="watch-report.md", mime="text/markdown")
            context = report.chatgpt_context(data)
            st.code(context, language=None)
            st.download_button("Скачать контекст ChatGPT", context, file_name="watch-context.txt", mime="text/plain")
    except ValueError as error:
        st.error(str(error))
