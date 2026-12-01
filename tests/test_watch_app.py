from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "app.py"


def test_watch_empty_sections_render(tmp_path, monkeypatch):
    monkeypatch.setenv("COCE_ECHO_DATA_DIR", str(tmp_path))
    app = AppTest.from_file(str(APP)).run()
    from ui_navigation import navigate

    navigate(app, "Watch")
    assert not app.exception
    for section in ("Обзор", "Метрики", "Поисковая видимость", "Изменения конкурентов", "Хронология", "Мониторинг"):
        app.radio(key="watch_section_1").set_value(section).run()
        assert not app.exception
