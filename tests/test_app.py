from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "app.py"
MODULES = ["Discovery", "Crawler", "Semantic", "Intelligence", "Media", "Optimizer", "Connect", "Watch"]


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("COCE_ECHO_DATA_DIR", str(tmp_path))
    return AppTest.from_file(str(APP)).run()


def test_project_workflow_in_ui(app):
    assert not app.exception
    first = app.selectbox(key="project_picker").value
    app.button(key="create").click().run()
    app.text_input(key="project_name").input("Проект два")
    app.text_input(key="project_city").input("Тюмень")
    app.button(key="save").click().run()
    assert not app.exception
    second = app.selectbox(key="project_picker").value
    assert first != second
    app.button(key="edit").click().run()
    app.text_input(key="project_name").input("Обновлённый проект")
    app.button(key="save").click().run()
    assert "Обновлённый проект" in app.selectbox(key="project_picker").options[1]
    app.selectbox(key="project_picker").select(first).run()
    reopened = AppTest.from_file(str(APP)).run()
    assert not reopened.exception
    assert reopened.selectbox(key="project_picker").value == first
    reopened.button(key="edit").click().run()
    assert reopened.text_input(key="project_name").value == "Fitnes Sfera"


def test_invalid_form_preserves_input_and_can_be_cancelled(app):
    app.button(key="create").click().run()
    app.text_input(key="project_city").input("Омск")
    app.button(key="save").click().run()
    assert app.error and not app.exception
    assert app.text_input(key="project_city").value == "Омск"
    app.button(key="cancel").click().run()
    assert not app.text_input
    assert len(app.selectbox(key="project_picker").options) == 1


def test_navigation_exposes_every_planned_module(app):
    for module in MODULES:
        app.radio(key="section").set_value(module).run()
        assert not app.exception
        assert app.title[0].value == module
        if module != "Discovery":
            assert app.info
    app.radio(key="section").set_value("Проекты").run()
    assert app.button(key="edit")


def test_unreadable_database_shows_message_and_logs_details(tmp_path, monkeypatch):
    (tmp_path / "coce-echo.sqlite3").write_bytes(b"invalid sqlite database")
    monkeypatch.setenv("COCE_ECHO_DATA_DIR", str(tmp_path))
    app = AppTest.from_file(str(APP)).run()
    assert app.error and not app.exception
    log = (tmp_path / "logs" / "coce-echo.log").read_text(encoding="utf-8")
    assert "DatabaseError" in log
