import json

import streamlit as st

from coce_echo.ui_details import show as show_details
from coce_echo.crawler.storage import list_scans
from coce_echo.discovery.profiles import get_profile
from . import engine, exchange, store


def _proof(refs, index, widget):
    if refs:
        ref = st.selectbox("Доказательство", list(dict.fromkeys(refs)), key=widget)
        show_details(index[ref])


def _compare(report, index, widget):
    orgs = {o["id"]: o["name"] for o in report["inputs"]["organizations"]}
    rows = []
    for site in report["comparison"]:
        pages = site["pages"]

        def presence(field):
            known = [page[field] for page in pages if page[field] is not None]
            if field == "structured_data":
                known = [v for v in known if isinstance(v, dict) and v]
                present = sum(any(v.values()) for v in known)
            else:
                present = sum(bool(v) for v in known)
            return f"{present} / {len(known)}" if known else "Нет данных"

        rows.append({"Снимок": site["scan_id"], "Сайт": site["site_url"],
                     "Роль": "Собственный" if site["role"] == "own" else "Конкурент",
                     "Организация Discovery": ", ".join(orgs[o] for o in site["organization_ids"]),
                     "HTML-страниц": site["html_pages"], "Ключей найдено": site["keywords_covered"],
                     "Title": presence("title"), "Description": presence("description"), "H1": presence("h1"),
                     "Разметка": presence("structured_data"),
                     "Услуг найдено": sum(bool(s["hits"]) for s in site["services"]) if pages else None})
    st.dataframe(rows, hide_index=True)
    st.caption("Доли показывают число страниц с признаком среди страниц с сохранённым полем.")
    sites = {s["scan_id"]: s for s in report["comparison"]}
    sid = st.selectbox("Подробности по снимку", list(sites), format_func=lambda i: f'№{i} · {sites[i]["site_url"]}')
    selected = sites[sid]
    st.subheader("Структура и метаданные")
    if selected["pages"]:
        st.dataframe([{"Путь": p["path"], "Глубина": p["depth"], "Title": p["title"], "Description": p["description"],
                       "H1": p["h1"], "Доказательство": p["evidence"]} for p in selected["pages"]], hide_index=True)
    st.subheader("Услуги и запросы")
    phrases = {str(k["id"]): k["phrase"] for k in report["inputs"]["keywords"]}
    phrases.update({str(-i): s["name"] for i, s in enumerate(selected["services"], 1)})
    st.dataframe([{"Фраза": phrases[k], "Источник": "Профиль услуг" if k.startswith("-") else "Semantic",
                   "Совпадения": [hit["url"] + " · " + ", ".join(hit["fields"]) for hit in hits],
                   "Доказательства": [hit["evidence"] for hit in hits]} for k, hits in selected["matches"].items()],
                 hide_index=True)
    own = report["comparison"][0]
    if own["search_fields_complete"] and len(report["comparison"]) > 1:
        gaps = []
        for rival in report["comparison"][1:]:
            for key, hits in rival["matches"].items():
                if not hits or own["matches"][key]:
                    continue
                gaps.append({"Тема": phrases[key], "Собственный снимок": own["scan_id"],
                             "Снимок конкурента": rival["scan_id"],
                             "Страницы конкурента": [hit["url"] for hit in hits],
                             "Доказательства": [hit["evidence"] for hit in hits]})
        if gaps:
            st.subheader("Темы, найденные только у конкурентов в выбранных снимках")
            st.dataframe(gaps, hide_index=True)
    _proof([f"scan:{sid}", *(p["evidence"] for p in selected["pages"])], index, widget)


def _topics(report, index, widget):
    table, refs = [], []
    for site in report["comparison"]:
        scope = f'scan:{site["scan_id"]}'
        for topic in site["clusters"]:
            hits = [hit for key in topic["keys"] for hit in site["matches"][str(key)]]
            evidence = list(dict.fromkeys([scope, f'cluster:{topic["cluster_id"]}',
                                           *(f"key:{k}" for k in topic["keys"]), *(hit["evidence"] for hit in hits)]))
            refs.extend(evidence)
            table.append({"Снимок": scope, "Сайт": site["site_url"], "Кластер": topic["name"],
                          "Найдено ключей": topic["covered"], "Ключей в ядре": topic["total"],
                          "Поля полны": site["search_fields_complete"], "Доказательства": evidence})
    if table:
        st.dataframe(table, hide_index=True)
        _proof(refs, index, widget)
    else:
        st.info("В аудите нет кластеров с включёнными ключами.")


