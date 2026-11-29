import logging
import os
import sqlite3
from pathlib import Path

import streamlit as st

from coce_echo.database import SchemaError, open_database
from coce_echo.logging_setup import create_logger
from coce_echo.ui import render_workspace

ROOT = Path(__file__).resolve().parent
get_logger = st.cache_resource(create_logger)


def main() -> None:
    st.set_page_config(page_title="Coce Echo", page_icon="◉", layout="centered")
    data = Path(os.environ.get("COCE_ECHO_DATA_DIR", ROOT / "data"))
    try:
        logger = get_logger(data / "logs")
    except OSError:
        logging.exception("Не удалось открыть журнал Coce Echo")
        st.error("Не удалось открыть журнал. Проверьте права записи в папку данных.")
        return

    try:
        with open_database(data / "coce-echo.sqlite3") as db:
            render_workspace(db, logger)
    except SchemaError as error:
        logger.exception("Несовместимая версия базы")
        st.error(str(error))
    except (sqlite3.Error, OSError):
        logger.exception("Ошибка доступа к данным")
        st.error("Не удалось открыть или сохранить данные. Проверьте папку данных и журнал logs/coce-echo.log.")


if __name__ == "__main__":
    main()
