import streamlit as st

from coce_echo.connect import service as connect
from coce_echo.crawler import storage as crawler
from coce_echo.discovery import registry
from coce_echo.intelligence import store as intelligence
from coce_echo.media import library as media
from coce_echo.optimizer import inputs

from . import actions, batch, brand, common, reviews, workflows

SECTIONS = ("Обзор", "Сценарии", "Очередь действий", "Пакетное исследование", "Бренд", "Отзывы")


def _route(pid, module):
    if module in SECTIONS:
        root_sections = {"Обзор": ("Overview", "Обзор"), "Сценарии": ("Overview", "Сценарии"),
                         "Очередь действий": ("Overview", "Очередь действий"),
                         "Пакетное исследование": ("Research", "Пакетные исследования"),
                         "Бренд": ("Studio", "Бренд"), "Отзывы": ("Studio", "Отзывы")}
        area, root_section = root_sections[module]
        st.session_state["workspace"] = area
        st.session_state["section"] = root_section
        st.session_state[f"automation_{pid}"] = module
    elif module == "Research Bridge":
        st.session_state["workspace"] = "Research"
        st.session_state["section"] = "Discovery"
        st.session_state[f"discovery_section_{pid}"] = "Исследования источников"
    elif module == "Реестр отзывов":
        st.session_state["workspace"] = "Studio"
        st.session_state["section"] = "Отзывы"
        st.session_state[f"automation_{pid}"] = "Отзывы"
    else:
        from coce_echo.ui import SECTION_WORKSPACE

        st.session_state["workspace"] = SECTION_WORKSPACE[module]
        st.session_state["section"] = module
        if module == "Watch":
            st.session_state[f"watch_section_{pid}"] = "Мониторинг"
        elif module == "Connect":
            st.session_state[f"connect_section_{pid}"] = "История операций"


def _link(pid, module, key):
    st.button(f"Открыть {module}", key=key, on_click=_route, args=(pid, module))


def _read_response(label, key):
    file = st.file_uploader(label, type=["json"], max_upload_size=2, key=key + "_file")
    pasted = st.text_area("Или вставьте JSON", key=key + "_text")
    return file.getvalue() if file else pasted


def _download(task, name, key):
    st.code(task, language=None, wrap_lines=True)
    st.download_button("Скачать задание", task, file_name=name, key=key)


def _sources(db, pid, key):
    organizations = {row["id"]: row["name"] for row in registry.list_organizations(db, pid)}
    rows = registry.list_sources(db, pid)
    selected = st.multiselect("Организации", list(organizations), format_func=organizations.get, key=key + "_org")
    covered = [row["id"] for row in rows if row["organization_id"] in selected]
    others = {row["id"]: row["original_url"] for row in rows if row["id"] not in covered}
    extra = st.multiselect("Дополнительные источники", list(others), format_func=others.get, key=key + "_source")
    st.caption(f"Выбрано источников: {len(covered) + len(extra)}")
    return covered + extra


def _summary(db, pid):
    summary, _, _ = actions.collect(db, pid)
    st.dataframe([{"Показатель": label, "Значение": count} for label, count in summary.items()], hide_index=True)
    st.caption("Актуальность источников и снимков оценивается по наличию наблюдений за 30 дней.")
    rows = [row for row in actions.sync(db, pid) if row["active"] and row["status"] == "open"][:5]
    st.subheader("Следующие действия")
    if not rows:
        st.info("Открытых рекомендаций нет.")
    for row in rows:
        st.text(f"{row['target']} · {row['reason']}")
        _link(pid, row["module"], f"automation_overview_link_{row['id']}")


def _actions(db, pid):
    labels = {"open": "Открыта", "done": "Выполнена", "deferred": "Отложена", "dismissed": "Отклонена"}
    rows = actions.sync(db, pid)
    mode = st.checkbox("Показать историю и неактуальные задачи")
    rows = {row["id"]: row for row in rows if mode or row["active"] and row["status"] in {"open", "deferred"}}
    if not rows:
        st.info("Задач для выбранного фильтра нет.")
        return
    st.dataframe([{"Объект": row["target"], "Раздел": row["module"], "Причина": row["reason"],
                   "Приоритет": {1: "Высокий", 2: "Обычный", 3: "Низкий"}[row["priority"]],
                   "Срок": row["due"], "Отложена до": row["deferred_until"], "Статус": labels[row["status"]],
                   "Решение": row["decision"], "Актуальна": bool(row["active"])} for row in rows.values()], hide_index=True)
    ident = st.selectbox("Задача", list(rows), format_func=lambda key: f"{rows[key]['target']} · {rows[key]['reason']}")
    row = rows[ident]
    _link(pid, row["module"], f"automation_action_link_{ident}")
    if row["active"] and row["status"] in {"open", "deferred"}:
        with st.form(f"automation_decision_{ident}"):
            status = st.selectbox("Решение", ["done", "deferred", "dismissed"], format_func=labels.get)
            reason = st.text_input("Причина решения")
            until = st.date_input("Дата возврата для отложенной задачи")
            if st.form_submit_button("Сохранить решение"):
                actions.decide(db, pid, ident, status, reason, until.isoformat())
                st.rerun()


