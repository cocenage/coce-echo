"""Streamlit workspace for local preparation, review and export."""
import difflib
import json
from pathlib import Path

import streamlit as st

from coce_echo.database import open_database
from coce_echo.intelligence import store as intelligence
from coce_echo.intelligence.engine import evidence_index
from coce_echo.media import library as media
from coce_echo.semantic import storage as semantic
from coce_echo.ui_details import show as show_details

from . import exchange, inputs, store


def _notice(message):
    st.session_state.optimizer_notice = message
    st.rerun()


def _profiles(db, pid):
    scope = st.selectbox("Профиль", ["facts", "brand", *(p for p in inputs.PLATFORMS if p != "website")],
                         format_func=lambda p: {"facts": "Подтверждённые факты", "brand": "Правила бренда"}
                         .get(p, inputs.PLATFORMS.get(p)))
    fields = {"facts": inputs.FACTS, "brand": inputs.BRAND}.get(scope, {"url": "URL карточки", **inputs.LOCAL})
    previous = inputs.settings(db, pid, scope)
    if scope not in {"facts", "brand"}:
        st.caption("Запишите значения, которые видны на площадке, и URL карточки.")
    with st.form(f"optimizer_settings_{pid}_{scope}"):
        values = {key: st.text_area(label, previous.get(key, ""), height=80) for key, label in fields.items()}
        if st.form_submit_button("Сохранить профиль"):
            inputs.save_settings(db, pid, scope, values)
            _notice("Профиль сохранён.")
    st.subheader("Расхождения между площадками")
    found = inputs.discrepancies(db, pid)
    if found:
        st.dataframe(found, hide_index=True)
    else:
        st.info("Среди заполненных значений расхождений нет.")


def _reviews(db, pid):
    with st.form(f"optimizer_reviews_{pid}"):
        platform = st.selectbox("Площадка отзыва", [p for p in inputs.PLATFORMS if p != "website"],
                                format_func=inputs.PLATFORMS.get)
        reference = st.text_input("Ссылка или идентификатор отзыва")
        author = st.text_input("Имя автора")
        body = st.text_area("Текст отзыва")
        csv_file = st.file_uploader("CSV отзывов (platform, reference, author, body)", type=["csv"], max_upload_size=2)
        if st.form_submit_button("Импортировать отзывы"):
            rows = (inputs.review_csv(csv_file.getvalue().decode("utf-8-sig")) if csv_file else
                    [dict(platform=platform, reference=reference, author=author, body=body)])
            count = inputs.add_reviews(db, pid, rows)
            _notice(f"Импортировано отзывов: {count}.")
    rows = inputs.reviews(db, pid)
    if rows:
        st.dataframe(rows, hide_index=True)
        st.caption("Включите нужные отзывы в контекст ChatGPT. Ответ можно отредактировать и утвердить в пакете.")
    else:
        st.info("Загрузите реальные отзывы, чтобы подготовить ответы.")


def _pick_package(db, pid):
    audits = {a["id"]: a for a in intelligence.history(db, pid)}
    with st.expander("Новый пакет"):
        if not audits:
            st.info("Создайте аудит в Intelligence, чтобы открыть новый пакет.")
        else:
            with st.form(f"optimizer_new_{pid}"):
                seed = st.session_state.get(f"optimizer_seed_{pid}", {})
                default_audit = seed.get("audit_id")
                audit_id = st.selectbox("Аудит Intelligence", list(audits),
                                        index=list(audits).index(default_audit) if default_audit in audits else 0,
                                        key=f"optimizer_new_audit_{pid}",
                                        format_func=lambda i: f'№{i} · {audits[i]["site_url"]}')
                name = st.text_input("Название пакета")
                if st.form_submit_button("Создать пакет"):
                    ident = store.create(db, pid, audit_id, name)
                    st.session_state[f"optimizer_package_{pid}"] = ident
                    _notice("Пакет создан.")
    packages = {pkg["id"]: pkg for pkg in store.packages(db, pid)}
    if not packages:
        return None
    return st.selectbox("Пакет", list(packages), key=f"optimizer_package_{pid}",
                        format_func=lambda i: f'{packages[i]["name"]} · аудит №{packages[i]["audit_id"]}')


