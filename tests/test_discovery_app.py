from pathlib import Path

from streamlit.testing.v1 import AppTest

from coce_echo.database import open_database
from coce_echo.projects import create_project

APP = Path(__file__).resolve().parents[1] / "app.py"


def test_discovery_profile_and_navigation(tmp_path, monkeypatch):
    monkeypatch.setenv("COCE_ECHO_DATA_DIR", str(tmp_path))
    app = AppTest.from_file(str(APP)).run()
    app.radio(key="section").set_value("Discovery").run()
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