def _batch(db, pid):
    selected = _sources(db, pid, f"automation_batch_{pid}")
    if st.button("Создать единое задание", disabled=not selected):
        task = batch.create(db, pid, selected)
        st.session_state[f"automation_batch_pick_{pid}"] = task["id"]
        st.rerun()
    rows = batch.list_tasks(db, pid)
    if not rows:
        st.info("Пакетных заданий пока нет.")
        return
    ident = st.selectbox("Задание", [row["id"] for row in rows], key=f"automation_batch_pick_{pid}")
    _download(batch.prompt(db, pid, ident), f"research-{ident}.txt", f"research_download_{ident}")
    st.dataframe(batch.get(db, pid, ident)["items"], hide_index=True)
    raw = _read_response("Ответ ChatGPT", f"automation_batch_result_{ident}")
    if raw:
        plan = batch.preview(db, pid, ident, raw)
        st.dataframe([{k: row[k] for k in ("job_id", "url", "action")} for row in plan], hide_index=True)
        if st.button("Импортировать проверенный ответ"):
            saved = batch.apply(db, pid, ident, raw)
            st.success(f"Сохранено новых исследований: {len(saved)}.")


def _brand(db, pid):
    with st.form(f"automation_brand_{pid}"):
        values = {key: st.text_area(label, value=value, height=75)
                  for key, value in brand.get(db, pid).items() for label in [brand.LABELS[key]]}
        if st.form_submit_button("Сохранить подтверждённый профиль"):
            brand.save(db, pid, values)
            st.success("Профиль сохранён.")


def _reviews(db, pid):
    _link(pid, "Реестр отзывов", "automation_reviews_registry")
    rows = reviews.queue(db, pid)
    if not rows:
        st.info("Добавьте отзывы через Optimizer.")
        return
    platform = st.selectbox("Площадка", ["", *sorted({row["platform"] for row in rows})],
                            format_func=lambda key: inputs.PLATFORMS.get(key, "Все площадки"))
    visible = {row["id"]: row for row in rows if not platform or row["platform"] == platform}
    st.dataframe([{"№": row["id"], "Площадка": inputs.PLATFORMS[row["platform"]], "Отзыв": row["body"],
                   "Возможный дубль": row["possible_duplicate"],
                   "Статус": reviews.STATES[(row["revision"] or {"state": "new"})["state"]]}
                  for row in visible.values()], hide_index=True)
    with st.expander("Ответ на отдельный отзыв"):
        rid = st.selectbox("Отзыв", list(visible))
        row, entries = visible[rid], reviews.history(db, pid, rid)
        st.text(f"Отображаемое имя: {row['author']}")
        st.text(row["body"])
        if entries:
            st.dataframe([{"Дата": item["created_at"], "Статус": reviews.STATES[item["state"]], "Текст": item["answer"]}
                          for item in entries], hide_index=True)
        revision = row["revision"] or {"id": None, "state": "new", "answer": ""}
        state = revision["state"]
        if state in {"approved", "handled"}:
            st.code(revision["answer"], language=None)
        if state != "handled":
            text = st.text_area("Черновик", value=revision["answer"] if state != "dismissed" else "",
                                key=f"automation_draft_{rid}_{revision['id']}")
            if st.button("Сохранить черновик"):
                reviews.revise(db, pid, rid, "draft", revision["id"], text)
                st.rerun()
        if state == "draft" and st.button("Утвердить сохранённый ответ"):
            reviews.revise(db, pid, rid, "approved", revision["id"])
            st.rerun()
        if state == "approved" and st.button("Отметить как обработанный вручную"):
            reviews.revise(db, pid, rid, "handled", revision["id"])
            st.rerun()
        if state in {"new", "draft"}:
            reason = st.text_input("Причина отклонения")
            if st.button("Отклонить", disabled=not reason.strip()):
                reviews.revise(db, pid, rid, "dismissed", revision["id"], reason)
                st.rerun()
    with st.expander("Пакет ответов для ChatGPT"):
        options = [rid for rid, row in visible.items() if not row["revision"] or row["revision"]["state"] == "draft"]
        selected = st.multiselect("Отзывы для задания", options)
        if st.button("Создать задание по отзывам", disabled=not selected):
            st.session_state[f"automation_review_pick_{pid}"] = reviews.create(db, pid, selected)
            st.rerun()
        tasks = {item["id"]: item for item in reviews.list_tasks(db, pid)}
        if tasks:
            ident = st.selectbox("Задание по отзывам", list(tasks), key=f"automation_review_pick_{pid}")
            _download(reviews.prompt(db, pid, ident), f"reviews-{ident}.txt", f"review_download_{ident}")
            if tasks[ident]["imported_at"]:
                st.info("Черновики импортированы. Утвердите ответы по одному.")
            elif raw := _read_response("JSON ответов", f"automation_review_output_{ident}"):
                plan = reviews.preview(db, pid, ident, raw)
                st.dataframe([{"Отзыв №": review_id, "Подготовленный ответ": answer}
                              for review_id, answer in plan.items()], hide_index=True)
                if st.button("Сохранить черновики"):
                    reviews.apply(db, pid, ident, raw)
                    st.rerun()