def _label(row):
    fields = inputs.WEBSITE if row["platform"] == "website" else inputs.LOCAL
    return f'{inputs.PLATFORMS[row["platform"]]} · {fields.get(row["field"], "Ответ на отзыв")} · {row["target"]}'


def _seed(report):
    items = {item["id"]: item for item in report["opportunities"]}
    opportunity = st.selectbox("Возможность из аудита", [None, *items], key=f'optimizer_opportunity_{report["audit_id"]}',
                               format_func=lambda i: items[i]["description"] if i else "Без привязки")
    item = items.get(opportunity, {})
    return {"reason": item.get("description", ""), "evidence": item.get("evidence", []),
            "target": item.get("target_url", ""), "priority": item.get("priority", "normal")}


def _editor(db, pid, package_id, report, row=None):
    value = row or _seed(report)
    prefix = f"optimizer_{pid}_{package_id}_" + (f'{row["id"]}_{row["revision"]}' if row else "new")
    default_platform = value.get("platform", "website")
    platform = st.selectbox("Площадка", list(inputs.PLATFORMS), key=prefix + "_platform",
                            index=list(inputs.PLATFORMS).index(default_platform), format_func=inputs.PLATFORMS.get)
    fields = inputs.WEBSITE if platform == "website" else {**inputs.LOCAL, "review_response": "Ответ на отзыв"}
    field = st.selectbox("Поле изменения", list(fields), key=prefix + "_" + platform + "_field",
                         index=list(fields).index(value["field"]) if value.get("field") in fields else 0,
                         format_func=fields.get)
    evidence = evidence_index(report["inputs"])
    keywords = {key["id"]: key["phrase"] for key in semantic.keywords(db, pid)}
    own = store._own(report)
    if platform == "website":
        default_target = value.get("target") if default_platform == platform and value.get("target") else own["scan"]["site_url"]
    else:
        default_target = inputs.settings(db, pid, platform).get("url", "")
    proposed = value.get("proposed", "")
    if not row and field == "name":
        proposed = inputs.settings(db, pid, "facts").get("name", "")
    if field == "review_response":
        reviews = {item["id"]: item for item in inputs.reviews(db, pid) if item["platform"] == platform}
        selected = int(value["target"]) if row and row["field"] == field else None
        review_id = st.selectbox("Отзыв", list(reviews), index=list(reviews).index(selected) if selected in reviews else None,
                                 key=prefix + "_" + platform + "_review", format_func=lambda i:
                                 f'{reviews[i]["author"]} · {reviews[i]["body"][:120]}')
        if review_id is not None:
            st.text(reviews[review_id]["body"])
    with st.form(prefix + "_" + platform + "_" + field):
        if field == "review_response":
            target = str(review_id) if review_id is not None else ""
        else:
            target = st.text_input("Целевой URL", value["target"] if row and default_platform == platform else default_target)
        subject = st.text_input("URL изображения", value.get("subject", "")) if field == "alt" else ""
        payload = dict(platform=platform, field=field, target=target, subject=subject,
                       proposed=st.text_area("Предлагаемое значение", proposed, height=180),
                       reason=st.text_area("Обоснование", value.get("reason", "")),
                       keyword_ids=st.multiselect("Ключи Semantic", list(keywords), format_func=keywords.get,
                           default=[i for i in value.get("keyword_ids", []) if i in keywords]),
                       evidence=st.multiselect("Доказательства Intelligence", list(evidence),
                           default=[ref for ref in value.get("evidence", []) if ref in evidence]),
                       priority=st.selectbox("Приоритет", list(store.PRIORITY), format_func=store.PRIORITY.get,
                                             index=list(store.PRIORITY).index(value.get("priority", "normal"))))
        refresh = st.checkbox("Взять исходное значение из актуального наблюдения") if row else False
        if st.form_submit_button("Сохранить черновик"):
            if row:
                store.edit(db, pid, package_id, row["id"], row["revision"], payload, refresh)
            else:
                store.add(db, pid, package_id, payload)
            _notice("Черновик сохранён.")


