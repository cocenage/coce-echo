"""Run one scan in a child process, independent of Streamlit reruns."""

import logging
import subprocess
import sys
from pathlib import Path
from threading import Thread

from coce_echo.database import open_database

from . import storage

SETTINGS = {
    "DOWNLOAD_HANDLERS": {
        "http": "coce_echo.crawler.transport.PublicHttpHandler",
        "https": "coce_echo.crawler.transport.PublicHttpHandler",
        "ftp": None, "file": None, "data": None, "s3": None,
    },
    "CONCURRENT_REQUESTS": 1,
    "REDIRECT_ENABLED": False,
    "METAREFRESH_ENABLED": False,
    "RETRY_ENABLED": False,
    "COOKIES_ENABLED": False,
    "HTTPPROXY_ENABLED": False,
    "COMPRESSION_ENABLED": False,
    "ROBOTSTXT_OBEY": False,  # The spider checks robots before each page and redirect.
    "HTTPERROR_ALLOW_ALL": True,
    "TELNETCONSOLE_ENABLED": False,
    "REMOTE_CONTROL_ENABLED": False,
    "LOG_LEVEL": "WARNING",
}
logger = logging.getLogger(__name__)


def run(path, project_id, scan_id):
    from scrapy import signals
    from scrapy.crawler import AsyncCrawlerProcess

    from .spider import SiteSpider

    with open_database(path) as db:
        if not storage.begin_scan(db, project_id, scan_id):
            return
        scan = storage.get_scan(db, project_id, scan_id)
        try:
            process = AsyncCrawlerProcess(SETTINGS)
            crawler = process.create_crawler(SiteSpider)

            def on_error(failure, spider):
                spider.failures += 1
                spider._note(f"Ошибка обработки страницы: {failure.getErrorMessage()}")

            crawler.signals.connect(on_error, signal=signals.spider_error, weak=False)
            process.crawl(crawler, db=db, project_id=project_id, scan=scan)
            process.start(install_signal_handlers=False)
        except Exception:
            logger.exception("Crawler failed: scan=%s", scan_id)
        finally:
            _finish_unexpected(db, project_id, scan_id)


def _finish_unexpected(db, project_id, scan_id):
    scan = storage.get_scan(db, project_id, scan_id)
    if scan and scan["status"] in ("queued", "running"):
        status = "partial" if storage.list_pages(db, project_id, scan_id) else "failed"
        storage.finish_scan(db, project_id, scan_id, status, [
            *scan["notes"], "Процесс сканирования завершился до окончания обхода.",
        ])


def _supervise(path, project_id, scan_id, logger):
    try:
        result = subprocess.run(
            [sys.executable, "-m", "coce_echo.crawler.worker", str(path), str(project_id), str(scan_id)],
            cwd=Path(__file__).resolve().parents[2], stdin=subprocess.DEVNULL,
            capture_output=True, encoding="utf-8", errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if result.returncode or result.stderr:
            logger.warning("Crawler scan=%s exit=%s: %s", scan_id, result.returncode, result.stderr[-6000:])
    except OSError:
        logger.exception("Could not start crawler scan=%s", scan_id)
    with open_database(path) as db:
        _finish_unexpected(db, project_id, scan_id)


def launch(path, project_id, scan_id, logger):
    Thread(target=_supervise, args=(path, project_id, scan_id, logger), daemon=True).start()


if __name__ == "__main__":
    run(Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]))
