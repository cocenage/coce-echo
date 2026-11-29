import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def create_logger(directory: Path) -> logging.Logger:
    directory.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        directory / "coce-echo.log", maxBytes=1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger = logging.Logger("coce_echo", level=logging.INFO)
    logger.addHandler(handler)
    return logger