def _compare(row):
    original = row["basis"]["original"]
    original = original if isinstance(original, str) else inputs.json_text(original) if original is not None else ""
    left, right = st.columns(2)
    left.caption("Исходное значение")
    if original:
        left.code(original, language=None)
    else:
        left.write("Пустое значение" if row["basis"]["original"] == "" else "Нет наблюдения")
    right.caption("Предлагаемое значение")
    right.code(row["proposed"], language=None)
    if original and row["proposed"]:
        with st.expander("Текстовые различия"):
            st.code("\n".join(difflib.unified_diff(original.splitlines(), row["proposed"].splitlines(), lineterm="")),
                    language="diff")


def _workspace(db, pid, package_id, report):
    mode = st.radio("Изменения", ["Чек-лист", "Новый черновик"], horizontal=True, key=f"optimizer_mode_{package_id}")
    if mode == "Новый черновик":
        _editor(db, pid, package_id, report)
        return
    rows = store.changes(db, pid, package_id)
    if not rows:
        st.info("В пакете пока нет изменений.")
        return
    rows = {row["id"]: {**row, "stale": store.stale(db, pid, report, row)} for row in rows}
    st.dataframe([{"№": i, "Изменение": _label(row), "Приоритет": store.PRIORITY[row["priority"]],
                   "Статус": store.STATUS[row["status"]], "Устарело": row["stale"]}
                 for i, row in rows.items()], hide_index=True)
    ident = st.selectbox("Карточка изменения", list(rows), format_func=lambda i: f"№{i} · {_label(rows[i])}")
    row = rows[ident]
    if row["stale"]:
        st.warning("Исходные данные изменились. Сохраните черновик с актуальным наблюдением.")
        show_details(store.source(db, pid, report, row, current=True))
    for match in store.duplicates(db, pid, package_id, report, row):
        st.warning(match)
    if row["field"] == "review_response":
        review = row["basis"]["context"]["review"]
        with st.expander("Исходный отзыв", expanded=True):
            st.text(review["author"])
            st.text(review["body"])
    _compare(row)
    st.text(row["reason"])
    with st.expander("Доказательства и история"):
        evidence = evidence_index(report["inputs"])
        if row["evidence"]:
            show_details({key: evidence[key] for key in row["evidence"]})
        show_details(store.history(db, pid, package_id, ident))
    statuses = store.NEXT[row["status"]]
    if statuses:
        with st.form(f"optimizer_status_{package_id}_{ident}_{row['revision']}"):
            target = st.selectbox("Следующий статус", statuses, format_func=store.STATUS.get)
            if st.form_submit_button("Установить статус"):
                store.status(db, pid, package_id, ident, row["revision"], target)
                _notice("Статус сохранён.")
    if row["revision"] > 1 and st.button("Отменить последнее действие"):
        store.undo(db, pid, package_id, ident, row["revision"])
        _notice("Предыдущая версия восстановлена.")
    if row["status"] not in {"implemented", "verified"}:
        with st.expander("Редактировать изменение"):
            _editor(db, pid, package_id, report, row)
    if row["status"] in {"approved", "implemented", "pending_verification", "verified", "mismatch"}:
        from coce_echo.ui import navigate_to

        target = "Проверка результатов" if row["status"] != "approved" else "Пакеты к внедрению"
        st.button("Открыть внедрение и проверку", key=f"optimizer_to_connect_{pid}_{ident}",
                  on_click=navigate_to, args=("Connect", pid, target))


def _photos(db, pid, package_id, report):
    photos = {row["id"]: row for row in media.history(db, pid)}
    if photos:
        platform = st.selectbox("Площадка для фото", list(inputs.PLATFORMS), format_func=inputs.PLATFORMS.get)
        default = (store._own(report)["scan"]["site_url"] if platform == "website" else
                   inputs.settings(db, pid, platform).get("url", ""))
        with st.form(f"optimizer_photo_{pid}_{package_id}_{platform}"):
            result = st.selectbox("Результат Image Engine", list(photos), format_func=lambda i: f'№{i} · {photos[i]["filename"]}')
            target = st.text_input("Страница или карточка", default)
            service = st.text_input("Услуга", photos[result]["manifest"]["service"])
            if st.form_submit_button("Включить фото в пакет"):
                store.attach(db, pid, package_id, result, platform, target, service)
                _notice("Фото включено в пакет.")
    else:
        st.info("Подготовьте фотографии в Image Engine.")
    links = store.photos(db, pid, package_id)
    if links:
        i = st.selectbox("Включённые фото", range(len(links)), format_func=lambda i:
                         f'№{links[i]["result_id"]} · {inputs.PLATFORMS[links[i]["platform"]]} · '
                         f'{links[i]["target"]} · {links[i]["service"]}')
        st.image(media.result_bytes(db, pid, links[i]["result_id"]), width=260)
        if st.button("Убрать фото из пакета"):
            store.detach(db, pid, package_id, links[i])
            _notice("Привязка фотографии удалена.")


