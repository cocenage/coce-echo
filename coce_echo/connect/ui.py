"""Streamlit workflow for Connect."""

import difflib
import json
from pathlib import Path, PurePosixPath

import streamlit as st

from coce_echo.database import open_database
from coce_echo.media.library import history, result_bytes
from coce_echo.optimizer import inputs, store
from coce_echo.ui_details import show as show_details

from . import bridge, local, service, verification

SECTIONS = ("Подключения", "Пакеты к внедрению", "Предварительный просмотр", "История операций",
            "Проверка результатов", "Резервные копии")


def _label(row):
    fields = inputs.WEBSITE if row["platform"] == "website" else inputs.LOCAL
    return fields.get(row["field"], "Ответ на отзыв")


def _text(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)


def _materials(db, pid, rows, photos):
    for row in rows:
        with st.expander(f"Правка №{row['id']} · {_label(row)}"):
            st.link_button("Открыть целевую страницу", row["target"])
            st.text(inputs.PLATFORMS[row["platform"]])
            if row["subject"]:
                st.text(row["subject"])
            old, new = _text(row["original"]), row["proposed"]
            st.write("Исходное значение")
            st.code(old, language=None)
            st.write("Утверждённое значение")
            st.code(new, language=None)
            diff = "\n".join(difflib.unified_diff(old.splitlines(), new.splitlines(), "до", "после", lineterm=""))
            if diff:
                st.code(diff, language="diff")
            st.write("Связанные ключи")
            st.text(", ".join(row["keywords"]) or "Нет связанных ключей")
            st.write("Доказательства из аудита")
            show_details(row["evidence"])
            if row["field"] == "review_response":
                show_details(row["basis"].get("context", {}).get("review", {}))
    if not photos:
        return
    media = {row["id"]: row for row in history(db, pid)}
    database_path = Path(db.execute("PRAGMA database_list").fetchone()["file"])

    def download(ident):
        with open_database(database_path) as connection:
            return result_bytes(connection, pid, ident)

    for photo in photos:
        ident = photo["result_id"]
        st.caption(f"Фото №{ident} · {photo['target']} · {photo['service']}")
        st.download_button("Скачать подготовленное фото", lambda ident=ident: download(ident),
                           file_name=media[ident]["filename"],
                           key=f"connect_photo_{pid}_{ident}_{photo['platform']}_{photo['target']}_{photo['service']}")


def _connections(db, pid):
    kind = st.selectbox("Тип подключения", list(service.ADAPTERS), format_func=lambda key: service.ADAPTERS[key][0])
    with st.form(f"connect_registry_{pid}"):
        name = st.text_input("Название")
        url = st.text_input("Целевой сайт или URL карточки")
        root = st.text_input("Разрешённая локальная папка проекта") if kind == "html" else ""
        if st.form_submit_button("Добавить подключение"):
            service.add_connection(db, pid, name, kind, url, root)
            st.rerun()
    rows = {row["id"]: row for row in service.connections(db, pid)}
    if not rows:
        st.info("Добавьте подключение для сайта или карточки.")
        return
    labels = {"unchecked": "Не проверено", "ready": "Настроено", "unavailable": "Проверьте настройки"}
    st.dataframe([{"Название": row["name"], "Тип": service.ADAPTERS[row["kind"]][0],
                   "Сайт": row["site"], "Папка": row["root"], "Возможности": service.ADAPTERS[row["kind"]][1],
                   "Статус": labels[row["status"]], "Последняя проверка": row["checked_at"],
                   "Пояснение": row["check_detail"]} for row in rows.values()], hide_index=True)
    cid = st.selectbox("Проверить подключение", list(rows), format_func=lambda i: rows[i]["name"])
    if st.button("Проверить настройки"):
        service.check_connection(db, pid, cid)
        st.rerun()


