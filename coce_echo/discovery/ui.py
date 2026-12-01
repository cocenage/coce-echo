"""Project-scoped Discovery screens."""
import streamlit as st
from coce_echo import research

from . import profiles, queries, registry

ORG_TYPES = {"direct": "Прямой конкурент", "indirect": "Косвенный конкурент", "reference": "Референс", "own": "Собственная организация"}
SOURCE_TYPES = {"website": "Сайт организации", "maps": "Карточка на картах", "directory": "Городской справочник", "social": "Социальная сеть", "catalog": "Каталог", "mention": "Публичное упоминание"}
VERIFICATION = {"unverified": "Не проверено", "verified": "Проверено", "rejected": "Отклонено"}
AVAILABILITY = {"unchecked": "Не проверена", "available": "Доступен", "unavailable": "Недоступен"}


def _lines(value):
    return [line.strip() for line in value.splitlines() if line.strip()]


def _saved():
    st.success("Сохранено.")


def profile_page(db, pid):
    profile = profiles.get_profile(db, pid)
    with st.form(f"profile_{pid}"):
        values = {}
        for field, label in [
            ("organization_name", "Название организации"), ("city", "Город"),
            ("region", "Регион"), ("geography", "Географическая область исследования"),
            ("website", "Собственный сайт"), ("yandex_maps", "Яндекс Карты"), ("doublegis", "2ГИС"),
        ]:
            values[field] = st.text_input(label, value=profile.get(field, ""), key=f"profile_{pid}_{field}")
        for field, label in [("aliases", "Написания бренда"), ("categories", "Категории бизнеса"), ("services", "Услуги")]:
            values[field] = _lines(st.text_area(label, value="\n".join(profile.get(field, [])), help="Каждое значение с новой строки.", key=f"profile_{pid}_{field}"))
        if st.form_submit_button("Сохранить профиль"):
            profiles.save_profile(db, pid, values)
            registry.log_event(db, pid, "profile_saved", "Профиль исследования обновлён")
            _saved()


def queries_page(db, pid):
    from .providers import search_links

    if st.button("Сгенерировать запросы", key=f"generate_{pid}"):
        queries.save_queries(db, pid, queries.generate_queries(profiles.get_profile(db, pid)))
        registry.log_event(db, pid, "queries_generated", "Запросы добавлены по профилю")
        _saved()
    rows = queries.list_queries(db, pid)
    if rows:
        edited = st.data_editor(
            [{k: row[k] for k in ("id", "text", "category", "enabled")} for row in rows],
            disabled=["id"], hide_index=True, key=f"queries_{pid}",
            column_config={"category": st.column_config.SelectboxColumn("Категория", options=list(queries.QUERY_CATEGORIES)),
                           "text": "Запрос", "enabled": "Включён"},
        )
        if st.button("Сохранить запросы", key=f"save_queries_{pid}"):
            queries.save_queries(db, pid, edited)
            registry.log_event(db, pid, "queries_saved", "Запросы изменены")
            _saved()
    with st.form(f"new_query_{pid}"):
        text = st.text_input("Новый запрос")
        category = st.selectbox("Категория запроса", list(queries.QUERY_CATEGORIES))
        if st.form_submit_button("Добавить запрос"):
            queries.save_query(db, pid, {"text": text, "category": category, "enabled": True})
            registry.log_event(db, pid, "query_added", text)
            st.rerun()
    st.caption("Поисковые ссылки открываются в браузере. Результаты поиска добавляются вручную или импортируются.")
    for row in queries.list_queries(db, pid):
        if row["enabled"]:
            st.write(row["text"])
            for engine, url in search_links(row["text"]).items():
                st.link_button(engine, url)


