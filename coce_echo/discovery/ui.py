"""Project-scoped Discovery screens."""
import streamlit as st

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


def render_discovery(db, pid):
    st.title("Discovery")
    section = st.radio("Исследование", ["Профиль исследования", "Поисковые запросы", "Конкуренты", "Интернет-источники", "Импорт и экспорт", "Журнал исследований"], key=f"discovery_section_{pid}")
    try:
        if section == "Профиль исследования":
            profile_page(db, pid)
        elif section == "Поисковые запросы":
            queries_page(db, pid)
        elif section == "Конкуренты":
            organizations_page(db, pid)
        elif section == "Интернет-источники":
            sources_page(db, pid)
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

    st.download_button("Скачать задание для ChatGPT", research_prompt(db, pid), file_name=f"research-{pid}.txt", mime="text/plain")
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
    st.json(preview)
    st.caption("Совпадения будут пропущены. Объединение карточек доступно после проверки в реестре конкурентов.")
    if st.button("Импортировать проверенные данные", key=f"import_apply_{pid}"):
        result = import_data(db, pid, raw, format_name)
        st.success("Импорт завершён.")
        st.json(result)
