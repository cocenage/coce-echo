"""Semantic core in the active project."""

import json

import streamlit as st

from coce_echo.crawler import storage as crawl
from coce_echo.discovery.profiles import get_profile
from coce_echo.discovery.queries import list_queries

from . import analysis, exchange, storage

SOURCES = {"manual": "Ручной ввод", "discovery": "Discovery", "crawler": "Crawler",
           "wordstat": "Wordstat", "chatgpt": "ChatGPT"}


def _save(message):
    st.session_state.semantic_notice = message
    st.rerun()


def _cluster_names(db, pid):
    return {row["id"]: row["name"] for row in storage.clusters(db, pid)}


def _select(label, labels, value):
    options = list(labels)
    return st.selectbox(label, options, index=options.index(value), format_func=labels.get)


def _keywords(db, pid):
    with st.form(f"semantic_manual_{pid}", clear_on_submit=True):
        phrase = st.text_input("Новая фраза")
        region = st.text_input("Регион")
        if st.form_submit_button("Добавить ключ"):
            count = storage.add_keywords(db, pid, [{"phrase": phrase, "region": region}], "manual")
            _save(f"Новых ключей: {count}.")

    keys = storage.keywords(db, pid)
    if not keys:
        st.info("Добавьте фразы вручную или откройте импорт.")
        return
    clusters = {None: "Без кластера", **_cluster_names(db, pid)}
    query = analysis.normalize(st.text_input("Поиск фразы"))
    states = st.multiselect("Статусы", list(storage.STATUSES), format_func=storage.STATUSES.get)
    origins = st.multiselect("Источники", list(SOURCES), format_func=SOURCES.get)
    topics = st.multiselect("Фильтр по кластерам", list(clusters), format_func=clusters.get)
    filtered = [key for key in keys if query in key["normalized"] and (not states or key["status"] in states)
                and (not topics or key["cluster_id"] in topics)
                and (not origins or any(e["source"] in origins for e in key["evidence"]))]
    if not filtered:
        st.info("По фильтрам ничего не найдено.")
        return

    st.dataframe([{
        "Фраза": k["phrase"], "Кластер": clusters[k["cluster_id"]], "Статус": storage.STATUSES[k["status"]],
        "Источники": ", ".join(dict.fromkeys(SOURCES[e["source"]] for e in k["evidence"])),
        "Частотность Wordstat": ", ".join(dict.fromkeys(
            f'{e["frequency"]} ({e["region"] or "регион не указан"})' for e in k["evidence"] if e["frequency"] is not None)),
        "Приоритет": storage.PRIORITIES[k["priority"]], "Намерение": storage.INTENTS[k["intent"]],
        "Целевая страница": k["target_url"],
    } for k in filtered], hide_index=True)
    choices = {key["id"]: key for key in filtered}
    selected = st.selectbox("Карточка ключа", list(choices), format_func=lambda key: choices[key]["phrase"],
                            key=f"semantic_key_{pid}")
    key = choices[selected]
    st.text(f'Нормализованная фраза — {key["normalized"]}')
    st.dataframe([{"Оригинал": e["phrase"], "Источник": SOURCES[e["source"]], "Ссылка / запись": e["source_ref"],
                   "Получен": e["received_at"], "Частотность": e["frequency"], "Регион": e["region"]}
                  for e in key["evidence"]], hide_index=True)
    with st.form(f"semantic_edit_{pid}_{selected}"):
        cluster = _select("Кластер", clusters, key["cluster_id"])
        priority = _select("Приоритет", storage.PRIORITIES, key["priority"])
        intent = _select("Поисковое намерение", storage.INTENTS, key["intent"])
        status = _select("Статус", storage.STATUSES, key["status"])
        target = st.text_input("Целевая страница сайта", value=key["target_url"])
        if st.form_submit_button("Сохранить ключ"):
            storage.edit_keyword(db, pid, selected, cluster, priority, intent, status, target)
            _save("Ключ сохранён.")
    with st.expander("Похожие запросы"):
        matches = analysis.similar(key, keys)
        if matches:
            st.dataframe([{"Фраза": item["phrase"], "Сходство строк": score} for score, item in matches], hide_index=True)
        else:
            st.caption("Похожих фраз в проекте нет.")