def organizations_page(db, pid):
    rows = registry.list_organizations(db, pid)
    if rows:
        st.dataframe(rows, hide_index=True)
    options = {0: "Новая организация", **{r["id"]: f'{r["name"]} · {r["city"]} · №{r["id"]}' for r in rows}}
    chosen = st.selectbox("Организация", list(options), format_func=options.get, key=f"org_choice_{pid}")
    row = next((r for r in rows if r["id"] == chosen), {})
    with st.form(f"org_{pid}_{chosen}"):
        values = {}
        for field, label in [("name", "Название"), ("city", "Город"), ("address", "Адрес"), ("category", "Категория"),
                             ("website", "Сайт"), ("yandex_maps", "Яндекс Карты"), ("doublegis", "2ГИС"),
                             ("discovery_source", "Источник обнаружения"), ("discovered_at", "Дата обнаружения (ISO 8601)")]:
            values[field] = st.text_input(label, value=row.get(field, ""))
        values["social_links"] = _lines(st.text_area("Социальные сети", value="\n".join(row.get("social_links", [])), help="Одна ссылка в строке"))
        values["organization_type"] = st.selectbox("Тип организации", list(ORG_TYPES), index=list(ORG_TYPES).index(row.get("organization_type", "direct")), format_func=ORG_TYPES.get)
        values["verification_status"] = st.selectbox("Статус проверки", list(VERIFICATION), index=list(VERIFICATION).index(row.get("verification_status", "unverified")), format_func=VERIFICATION.get)
        values["comment"] = st.text_area("Комментарий", value=row.get("comment", ""))
        if st.form_submit_button("Сохранить организацию"):
            matches = [r for r in registry.find_duplicates(db, pid, values) if r["id"] != chosen]
            registry.save_organization(db, pid, values, chosen or None)
            if matches:
                st.warning("Найдены возможные дубли. Проверьте их перед объединением.")
                st.dataframe(matches)
            _saved()
    if row:
        linked_sources = [source for source in registry.list_sources(db, pid)
                          if source["organization_id"] == row["id"]]
        st.subheader("Связанные разделы")
        st.caption("Источники, исследования, снимки, семантика и аудиты организации.")
        columns = st.columns(5)
        source_id = linked_sources[0]["id"] if linked_sources else None
        columns[0].button("Источники", key=f"org_sources_{pid}_{row['id']}", on_click=_open_org_sources,
                          args=(pid, source_id))
        columns[1].button("Исследования", key=f"org_research_{pid}_{row['id']}", on_click=_open_org_research,
                          args=(pid, source_id))
        from coce_echo.ui import navigate_to
        columns[2].button("Снимки", key=f"org_scans_{pid}_{row['id']}", on_click=navigate_to,
                          args=("Crawler", pid))
        columns[3].button("Семантика", key=f"org_semantic_{pid}_{row['id']}", on_click=navigate_to,
                          args=("Semantic", pid))
        columns[4].button("Аудиты", key=f"org_audits_{pid}_{row['id']}", on_click=navigate_to,
                          args=("Intelligence", pid))
    if len(rows) > 1:
        with st.expander("Объединение дублей"):
            ids = [r["id"] for r in rows]
            target = st.selectbox("Сохранить карточку", ids, format_func=options.get, key=f"merge_target_{pid}")
            source = st.selectbox("Объединить с карточкой", [i for i in ids if i != target], format_func=options.get, key=f"merge_source_{pid}")
            st.caption("Связанные источники будут перенесены. Различающиеся сведения сохранятся в комментарии.")
            confirmed = st.checkbox("Подтверждаю, что это одна организация", key=f"merge_confirm_{pid}_{target}_{source}")
            if st.button("Объединить", disabled=not confirmed):
                registry.merge_organizations(db, pid, target, source)
                st.rerun()


def sources_page(db, pid):
    rows = registry.list_sources(db, pid)
    if rows:
        st.dataframe(rows, hide_index=True)
    choices = {0: "Новый источник", **{r["id"]: r["original_url"] for r in rows}}
    chosen = st.selectbox("Источник", list(choices), format_func=choices.get, key=f"source_choice_{pid}")
    row = next((r for r in rows if r["id"] == chosen), {})
    organizations = {0: "Без организации", **{r["id"]: r["name"] for r in registry.list_organizations(db, pid)}}
    with st.form(f"source_{pid}_{chosen}"):
        url = st.text_input("URL", value=row.get("original_url", ""))
        kind = st.selectbox("Тип источника", list(SOURCE_TYPES), index=list(SOURCE_TYPES).index(row.get("source_type", "website")), format_func=SOURCE_TYPES.get)
        owner = st.selectbox("Принадлежность", list(organizations), index=list(organizations).index(row.get("organization_id") or 0), format_func=organizations.get)
        added_at = st.text_input("Дата добавления (ISO 8601)", value=row.get("added_at", ""))
        status = st.selectbox("Доступность", list(AVAILABILITY), index=list(AVAILABILITY).index(row.get("availability_status", "unchecked")), format_func=AVAILABILITY.get)
        st.caption("Доступность указывается вручную.")
        if st.form_submit_button("Сохранить источник"):
            registry.save_source(db, pid, {"original_url": url, "source_type": kind, "organization_id": owner or None, "availability_status": status, "added_at": added_at}, chosen or None)
            _saved()


