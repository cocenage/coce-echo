AREA_BY_SECTION = {
    "Automation": "Overview",
    "Обзор": "Overview",
    "Сценарии": "Overview",
    "Очередь действий": "Overview",
    "Discovery": "Research",
    "Crawler": "Research",
    "Пакетные исследования": "Research",
    "Пакетное исследование": "Research",
    "Semantic": "Intelligence",
    "Intelligence": "Intelligence",
    "Media": "Studio",
    "Отзывы": "Studio",
    "Optimizer": "Studio",
    "Бренд": "Studio",
    "Connect": "Management",
    "Watch": "Management",
    "Проекты": "Management",
}


def navigate(app, section):
    workspace_section = {"Automation": "Обзор", "Пакетное исследование": "Пакетные исследования"}.get(section, section)
    area = AREA_BY_SECTION[workspace_section]
    if app.radio(key="workspace").value != area:
        app.radio(key="workspace").set_value(area).run()
    if app.radio(key="section").value != workspace_section:
        app.radio(key="section").set_value(workspace_section).run()
    return app