def _step_params(db, pid, run, name):
    if name == "sources":
        return {"source_ids": _sources(db, pid, f"workflow_sources_{run}")}
    if name == "scans":
        rows = {row["id"]: row["site_url"] for row in crawler.list_scans(db, pid)
                if row["status"] in {"completed", "partial"} and not row["excluded_from_analysis"]}
        own = st.selectbox("Снимок своего сайта", list(rows), format_func=lambda key: f"{key} · {rows[key]}", index=None)
        return {"own": own, "rivals": st.multiselect("Снимки конкурентов", [key for key in rows if key != own],
                                                    format_func=lambda key: f"{key} · {rows[key]}")}
    if name == "audit_ref":
        return {"audit_id": st.selectbox("Аудит", [row["id"] for row in intelligence.history(db, pid)], index=None)}
    if name == "package":
        return {"name": st.text_input("Название пакета")}
    if name == "connect":
        return {"operation_id": st.selectbox("Операция Connect", [row["id"] for row in connect.operations(db, pid)], index=None)}
    if name == "asset":
        assets = {row["id"]: row["original_name"] for row in media.assets(db, pid)}
        return {"asset_id": st.selectbox("Фотография", list(assets), format_func=assets.get, index=None),
                "preset": st.selectbox("Пресет", list(media.profiles(db, pid)))}
    if name == "reviews":
        return {"review_ids": st.multiselect("Отзывы", [row["id"] for row in reviews.queue(db, pid)
                    if not row["revision"] or row["revision"]["state"] == "draft"])}
    return {}


def _workflows(db, pid):
    labels = {"open": "В работе", "cancelled": "Приостановлен", "done": "Завершён"}
    kind = st.selectbox("Сценарий", list(workflows.WORKFLOWS), format_func=lambda key: workflows.WORKFLOWS[key][0])
    if st.button("Начать новый запуск"):
        st.session_state[f"automation_run_{pid}"] = workflows.create(db, pid, kind)
        st.rerun()
    runs = {row["id"]: row for row in workflows.list_runs(db, pid)}
    if not runs:
        st.info("Запусков пока нет.")
        return
    ident = st.selectbox("История запусков", list(runs), key=f"automation_run_{pid}",
                         format_func=lambda i: f"№{i} · {workflows.WORKFLOWS[runs[i]['kind']][0]} · {labels[runs[i]['state']]}")
    run = workflows.get(db, pid, ident)
    steps = run["steps"]
    st.progress(sum(row["state"] == "done" for row in steps) / len(steps))
    states = {"done": "Готово", "waiting": "Ожидает", "error": "Нужна проверка"}
    for row in steps:
        st.text(f"{workflows.LABELS[row['name']][0]} · {states[row['state']]}")
        if row["error"]:
            st.warning(row["error"])
        if row["result"] is not None:
            with st.expander(f"Результат: {workflows.LABELS[row['name']][0]}"):
                result = row["result"]
                st.dataframe([{"Показатель": key.replace("_", " ").capitalize(),
                               "Результат": value if isinstance(value, (str, int, float, bool)) else "Сохранено"}
                              for key, value in result.items()] if isinstance(result, dict) else
                             [{"Показатель": "Состояние", "Результат": "Этап завершён"}], hide_index=True)
    with st.expander("Журнал запуска"):
        st.dataframe(common.history(db, pid, "run", ident), hide_index=True)
    if run["state"] == "cancelled" and st.button("Продолжить с незавершённого шага"):
        workflows.resume(db, pid, ident)
        st.rerun()
    elif run["state"] == "open":
        name = next(row["name"] for row in steps if row["state"] != "done")
        label, module = workflows.LABELS[name]
        st.subheader(label)
        _link(pid, module, f"workflow_link_{ident}_{name}")
        params = _step_params(db, pid, ident, name)
        if st.button("Выполнить шаг"):
            workflows.advance(db, pid, ident, name, params)
            st.rerun()
        if st.button("Приостановить запуск"):
            workflows.cancel(db, pid, ident)
            st.rerun()


def render(db, pid, selected_section=None):
    section = (st.radio("Раздел Automation", SECTIONS, key=f"automation_{pid}")
               if selected_section is None else selected_section)
    st.title("Overview" if section == "Обзор" else "Automation")
    handlers = dict(zip(SECTIONS, (_summary, _workflows, _actions, _batch, _brand, _reviews)))
    try:
        handlers[section](db, pid)
    except (ValueError, RuntimeError, OSError) as error:
        st.error(str(error))