def _open_org_sources(pid, source_id):
    from coce_echo.ui import navigate_to

    navigate_to("Discovery", pid, "Интернет-источники")
    if source_id is not None:
        st.session_state[f"source_choice_{pid}"] = source_id


def _open_org_research(pid, source_id):
    from coce_echo.ui import navigate_to

    navigate_to("Discovery", pid, "Исследования источников")
    if source_id is not None:
        st.session_state[f"research_source_{pid}"] = source_id


def render_discovery(db, pid):
    st.title("Discovery")
    section = st.radio("Исследование", ["Профиль исследования", "Поисковые запросы", "Конкуренты", "Интернет-источники", "Цифровые профили", "Исследования источников", "Импорт и экспорт", "Журнал исследований"],
                       horizontal=True, label_visibility="collapsed", key=f"discovery_section_{pid}")
    try:
        if section == "Профиль исследования":
            profile_page(db, pid)
        elif section == "Поисковые запросы":
            queries_page(db, pid)
        elif section == "Конкуренты":
            organizations_page(db, pid)
        elif section == "Интернет-источники":
            sources_page(db, pid)
        elif section == "Цифровые профили":
            profiles_page(db, pid)
        elif section == "Исследования источников":
            research_page(db, pid)
        elif section == "Импорт и экспорт":
            exchange_page(db, pid)
        else:
            events = registry.list_events(db, pid)
            if events:
                st.dataframe(events, hide_index=True)
            else:
                st.info("Исследовательских операций пока нет.")
    except ValueError as error:
        st.error(str(error))


def exchange_page(db, pid):
    from .exchange import export_data, import_data, preview_import, research_prompt

    prompt = research_prompt(db, pid)
    with st.expander("Задание Discovery для ChatGPT"):
        st.caption("Значок копирования в блоке ниже копирует всё задание одним нажатием.")
        st.code(prompt, language=None)
        st.download_button("Скачать задание для ChatGPT", prompt, file_name=f"research-{pid}.txt", mime="text/plain")
    st.download_button("Экспорт реестров JSON", export_data(db, pid), file_name=f"discovery-{pid}.json", mime="application/json")
    st.caption("Импортируйте CSV с организациями или JSON формата Coce Echo 0.2. Задание содержит структуру ответа и профиль проекта.")
    upload = st.file_uploader("Файл CSV или JSON", type=["csv", "json"], max_upload_size=2, key=f"upload_{pid}")
    pasted = st.text_area("Или вставьте JSON исследования", key=f"import_text_{pid}")
    raw = upload.getvalue() if upload else pasted
    if not raw:
        return
    format_name = "csv" if upload and upload.name.lower().endswith(".csv") else "json"
    preview = preview_import(db, pid, raw, format_name)
    st.subheader("Предварительный просмотр")
    st.dataframe([{"Организация": item["data"]["name"], "Действие": "Добавить" if item["action"] == "create" else "Пропустить",
                   "Причина": "; ".join(d["reason"] for d in item["duplicates"])} for item in preview["organizations"]], hide_index=True)
    st.dataframe([{"Источник": item["data"]["original_url"], "Действие": "Добавить" if item["action"] == "create" else "Пропустить",
                   "Причина": "; ".join(d["reason"] for d in item["duplicates"])} for item in preview["sources"]], hide_index=True)
    st.caption("Совпадения будут пропущены. Объединение карточек доступно после проверки в реестре конкурентов.")
    if st.button("Импортировать проверенные данные", key=f"import_apply_{pid}"):
        result = import_data(db, pid, raw, format_name)
        st.success(f"Импорт завершён: добавлено организаций — {result['created']}, источников — {result['sources_created']}; "
                   f"пропущено организаций — {result['skipped']}, источников — {result['sources_skipped']}.")
        for reason in result.get("reasons", []):
            st.write(f"Пропуск: {reason}")