def _chat(db, pid, package_id):
    reviews = {row["id"]: row for row in inputs.reviews(db, pid)}
    selected = st.multiselect("Отзывы для включения в контекст ChatGPT", list(reviews), format_func=lambda i:
                              f'№{i} · {reviews[i]["author"]} · {reviews[i]["body"][:80]}')
    ctx = exchange.context(db, pid, package_id, review_ids=selected)
    st.download_button("Скачать контекст JSON", inputs.json_text(ctx), "optimizer-context.json", "application/json")
    st.download_button("Скачать задание ChatGPT", exchange.prompt(ctx), "optimizer-task.txt", "text/plain")
    upload = st.file_uploader("Предложения ChatGPT", type=["json"], max_upload_size=2)
    text = st.text_area("Или вставьте JSON")
    raw = upload.getvalue().decode("utf-8-sig") if upload else text
    key = f"optimizer_preview_{pid}_{package_id}"
    if raw and st.button("Проверить предложения"):
        rows = exchange.preview(db, pid, package_id, raw)
        st.session_state[key] = (raw, exchange.preview_token(rows), rows)
    previous = st.session_state.get(key)
    if raw and previous and previous[0] == raw:
        st.subheader("Предварительный просмотр")
        show_details(previous[2])
        if st.button("Сохранить предложения как черновики"):
            ids = exchange.import_drafts(db, pid, package_id, raw, previous[1])
            st.session_state.pop(key, None)
            _notice(f"Сохранено черновиков: {len(ids)}.")


def _zip(path, pid, package_id):
    with open_database(path) as db:
        return exchange.approved_zip(db, pid, package_id)


def _exports(db, pid, package_id):
    data = exchange.export_data(db, pid, package_id)
    st.download_button("Пакет JSON", inputs.json_text(data), "package.json", "application/json")
    st.download_button("Перечень CSV", exchange.csv_export(data), "changes.csv", "text/csv")
    st.download_button("Чек-лист и задания Markdown", exchange.markdown(data), "implementation.md", "text/markdown")
    count = sum(row["status"] == "approved" and not row["stale"] for row in data["changes"])
    st.caption(f"Утверждённых актуальных изменений для ZIP: {count}. Фотографий в пакете: {len(data['photos'])}.")
    path = Path(db.execute("PRAGMA database_list").fetchone()["file"])
    st.download_button("ZIP для внедрения", lambda: _zip(path, pid, package_id), "optimizer.zip", "application/zip",
                       disabled=not (count or data["photos"]))


def render_optimizer(db, pid):
    st.title("Optimizer")
    if notice := st.session_state.pop("optimizer_notice", None):
        st.success(notice)
    section = st.radio("Рабочая область", ["Пакеты", "Факты и площадки", "Отзывы"], horizontal=True,
                       label_visibility="collapsed", key=f"optimizer_section_{pid}")
    try:
        if section == "Факты и площадки":
            _profiles(db, pid)
        elif section == "Отзывы":
            _reviews(db, pid)
        else:
            package_id = _pick_package(db, pid)
            if package_id is None:
                return
            page = st.radio("Раздел пакета", ["Изменения", "Фотографии", "Обмен с ChatGPT", "Экспорт"], horizontal=True,
                            label_visibility="collapsed",
                            key=f"optimizer_page_{package_id}")
            if page == "Изменения":
                _workspace(db, pid, package_id, store.audit(db, pid, package_id))
            elif page == "Фотографии":
                _photos(db, pid, package_id, store.audit(db, pid, package_id))
            elif page == "Обмен с ChatGPT":
                _chat(db, pid, package_id)
            else:
                _exports(db, pid, package_id)
    except (OSError, ValueError) as error:
        st.error(str(error))