def _clusters(db, pid):
    with st.form(f"semantic_rules_{pid}"):
        rules = storage.rules(db, pid)
        stop = st.text_area("Стоп-слова", "\n".join(rules["stop"]), help="По одному на строку.")
        minus = st.text_area("Минус-слова и фразы", "\n".join(rules["minus"]), help="По одной фразе на строку.")
        if st.form_submit_button("Сохранить правила"):
            storage.save_rules(db, pid, stop.splitlines(), minus.splitlines())
            _save("Правила сохранены.")
    labels = {None: "Новый кластер", **_cluster_names(db, pid)}
    selected = st.selectbox("Редактируемый кластер", list(labels), format_func=labels.get, key=f"cluster_{pid}")
    with st.form(f"semantic_cluster_{pid}_{selected}"):
        name = st.text_input("Название кластера", value=labels[selected] if selected else "")
        if st.form_submit_button("Сохранить кластер"):
            storage.save_cluster(db, pid, name, selected)
            _save("Кластер сохранён.")
    a, b = st.columns(2)
    if a.button("Автогруппировка"):
        _save(f"Создано кластеров: {storage.auto_group(db, pid)}.")
    if b.button("Отменить последнюю автогруппировку"):
        _save(f"Снято автоматических назначений: {storage.undo_group(db, pid)}.")
    st.caption("Перемещайте ключи между кластерами в карточке ключа.")


def _scan_labels(db, pid):
    return {s["id"]: f'№{s["id"]} · {s["site_url"]} · {s["created_at"]}'
            for s in crawl.list_scans(db, pid) if s["status"] in {"completed", "partial", "cancelled"}
            and not s["excluded_from_analysis"]}


def _import_export(db, pid):
    from coce_echo import research
    keys = storage.keywords(db, pid)
    clusters = _cluster_names(db, pid)
    st.download_button("Экспорт ядра CSV", lambda: exchange.export_csv(keys, clusters),
                       file_name="semantic.csv", mime="text/csv")
    st.download_button("Экспорт ядра JSON",
                       lambda: json.dumps({"schema_version": "0.4", "keywords": keys, "clusters": clusters}, ensure_ascii=False),
                       file_name="semantic.json", mime="application/json")
    if st.button("Добавить включённые запросы Discovery"):
        rows = [{"phrase": query["text"], "source_ref": str(query["id"])}
                for query in list_queries(db, pid) if query["enabled"]]
        _save(f'Новых ключей: {storage.add_keywords(db, pid, rows, "discovery")}.')
    if st.button("Добавить кандидатов из внешних исследований"):
        _save(f'Новых кандидатов: {storage.add_keywords(db, pid, research.semantic_rows(db, pid), "external_research")}.')
    scans = _scan_labels(db, pid)
    if scans:
        scan = st.selectbox("Сканирование для извлечения фраз", list(scans), format_func=scans.get, key=f"extract_{pid}")
        if st.button("Извлечь кандидатов Crawler"):
            rules = storage.rules(db, pid)
            rows = analysis.candidates(crawl.list_pages(db, pid, scan), rules["stop"], rules["minus"])
            rows = ({**row, "source_ref": f'{row["source_ref"]} · снимок №{scan}'} for row in rows)
            _save(f'Новых кандидатов: {storage.add_keywords(db, pid, rows, "crawler")}.')
    with st.form(f"semantic_wordstat_{pid}"):
        file = st.file_uploader("Выгрузка Wordstat", type=["csv", "xlsx"], max_upload_size=5)
        region = st.text_input("Регион, если его нет в файле")
        if st.form_submit_button("Импорт Wordstat"):
            if file is None:
                raise ValueError("Выберите файл Wordstat.")
            rows = exchange.wordstat(file.getvalue(), file.name, region)
            _save(f'Новых ключей: {storage.add_keywords(db, pid, rows, "wordstat")}.')
    with st.form(f"semantic_chatgpt_{pid}"):
        file = st.file_uploader("Файл JSON ChatGPT", type=["json"], max_upload_size=5)
        text = st.text_area("Или вставьте JSON ChatGPT")
        if st.form_submit_button("Импорт кандидатов ChatGPT"):
            try:
                document = file.getvalue().decode("utf-8-sig") if file else text
            except UnicodeError as error:
                raise ValueError("Файл JSON должен использовать UTF-8.") from error
            rows = exchange.chatgpt(document)
            _save(f'Новых кандидатов: {storage.add_keywords(db, pid, rows, "chatgpt")}.')


