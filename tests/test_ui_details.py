from coce_echo.ui_details import rows


def test_structured_details_render_as_readable_values():
    assert rows({"rating": {"value": 4.8, "reviews": None}, "services": ["Йога", "Бокс"],
                 "verified": True}) == [
        {"Поле": "Rating · Value", "Значение": "4.8"},
        {"Поле": "Rating · Reviews", "Значение": "Не указано"},
        {"Поле": "Services", "Значение": "Йога; Бокс"},
        {"Поле": "Verified", "Значение": "Да"},
    ]


def test_empty_structured_details_are_explicit():
    assert rows({}) == [{"Поле": "Сведения", "Значение": "Нет данных"}]
