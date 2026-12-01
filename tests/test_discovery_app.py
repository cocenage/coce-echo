from pathlib import Path

from streamlit.testing.v1 import AppTest

from coce_echo.database import open_database
from coce_echo.discovery import registry
from coce_echo.projects import create_project

APP = Path(__file__).resolve().parents[1] / "app.py"


def test_discovery_profile_and_navigation(tmp_path, monkeypatch):
    monkeypatch.setenv("COCE_ECHO_DATA_DIR", str(tmp_path))
    app = AppTest.from_file(str(APP)).run()
    from ui_navigation import navigate

    navigate(app, "Discovery")
    assert not app.exception
    assert app.text_input(key="profile_1_organization_name").value == "Fitnes Sfera"
    app.text_input(key="profile_1_region").input("ХМАО")
    app.text_area(key="profile_1_services").input("Йога\nБассейн")
    app.button[0].click().run()
    assert not app.exception and app.success
    app.radio(key="discovery_section_1").set_value("Поисковые запросы").run()
    app.button(key="generate_1").click().run()
    assert not app.exception
    assert app.dataframe
    for page in ["Конкуренты", "Интернет-источники", "Импорт и экспорт", "Журнал исследований"]:
        app.radio(key="discovery_section_1").set_value(page).run()
        assert not app.exception
    with open_database(tmp_path / "coce-echo.sqlite3") as db:
        second = create_project(db, "Второй", "Омск")
    app.run()
    assert app.radio(key=f"discovery_section_{second}").value == "Профиль исследования"
    assert app.text_input(key=f"profile_{second}_region").value == ""


def test_organization_opens_its_research_source(tmp_path, monkeypatch):
    monkeypatch.setenv("COCE_ECHO_DATA_DIR", str(tmp_path))
    with open_database(tmp_path / "coce-echo.sqlite3") as db:
        organization_id = registry.save_organization(db, 1, {
            "name": "Тестовая организация", "city": "Тюмень", "website": "https://example.org/",
        })
        source_id = next(row["id"] for row in registry.list_sources(db, 1)
                         if row["organization_id"] == organization_id)

    app = AppTest.from_file(str(APP), default_timeout=15).run()
    from ui_navigation import navigate

    navigate(app, "Discovery")
    app.radio(key="discovery_section_1").set_value("Конкуренты").run()
    app.selectbox(key="org_choice_1").select(organization_id).run()
    app.button(key=f"org_research_1_{organization_id}").click().run()

    assert not app.exception and not app.error
    assert app.radio(key="workspace").value == "Research"
    assert app.radio(key="section").value == "Discovery"
    assert app.radio(key="discovery_section_1").value == "Исследования источников"
    assert app.selectbox(key="research_source_1").value == source_id