def _coverage(db, pid):
    keys = [key for key in storage.keywords(db, pid) if key["status"] != "excluded"]
    scans = _scan_labels(db, pid)
    names = _cluster_names(db, pid)
    own = st.selectbox("Сканирование собственного сайта", list(scans), index=None,
                       placeholder="Выберите снимок", format_func=scans.get, key=f"own_scan_{pid}")
    rivals = st.multiselect("Сканирования конкурентов", [scan for scan in scans if scan != own],
                            format_func=scans.get, key=f"rival_scans_{pid}")
    signature = (own, tuple(rivals), tuple((key["id"], names.get(key["cluster_id"], "")) for key in keys))
    result_key = f"semantic_coverage_{pid}"
    if st.button("Рассчитать покрытие", disabled=not keys or not (own or rivals)):
        own_pages = _html_pages(db, pid, own) if own else []
        own_hits = analysis.coverage(keys, own_pages)
        rival_hits = {key["id"]: [] for key in keys}
        for scan in rivals:
            for key_id, hits in analysis.coverage(keys, _html_pages(db, pid, scan)).items():
                rival_hits[key_id].extend({"scan_id": scan, **hit} for hit in hits)
        hits = [{"phrase": key["phrase"], "cluster": names.get(key["cluster_id"], ""),
                 "own": own_hits[key["id"]], "competitors": rival_hits[key["id"]]} for key in keys]
        st.session_state[result_key] = (signature, own_pages != [], hits)

    result = st.session_state.get(result_key)
    hits = []
    if result and result[0] == signature:
        _, has_own_pages, hits = result
        if has_own_pages:
            uncovered = {}
            for hit in hits:
                if not hit["own"]:
                    topic = hit["cluster"] or hit["phrase"]
                    uncovered[topic] = uncovered.get(topic, 0) + 1
            if uncovered:
                st.subheader("Потенциально неохваченные тематики")
                st.dataframe([{"Тема": name, "Ключей без совпадения": count} for name, count in uncovered.items()], hide_index=True)
        elif own:
            st.info("В выбранном сканировании нет HTML для оценки покрытия.")
        index = st.selectbox("Совпадения для ключа", range(len(hits)), format_func=lambda i: hits[i]["phrase"])
        for key, title in (("own", "Собственный сайт"), ("competitors", "Конкуренты")):
            st.subheader(title)
            if hits[index][key]:
                st.dataframe([{"Страница": hit["url"], "Поля": ", ".join(hit["fields"])}
                              for hit in hits[index][key]], hide_index=True)
            else:
                st.caption("Совпадений в выбранных снимках нет.")

    context = {"schema_version": "0.4", "profile": get_profile(db, pid), "keywords": keys,
               "clusters": names, "coverage": hits}
    task = ('Проанализируй семантическое ядро по приложенным данным. Используй только известную '
            'частотность Wordstat и считай фразы со статусом candidate гипотезами. Верни новые кандидаты '
            'в формате {"schema_version":"0.4","keywords":[{"phrase":"…","region":"…"}]}.\n\n')
    st.download_button("Скачать контекст для ChatGPT", lambda: task + json.dumps(context, ensure_ascii=False),
                       file_name="semantic-context.txt", mime="text/plain")


def _html_pages(db, pid, scan):
    return [page for page in crawl.list_pages(db, pid, scan)
            if 200 <= (page["status_code"] or 0) < 300 and "title" in page["data"]]


def render_semantic(db, pid):
    st.title("Semantic")
    pages = {"Ключи": _keywords, "Кластеры": _clusters, "Импорт и экспорт": _import_export, "Покрытие": _coverage}
    section = st.radio("Семантическое ядро", list(pages), horizontal=True, label_visibility="collapsed",
                       key=f"semantic_section_{pid}")
    if notice := st.session_state.pop("semantic_notice", None):
        st.success(notice)
    try:
        pages[section](db, pid)
    except ValueError as error:
        st.error(str(error))
