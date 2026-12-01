"""Compact, readable rendering for structured observations in Streamlit screens."""

import streamlit as st


def rows(value):
    result = []

    def add(item, path=""):
        if isinstance(item, dict):
            if not item:
                result.append({"Поле": path or "Сведения", "Значение": "Нет данных"})
            for key, child in item.items():
                label = str(key).replace("_", " ").capitalize()
                add(child, f"{path} · {label}" if path else label)
        elif isinstance(item, (list, tuple)):
            if not item:
                result.append({"Поле": path or "Сведения", "Значение": "Нет данных"})
            elif any(isinstance(child, (dict, list, tuple)) for child in item):
                for index, child in enumerate(item, 1):
                    add(child, f"{path} · {index}" if path else str(index))
            else:
                result.append({"Поле": path or "Сведения", "Значение": "; ".join(map(str, item))})
        elif item is None:
            result.append({"Поле": path or "Сведения", "Значение": "Не указано"})
        elif isinstance(item, bool):
            result.append({"Поле": path or "Сведения", "Значение": "Да" if item else "Нет"})
        else:
            result.append({"Поле": path or "Значение", "Значение": str(item)})

    add(value)
    return result


def show(value):
    details = rows(value)
    if details:
        st.dataframe(details, hide_index=True)
    else:
        st.info("Подробности не сохранены.")