def _plan(db, pid, section):
    connections = {row["id"]: row["name"] for row in service.connections(db, pid)}
    packages = {row["id"]: row["name"] for row in store.packages(db, pid)}
    if not connections or not packages:
        st.info("Добавьте подключение и утвердите пакет в Optimizer.")
        return
    cid = st.selectbox("Подключение", list(connections), format_func=connections.get, key=f"connect_target_{pid}")
    pkg = st.selectbox("Пакет Optimizer", list(packages), format_func=packages.get, key=f"connect_package_{pid}")
    key = f"connect_plan_{pid}_{cid}_{pkg}"
    initial = service.preview(db, pid, cid, pkg)
    if section == "Пакеты к внедрению":
        if initial["changes"]:
            st.dataframe([{"№": row["id"], "Ревизия": row["revision"], "Цель": row["target"],
                           "Поле": _label(row), "Статус": "Утверждено"} for row in initial["changes"]], hide_index=True)
            st.caption("Проверьте пакет на вкладке «Предварительный просмотр».")
        else:
            st.info("Для этого подключения нет актуальных утверждённых правок.")
        for reason in initial["omitted"]:
            st.warning(reason)
        return
    mapping = {}
    is_html = initial["connection"]["kind"] == "html"
    if is_html:
        st.caption(f"Разрешённая папка: {initial['connection']['root']}")
        for idx, url in enumerate(dict.fromkeys(row["target"] for row in initial["changes"])):
            mapping[url] = st.text_input(f"Относительный HTML-файл для {url}", key=f"{key}_path_{idx}",
                                         placeholder="index.html")
    if st.button("Проверить и показать разницу"):
        plan = service.preview(db, pid, cid, pkg, mapping)
        st.session_state[key] = (mapping, plan["token"])
    if key not in st.session_state:
        return
    saved_mapping, token = st.session_state[key]
    plan = service.preview(db, pid, cid, pkg, mapping)
    if saved_mapping != mapping or plan["token"] != token:
        st.warning("Предпросмотр устарел. Проверьте разницу заново.")
        return
    for reason in plan["omitted"]:
        st.warning(reason)
    for conflict in plan["conflicts"]:
        st.error(conflict)
    _materials(db, pid, plan["changes"], [])
    for row in plan["files"]:
        with st.expander(row["path"]):
            st.text(f"SHA-256 до    {row['before_hash']}\nSHA-256 после {row['after_hash']}")
            st.code(row["diff"] or "Содержимое совпадает", language="diff")
    if plan["conflicts"]:
        return
    if is_html:
        confirmed = st.checkbox("Подтверждаю запись перечисленных файлов", key=key + token)
        if st.button("Применить с резервной копией", disabled=not confirmed):
            oid = service.apply_local(db, pid, cid, pkg, mapping, token)
            st.session_state["connect_notice"] = f"Операция №{oid} выполнена. Откройте «Проверка результатов»."
            st.session_state.pop(key, None)
            st.rerun()
    elif st.button("Подготовить операцию"):
        oid = service.prepare(db, pid, cid, pkg, token)
        st.session_state["connect_notice"] = f"Операция №{oid} подготовлена. Материалы доступны в истории."
        st.session_state.pop(key, None)
        st.rerun()


def _external(db, pid, op):
    oid, kind = op["id"], op["payload"]["kind"]
    if kind == "manual":
        st.write("Чек-лист действий")
        for row in op["payload"]["changes"]:
            st.text(f"□ Правка №{row['id']} · обновить {_label(row)} и сверить сохранённое значение")
        _materials(db, pid, op["payload"]["changes"], op["payload"]["photos"])
    else:
        st.download_button("Скачать JSON-пакет", inputs.json_text(bridge.manifest(op)),
                           file_name=f"connect-{oid}.json")
        if kind == "codex":
            task = bridge.prompt(op)
            st.code(task, language=None)
            st.download_button("Скачать задание Codex", task, file_name=f"connect-{oid}.md")
        st.download_button("Скачать шаблон отчёта", inputs.json_text(bridge.report_template(op)),
                           file_name=f"connect-report-{oid}.json")
        if op["payload"]["photos"]:
            _materials(db, pid, [], op["payload"]["photos"])
    if op["scan_floor"] is None and op["status"] in {"prepared", "mismatch"}:
        if kind == "manual":
            note = st.text_area("Доказательство ручного внедрения", key=f"connect_note_{oid}")
            if st.button("Отметить внедрение", disabled=not note.strip()):
                bridge.record(db, pid, oid, note=note)
                st.rerun()
        else:
            upload = st.file_uploader("JSON-отчёт", type=["json"], max_upload_size=1, key=f"connect_report_file_{oid}")
            text = st.text_area("Или вставьте JSON отчёта", key=f"connect_report_{oid}")
            raw = upload.getvalue() if upload else text
            if raw:
                st.dataframe(bridge.preview_report(op, raw), hide_index=True)
                if st.button("Сохранить проверенный отчёт"):
                    bridge.record(db, pid, oid, raw)
                    st.rerun()
        if op["status"] == "prepared" and st.button("Отменить подготовленное задание"):
            bridge.cancel(db, pid, oid)
            st.rerun()


