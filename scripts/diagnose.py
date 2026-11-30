"""Offline environment checks. Run from the repository with python -m scripts.diagnose."""
import importlib
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
MODULES = {"beautifulsoup4": "bs4", "pillow": "PIL.Image", "scikit-learn": "sklearn", "rapidfuzz": "rapidfuzz"}


def diagnose():
    errors = []
    print(f"Coce Echo | {platform.platform()} | Python {platform.python_version()} | {sys.executable}")
    if sys.version_info[:2] != (3, 12):
        errors.append("Требуется Python 3.12. Запустите диагностику через .venv проекта.")
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        name, required = line.split("==")
        try:
            installed = version(name)
            importlib.import_module(MODULES.get(name.lower(), name.lower()))
            if installed != required:
                raise ValueError(f"установлена {installed}, требуется {required}")
            print(f"OK {name} {installed}")
        except Exception as error:
            errors.append(f"{name}: {error}. Повторите установку через scripts/install.ps1.")

    directory = Path(os.environ.get("COCE_ECHO_DATA_DIR", ROOT / "data"))
    try:
        from coce_echo.database import open_database

        directory.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=directory, prefix="Проба SQLite ") as temporary:
            path = Path(temporary) / "База проверки.sqlite3"
            with open_database(path) as db:
                schema = db.execute("PRAGMA user_version").fetchone()[0]
            with open_database(path) as db:
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("Проверка целостности завершилась ошибкой.")
        print(f"OK SQLite {sqlite3.sqlite_version}, схема {schema}, запись и повторное открытие в {directory}")
    except Exception as error:
        errors.append(f"SQLite: {error}. Проверьте путь COCE_ECHO_DATA_DIR, свободное место и права записи.")
    try:
        tool = shutil.which(os.environ.get("COCE_ECHO_EXIFTOOL") or "exiftool")
        if not tool:
            raise FileNotFoundError("Исполняемый файл не найден")
        result = subprocess.run([tool, "-config", "", "-ver"], capture_output=True, text=True,
                                errors="replace", check=True, timeout=15)
        print(f"OK ExifTool {result.stdout.strip()} | {tool}")
    except (OSError, subprocess.SubprocessError) as error:
        errors.append(f"ExifTool: {error}. Проверьте комплект программы и COCE_ECHO_EXIFTOOL в README.")
    for error in errors:
        print("ОШИБКА", error)
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(diagnose())
