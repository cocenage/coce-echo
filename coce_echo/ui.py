import logging
import sqlite3
from html import escape

import streamlit as st

from . import __version__, projects
from .projects import Project

MODULES = {
    "Discovery": "Поиск и реестр конкурентов.",
    "Crawler": "Сканирование сайтов.",
    "Semantic": "Семантическое ядро.",
    "Intelligence": "Анализ конкурентов и SEO-аудит.",
    "Media": "Оптимизация фотографий и метаданных.",
    "Optimizer": "Подготовка SEO-изменений.",
    "Connect": "Интеграция с вашими сайтами.",
    "Automation": "Рабочие сценарии и действия проекта.",
    "Watch": "Обнаружение изменений.",
}

WORKSPACES = {
    "Overview": ("Обзор", "Сценарии", "Очередь действий"),
    "Research": ("Discovery", "Crawler", "Пакетные исследования"),
    "Intelligence": ("Semantic", "Intelligence"),
    "Studio": ("Media", "Отзывы", "Optimizer", "Бренд"),
    "Management": ("Connect", "Watch", "Проекты"),
}
DEFAULT_SECTION = {area: sections[0] for area, sections in WORKSPACES.items()}
SECTION_WORKSPACE = {section: area for area, sections in WORKSPACES.items() for section in sections}


def _area_changed() -> None:
    area = st.session_state.workspace
    current = st.session_state.get("section")
    if current not in WORKSPACES[area]:
        st.session_state.section = DEFAULT_SECTION[area]
    _set_form()


def _section_changed() -> None:
    _set_form()


def navigate_to(section: str, project_id: int, subsection: str | None = None) -> None:
    """Keep the active project and open an existing screen from a related object."""
    area = SECTION_WORKSPACE[section]
    st.session_state.workspace = area
    st.session_state.section = section
    if subsection:
        key = {
            "Discovery": f"discovery_section_{project_id}",
            "Automation": f"automation_{project_id}",
            "Connect": f"connect_section_{project_id}",
            "Watch": f"watch_section_{project_id}",
            "Intelligence": f"int_section_{project_id}",
            "Optimizer": f"optimizer_section_{project_id}",
            "Semantic": f"semantic_section_{project_id}",
        }.get(section)
        if key:
            st.session_state[key] = subsection
    _set_form()


def _set_form(target: str | int | None = None) -> None:
    st.session_state.form_target = target
    for key in ("project_name", "project_city"):
        st.session_state.pop(key, None)


def _request_switch() -> None:
    st.session_state.switch_requested = True
    _set_form()


def _form(db: sqlite3.Connection, project: Project | None, logger: logging.Logger) -> None:
    st.subheader("Редактирование проекта" if project else "Новый проект")
    with st.form("project_form"):
        name = st.text_input("Название проекта", value=project.name if project else "", key="project_name")
        city = st.text_input("Город", value=project.city if project else "", key="project_city")
        with st.container(horizontal=True):
            save = st.form_submit_button("Сохранить", key="save", type="primary")
            st.form_submit_button("Отмена", key="cancel", on_click=_set_form)
    if save:
        try:
            if project:
                projects.update_project(db, project.id, name, city)
                logger.info("Обновлён проект id=%s", project.id)
            else:
                project_id = projects.create_project(db, name, city)
                logger.info("Создан проект id=%s", project_id)
        except ValueError as error:
            st.error(str(error))
            return
        st.session_state.form_target = None
        st.session_state.notice = "Изменения сохранены." if project else "Проект создан и выбран."
        st.rerun()


def _project_page(db: sqlite3.Connection, project: Project, logger: logging.Logger) -> None:
    st.title("Проекты")
    target = st.session_state.get("form_target")
    if target == "new" or target == project.id:
        _form(db, None if target == "new" else project, logger)
        return

    st.button("Создать проект", key="create", type="primary", on_click=_set_form, args=("new",))
    with st.container(border=True):
        st.caption("Активный проект")
        st.html(f"<h2>{escape(project.name)}</h2><p>Город · {escape(project.city)}</p>")
        st.button("Редактировать", key="edit", on_click=_set_form, args=(project.id,))


def render_workspace(db: sqlite3.Connection, logger: logging.Logger) -> None:
    if st.session_state.pop("switch_requested", False):
        selected_id = st.session_state.project_picker
        projects.switch_project(db, selected_id)
        logger.info("Выбран проект id=%s", selected_id)

    active_id = projects.active_project_id(db)
    by_id = {p.id: p for p in projects.list_projects(db)}
    project = by_id[active_id]
    if st.session_state.get("project_picker") != active_id:
        st.session_state.project_picker = active_id
        _set_form()

    previous_section = st.session_state.get("section")
    if st.session_state.get("workspace") not in WORKSPACES:
        st.session_state.workspace = SECTION_WORKSPACE.get(previous_section, "Overview")
    if previous_section not in WORKSPACES[st.session_state.workspace]:
        st.session_state.section = DEFAULT_SECTION[st.session_state.workspace]

    with st.sidebar:
        st.header("Coce Echo")
        st.caption(f"Версия {__version__}")
        st.selectbox(
            "Активный проект", list(by_id), key="project_picker",
            format_func=lambda i: f"{by_id[i].name} · {by_id[i].city} (№{i})",
            on_change=_request_switch,
        )
        st.divider()
        st.radio("Workspace", list(WORKSPACES), key="workspace", on_change=_area_changed)

    st.caption(f"{project.name} · {project.city}")
    section = st.radio("Раздел", WORKSPACES[st.session_state.workspace], horizontal=True,
                       key="section", on_change=_section_changed, label_visibility="collapsed")

    if notice := st.session_state.pop("notice", None):
        st.success(notice)
    if section == "Проекты":
        _project_page(db, project, logger)
    elif section == "Discovery":
        from .discovery.ui import render_discovery
        render_discovery(db, project.id)
    elif section == "Crawler":
        from .crawler.ui import render_crawler
        render_crawler(db, project.id, logger)
    elif section == "Semantic":
        from .semantic.ui import render_semantic

        render_semantic(db, project.id)
    elif section == "Intelligence":
        from .intelligence.ui import render_intelligence

        render_intelligence(db, project.id)
    elif section == "Media":
        try:
            from .media.ui import render_media
        except ImportError as error:
            st.error(f"Не удалось загрузить зависимости Image Engine ({error}). Запустите scripts/install.ps1.")
        else:
            render_media(db, project.id)
    elif section == "Optimizer":
        from .optimizer.ui import render_optimizer

        render_optimizer(db, project.id)
    elif section in {"Обзор", "Сценарии", "Очередь действий", "Пакетные исследования", "Бренд", "Отзывы"}:
        from .automation.ui import render

        automation_page = {"Пакетные исследования": "Пакетное исследование"}.get(section, section)
        render(db, project.id, selected_section=automation_page)
    elif section == "Connect":
        from .connect.ui import render_connect

        render_connect(db, project.id, logger)
    elif section == "Watch":
        from .watch.ui import render_watch

        render_watch(db, project.id)
    else:
        st.title(section)
        st.write(MODULES[section])
        st.info("Модуль запланирован для следующего этапа разработки.")