def _operation_page(db, pid, section, logger):
    rows = {row["id"]: row for row in service.operations(db, pid)}
    if section == "Резервные копии":
        rows = {ident: row for ident, row in rows.items() if service.backups(db, pid, ident)}
    if section == "Проверка результатов":
        rows = {ident: row for ident, row in rows.items() if service.operation(db, pid, ident)["scan_floor"] is not None
                and row["status"] in {"implemented", "pending", "mismatch", "verified"}}
    if not rows:
        st.info("Подходящих операций пока нет.")
        return
    oid = st.selectbox("Операция", list(rows), format_func=lambda i: f"№{i} · {rows[i]['package_name']} · "
                       f"{service.STATUSES[rows[i]['status']]}", key=f"connect_op_{pid}_{section}")
    op = service.operation(db, pid, oid)
    events = service.events(db, pid, oid)
    if section == "История операций":
        st.dataframe([{"Дата": row["occurred_at"], "Статус": service.STATUSES[row["status"]],
                       "Подробности": row["detail"]} for row in events], hide_index=True)
        if op["payload"]["kind"] != "html":
            _external(db, pid, op)
    elif section == "Резервные копии":
        for row in service.backups(db, pid, oid):
            st.text(f"{row['path']}\nSHA-256 до    {row['before_hash']}\nSHA-256 после {row['after_hash']}")
            st.download_button("Скачать оригинал", row["original"], file_name=PurePosixPath(row["path"]).name,
                               key=f"connect_backup_{oid}_{row['path']}")
        allowed = op["status"] != "cancelled"
        confirmed = st.checkbox("Подтверждаю восстановление оригиналов", key=f"connect_rollback_{oid}", disabled=not allowed)
        if st.button("Восстановить по контрольным суммам", disabled=not confirmed or not allowed):
            service.rollback(db, pid, oid, confirmed)
            st.rerun()
    else:
        st.write(service.STATUSES[op["status"]])
        supported = [row for row in op["payload"]["changes"] if row["platform"] == "website" and row["field"] in local.FIELDS]
        if supported:
            if st.button("Запустить повторный Crawler"):
                ids = verification.start(db, pid, oid, logger)
                st.success(f"Запущены сканирования {', '.join(map(str, ids))}. Прогресс доступен в Crawler.")
            if st.button("Сравнить с новыми снимками"):
                result = verification.verify(db, pid, oid)
                st.write(service.STATUSES[result["status"]])
                show_details(result["checks"])
        manual = [row for row in op["payload"]["changes"] if row not in supported]
        if manual:
            with st.form(f"connect_manual_check_{oid}"):
                checks = {}
                for row in manual:
                    st.text(f"Правка №{row['id']} · {row['target']}")
                    actual = st.text_area(f"Фактическое значение №{row['id']}")
                    evidence = st.text_input(f"Источник и дата проверки №{row['id']}")
                    checks[row["id"]] = actual, evidence
                if st.form_submit_button("Сравнить ручные наблюдения"):
                    result = verification.verify_manual(db, pid, oid, checks)
                    st.write(service.STATUSES[result["status"]])
                    show_details(result["checks"])


def render_connect(db, pid, logger):
    st.title("Connect")
    if notice := st.session_state.pop("connect_notice", None):
        st.success(notice)
    section = st.radio("Раздел Connect", SECTIONS, horizontal=True, label_visibility="collapsed",
                       key=f"connect_section_{pid}")
    try:
        if section == "Подключения":
            _connections(db, pid)
        elif section in {"Пакеты к внедрению", "Предварительный просмотр"}:
            _plan(db, pid, section)
        else:
            _operation_page(db, pid, section, logger)
    except (ValueError, OSError) as error:
        st.error(str(error))