def _audit(report, index, widget):
    levels = st.multiselect("Уровень", list(engine.SEVERITY), format_func=engine.SEVERITY.get)
    rows = [f for f in report["findings"] if not levels or f["severity"] in levels]
    if not rows:
        st.info("Для выбранных условий находок нет.")
        return
    st.dataframe([{"Снимок": f["scan_id"], "Уровень": engine.SEVERITY[f["severity"]],
                   "Проверка": f["description"], "URL": f["target_url"]} for f in rows], hide_index=True)
    i = st.selectbox("Наблюдение", range(len(rows)), format_func=lambda n: f'{rows[n]["description"]} · {rows[n]["target_url"]}')
    st.write("Исходное наблюдение")
    show_details(rows[i]["observed"])
    _proof(rows[i]["evidence"], index, widget)


def _opportunities(db, pid, report, index, widget):
    category = st.multiselect("Категория", list(engine.CATEGORIES), format_func=engine.CATEGORIES.get)
    priority = st.multiselect("Приоритет", list(engine.PRIORITY), format_func=engine.PRIORITY.get)
    status = st.multiselect("Статус", list(engine.STATUS), format_func=engine.STATUS.get)
    rows = {o["id"]: o for o in report["opportunities"] if (not category or o["category"] in category)
            and (not priority or o["priority"] in priority) and (not status or o["status"] in status)}
    if not rows:
        st.info("По этим фильтрам возможностей нет.")
        return
    st.dataframe([{"Возможность": o["description"], "Приоритет": engine.PRIORITY[o["priority"]],
                   "Сложность": engine.COMPLEXITY[o["complexity"]], "Статус": engine.STATUS[o["status"]],
                   "Целевая страница": o["target_url"], "Источник": "Локальное правило" if o["origin"] == "local" else "Внешний анализ"}
                  for o in rows.values()], hide_index=True)
    item_id = st.selectbox("Карточка возможности", list(rows), format_func=lambda i: f'№{i} · {rows[i]["description"]}')
    item = rows[item_id]
    if item.get("observation"):
        show_details(item["observation"])
    _proof(item["evidence"], index, widget)
    st.button("Подготовить изменение в Optimizer", key=f"int_to_optimizer_{pid}_{report['audit_id']}_{item_id}",
              on_click=_prepare_optimizer, args=(pid, report["audit_id"], item_id))
    options = list(engine.STATUS)
    new = st.selectbox("Изменить статус", options, index=options.index(item["status"]), format_func=engine.STATUS.get,
                       key=f"int_status_{item_id}")
    if st.button("Сохранить статус"):
        store.set_status(db, pid, report["audit_id"], item_id, new)
        st.rerun()


def _prepare_optimizer(pid, audit_id, opportunity_id):
    from coce_echo.ui import navigate_to

    st.session_state[f"optimizer_seed_{pid}"] = {"audit_id": audit_id, "opportunity_id": opportunity_id}
    st.session_state[f"optimizer_new_audit_{pid}"] = audit_id
    st.session_state[f"optimizer_opportunity_{audit_id}"] = opportunity_id
    navigate_to("Optimizer", pid, "Пакеты")


def _exchange(db, pid, report, widget):
    st.download_button("Скачать контекст JSON", lambda: json.dumps(exchange.context(report), ensure_ascii=False),
                       file_name="intelligence-context.json", mime="application/json")
    st.download_button("Скачать задание для ChatGPT", exchange.prompt(report), file_name="intelligence-prompt.txt")
    upload = st.file_uploader("JSON рекомендаций", type=["json"], key=widget+"_file", max_upload_size=2)
    pasted = st.text_area("Или вставьте JSON", key=widget+"_text")
    raw = upload.getvalue().decode("utf-8-sig") if upload else pasted
    if raw:
        items = exchange.preview(report, raw)
        st.subheader("Предварительный просмотр")
        st.dataframe([{"Рекомендация": item.get("description", ""),
                       "Категория": engine.CATEGORIES.get(item.get("category"), "Другая"),
                       "Приоритет": engine.PRIORITY.get(item.get("priority"), "Не указан"),
                       "Целевая страница": item.get("target_url", "")}
                      for item in items], hide_index=True)
        if st.button("Импортировать рекомендации", disabled=not items):
            count = exchange.apply(db, pid, report["audit_id"], raw)
            st.success(f"Добавлено рекомендаций: {count}.")