def research_page(db, pid):
    sources = {row["id"]: row for row in registry.list_sources(db, pid)}
    if not sources:
        st.info("Сначала добавьте интернет-источник в Discovery.")
        return
    sid = st.selectbox("Источник для исследования", list(sources),
                       format_func=lambda i: f"№{i} · {sources[i]['original_url']}", key=f"research_source_{pid}")
    with st.expander("Добавить факт вручную"):
        with st.form(f"manual_fact_{pid}_{sid}"):
            fields = sorted(research.FIELDS - {"rating"})
            field = st.selectbox("Поле", fields)
            value = st.text_input("Подтверждённое значение")
            observed = st.date_input("Дата наблюдения")
            information_source = st.text_input("Источник сведений", value="Ручная проверка")
            limitations = st.text_input("Ограничения")
            if st.form_submit_button("Сохранить ручной факт"):
                rid = research.save_manual_fact(db, pid, sid, field, value, observed.isoformat(),
                                                information_source, limitations)
                st.success(f"Ручной факт сохранён: №{rid}.")
    if st.button("Сформировать задание", key=f"research_new_{pid}"):
        research.create_job(db, pid, sid)
        st.rerun()
    jobs = research.list_jobs(db, pid)
    if jobs:
        jid = st.selectbox("История заданий", [job["id"] for job in jobs],
                           format_func=lambda i: f"№{i} · {next(j for j in jobs if j['id']==i)['original_url']} · "
                                                 f"{next(j for j in jobs if j['id']==i)['created_at']}", key=f"research_job_{pid}")
        job = next(j for j in jobs if j["id"] == jid)
        st.caption("Значок копирования в блоке ниже копирует задание одним нажатием.")
        st.code(job["prompt"], language=None)
        st.download_button("Скачать задание", job["prompt"], file_name=f"research-source-{jid}.txt", mime="text/plain")
        if job["result_id"]:
            st.info(f"Связанный результат исследования: №{job['result_id']}.")
    upload = st.file_uploader("JSON результата", type=["json"], max_upload_size=2, key=f"research_upload_{pid}")
    pasted = st.text_area("Или вставьте JSON", key=f"research_text_{pid}")
    raw = upload.getvalue() if upload else pasted
    if raw:
        try:
            preview = research.preview_result(db, pid, raw)
        except ValueError as error:
            st.error(str(error))
            return
        st.subheader("Предварительный просмотр")
        fact_rows = []
        for field, value in preview["facts"].items():
            if isinstance(value, dict):
                value = ", ".join(f"{key}: {item}" for key, item in value.items())
            elif isinstance(value, list):
                value = "; ".join(map(str, value))
            fact_rows.append({"Поле": field, "Сведения": value})
        st.dataframe(fact_rows or [{"Поле": "Сведения", "Сведения": "В ответе нет извлечённых данных"}],
                     hide_index=True)
        matching = [job for job in jobs if job["source_id"] == preview["source_id"] and not job["result_id"]]
        linked = st.selectbox("Связать с заданием", [None, *(job["id"] for job in matching)],
                              format_func=lambda i: "Без задания" if i is None else f"Задание №{i}")
        if st.button("Импортировать результат", key=f"research_import_{pid}"):
            result = research.import_result(db, pid, raw, linked)
            st.success(f"Исследование источника №{result['source_id']} сохранено как результат №{result['id']}.")
    results = research.list_results(db, pid)
    if results:
        st.subheader("Импортированные исследования")
        st.dataframe([{"№": row["id"], "Источник №": row["source_id"], "Дата исследования": row["researched_at"],
                       "Площадка": row["information_source"], "Ограничения": row["limitations"],
                       "Задание №": row["job_id"]} for row in results], hide_index=True)


def profiles_page(db, pid):
    import json
    organizations = registry.list_organizations(db, pid)
    if not organizations:
        st.info("Организаций пока нет.")
        return
    names = {row["id"]: row["name"] for row in organizations}
    oid = st.selectbox("Организация", list(names), format_func=names.get, key=f"digital_profile_{pid}")
    profile = research.organization_profile(db, pid, oid)
    st.caption("Ручной ввод, внешнее исследование ChatGPT и HTTP-снимки имеют разное происхождение. Пустое поле означает отсутствие данных, а не услуги.")
    for field, rows in profile["facts"].items():
        st.subheader(field)
        st.dataframe([{"Значение": json.dumps(row["value"], ensure_ascii=False) if isinstance(row["value"], (dict, list)) else row["value"],
                       "Происхождение": row["origin"],
                       "URL": row["source_url"], "Дата": row["observed_at"], "Площадка": row["information_source"]}
                      for row in rows], hide_index=True)
    if profile["conflicts"]:
        st.warning("Обнаружены противоречащие сведения. Проверьте источники вручную.")
        st.dataframe([{"Поле": field, "Значение": str(row["value"]), "Источник": row["information_source"],
                       "URL": row["source_url"], "Дата": row["observed_at"]}
                      for field, rows in profile["conflicts"].items() for row in rows], hide_index=True)