def render_intelligence(db, pid):
    st.title("Intelligence")
    from coce_echo import research
    from coce_echo.discovery.registry import list_organizations
    organizations = {row["id"]: row["name"] for row in list_organizations(db, pid)}
    with st.expander("Сравнение цифрового присутствия организаций", expanded=not bool(organizations)):
        chosen = st.multiselect("Организации", list(organizations), format_func=organizations.get,
                                key=f"int_profiles_{pid}")
        if chosen:
            comparison = research.compare_profiles(db, pid, chosen)
            st.dataframe([{"Организация": row["name"], "Заполненных групп сведений": row["presence"],
                           "Услуги": ", ".join(row["services"]) or "Нет данных",
                           "Категории": ", ".join(row["categories"]) or "Нет данных",
                           "Описания": "; ".join(row["descriptions"]) or "Нет данных",
                           "Площадки": ", ".join(row["platforms"]) or "Нет данных"} for row in comparison], hide_index=True)
            st.caption("Пустые поля означают, что сведения не найдены в сохранённых источниках. Они не доказывают отсутствие услуги.")
    scans = {s["id"]: s for s in list_scans(db, pid) if s["status"] in {"completed", "partial", "failed", "cancelled"}
             and not s["excluded_from_analysis"]}
    profile = get_profile(db, pid)
    if scans:
        def label(i):
            s = scans[i]
            return f'№{i} · {s["site_url"]} · {s["created_at"]}'

        default = next((i for i in scans if engine.host(scans[i]["site_url"]) == engine.host(profile["website"])), None)
        own = st.selectbox("Снимок собственного сайта", list(scans), index=list(scans).index(default) if default else None,
                           format_func=label, key=f"int_own_{pid}", placeholder="Выберите снимок")
        rivals = st.multiselect("Снимки сайтов конкурентов", [i for i in scans if i != own], format_func=label,
                                key=f"int_rivals_{pid}_{own}")
        if st.button("Создать аудит", disabled=own is None):
            audit = store.create(db, pid, own, rivals)
            st.session_state[f"int_history_{pid}"] = audit
            st.rerun()
    else:
        st.info("Для нового аудита нужен сохранённый снимок Crawler.")
    history = {a["id"]: a for a in store.history(db, pid)}
    if not history:
        return
    selected = st.selectbox("История аудитов", list(history), key=f"int_history_{pid}",
                            format_func=lambda i: f'№{i} · {history[i]["site_url"]} · {history[i]["created_at"]} UTC')
    report = store.load(db, pid, selected)
    sections = ["Обзор", "Сравнение сайтов", "Цифровое присутствие", "Покрытие кластеров", "Технический аудит", "Возможности", "Обмен с ChatGPT"]
    section = st.radio("Раздел аудита", sections, horizontal=True, label_visibility="collapsed",
                       key=f"int_section_{pid}")
    index = engine.evidence_index(report["inputs"])
    widget = f"int_{pid}_{selected}_{section}"
    try:
        if section == "Обзор":
            inputs = report["inputs"]
            st.subheader(inputs["profile"]["organization_name"])
            st.caption("Выводы относятся к сохранённым страницам выбранных снимков. Неполные поля ограничивают оценку покрытия.")
            st.write(f'Организаций в реестре: {len(inputs["organizations"])} · ключей в ядре: {len(inputs["keywords"])} '
                     f'· снимков: {len(inputs["sites"])} · возможностей: {len(report["opportunities"])}')
            st.dataframe([{"Уровень": label, "Находок": sum(f["severity"] == level for f in report["findings"])}
                          for level, label in engine.SEVERITY.items()], hide_index=True)
        elif section == "Сравнение сайтов":
            _compare(report, index, widget)
        elif section == "Цифровое присутствие":
            rows = report.get("digital_profiles", [])
            if rows:
                st.dataframe([{"Организация": row["name"], "Групп сведений": row["presence"],
                               "Услуги": ", ".join(row["services"]) or "Нет данных",
                               "Категории": ", ".join(row["categories"]) or "Нет данных",
                               "Описания": "; ".join(row["descriptions"]) or "Нет данных",
                               "Площадки": ", ".join(row["platforms"]) or "Нет данных"} for row in rows], hide_index=True)
                st.caption("Это состояние цифровых профилей на момент создания аудита. Нет данных не означает отсутствие услуги.")
            else:
                st.info("В аудите нет цифровых профилей организаций.")
        elif section == "Покрытие кластеров":
            _topics(report, index, widget)
        elif section == "Технический аудит":
            _audit(report, index, widget)
        elif section == "Возможности":
            _opportunities(db, pid, report, index, widget)
        else:
            _exchange(db, pid, report, widget)
    except ValueError as error:
        st.error(str(error))
