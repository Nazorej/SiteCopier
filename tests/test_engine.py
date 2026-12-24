"""Проверка движка браузера на локальной имитации сайта (без выхода в интернет).

Запуск:  python tests/test_engine.py

Нужен установленный PyQt6-WebEngine. Экран не обязателен: без дисплея
проверка запускается в невидимом режиме.
"""
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
import unittest
from unittest import mock
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from imitation_site import ImitationSite  # noqa: E402

from sitecopier import crawler as crawler_module  # noqa: E402
from sitecopier.crawler import Crawler, Options  # noqa: E402
from sitecopier.htmltools import PLACEHOLDER_IMAGE  # noqa: E402

try:
    from PyQt6.QtCore import QObject, Qt, QTimer, QUrl, pyqtSignal
    from PyQt6.QtNetwork import QNetworkCookie
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile  # noqa: F401  (нужен до создания QApplication)
    from PyQt6.QtWidgets import QApplication
    from sitecopier.engine import BrowserBridge, BrowserEngine
except ImportError as error:
    raise unittest.SkipTest("PyQt6-WebEngine недоступен: %s" % error)


REPORT_FILES = ("journal.txt", "errors.txt")     # файлы отчёта программы, а не сайта


def names(folder):
    found = []
    for root, _dirs, files in os.walk(folder):
        for name in files:
            if name not in REPORT_FILES:
                found.append(os.path.relpath(os.path.join(root, name), folder).replace(os.sep, "/"))
    return sorted(found)


def read(folder, name):
    with open(os.path.join(folder, *name.split("/")), encoding="utf-8") as handle:
        return handle.read()


class ConsoleOutput:
    """Подменяет поток ошибок процесса (туда Qt печатает сообщения скриптов), чтобы проверить его содержимое."""

    def __init__(self):
        self.text = ""

    def __enter__(self):
        self._saved = os.dup(2)
        self._read, self._write = os.pipe()
        os.dup2(self._write, 2)
        return self

    def __exit__(self, *_args):
        os.dup2(self._saved, 2)
        os.close(self._write)
        chunks = []
        while True:
            chunk = os.read(self._read, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        os.close(self._read)
        os.close(self._saved)
        self.text = b"".join(chunks).decode("utf-8", "replace")


class Helper(QObject):
    """Сигналы, по которым поток обходчика просит главный поток что-то сделать."""
    quit_now = pyqtSignal()
    set_cookie = pyqtSignal()


FULL_COPY = [
    "_not-saved/blocked.php.html", "_not-saved/missing.php.html",   # страницы-заглушки
    "article_article_id_3262_issue_section_1.html", "audio/song.mp3", "challenge.html",
    "dir/index.html", "docs/readme.pdf", "download_id_7.zip", "getimage_id_3.png", "images/bg.png",
    "images/logo.png", "images/poster.jpg", "js/app.js", "localhost/images/logo.png",
    "manual.pdf", "new.html", "news.html", "print.css", "style.css",
    "topic_issue_25_section_1.html", "topics_issue_25.html", "video/clip.mp4",
    "works/tom2.html", "works/tom2_p_106.html", "works/tom2_p_93.html",
]


class EngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication(sys.argv)
        cls.site = ImitationSite().start()
        cls.engine_dir = tempfile.mkdtemp(prefix="sitecopier-engine-")
        cls.engine = BrowserEngine(cls.engine_dir)
        cls.engine.requested.connect(cls.engine.handle_request)
        cls.engine.cancelling.connect(cls.engine.handle_cancel)
        cls.helper = Helper()
        cls.helper.quit_now.connect(cls.app.quit)
        cls.cookie_set = threading.Event()
        cls.helper.set_cookie.connect(cls._add_cookie)
        cls.port = urlsplit(cls.site.url).port

    @classmethod
    def _add_cookie(cls):
        # так «проходит проверку» пользователь: cookie попадает в общий профиль браузера
        cls.engine.profile.cookieStore().setCookie(QNetworkCookie(b"human", b"1"), QUrl(cls.site.url))
        cls.cookie_set.set()

    @classmethod
    def tearDownClass(cls):
        cls.engine.shutdown()
        cls.site.stop()
        shutil.rmtree(cls.engine_dir, ignore_errors=True)

    def setUp(self):
        self.folders = []

    def tearDown(self):
        for folder in self.folders:
            shutil.rmtree(folder, ignore_errors=True)

    def folder(self):
        path = tempfile.mkdtemp(prefix="sitecopier-engine-test-")
        self.folders.append(path)
        return path

    def copy(self, start, on_blocked=None, stop_timer=None, **options):
        """Копирует имитацию сайта настоящим движком; возвращает (итоги, папка копии)."""
        options.setdefault("delay", 0.1)
        out_dir = self.folder()
        crawler = Crawler(Options(start_urls=[self.site.url + start], out_dir=out_dir, **options),
                          BrowserBridge(self.engine).fetch, on_blocked=on_blocked,
                          script_errors=self.engine.script_messages)
        result = {}

        def worker():
            try:
                result["summary"] = crawler.run()
            except Exception:
                result["error"] = traceback.format_exc()
            self.helper.quit_now.emit()

        threading.Thread(target=worker, daemon=True).start()
        if stop_timer is not None:                 # остановить через заданное число миллисекунд
            QTimer.singleShot(stop_timer, crawler.stop)
        QTimer.singleShot(240000, self.app.quit)   # страховка от зависания
        self.app.exec()
        self.assertNotIn("error", result, result.get("error"))
        return result["summary"], out_dir

    def open_in_browser(self, path, script=""):
        """Открывает файл копии в браузерном движке (после загрузки выполняет на странице script,
        если он задан) и возвращает (путь открытого в итоге файла, текст страницы)."""
        page = QWebEnginePage(self.engine.profile, None)
        result = {}
        loaded = []

        def finish(html):
            result["html"] = html
            result["path"] = page.url().toLocalFile()
            self.helper.quit_now.emit()

        def on_loaded(ok):
            loaded.append(ok)
            if not ok:
                finish("")
            elif script and len(loaded) == 1:
                page.runJavaScript(script)                        # переход по ссылке — вторая загрузка
            else:
                page.toHtml(finish)

        page.loadFinished.connect(on_loaded)
        QTimer.singleShot(30000, self.app.quit)                   # страховка от зависания
        page.load(QUrl.fromLocalFile(path))
        self.app.exec()
        page.deleteLater()
        return result

    def test_full_copy(self):
        summary, folder = self.copy("/news.php#Menu")
        self.assertEqual(names(folder), FULL_COPY)
        self.assertEqual(summary["entry_page"], "news.html")
        self.assertEqual(summary["failed"], 2)                 # 404 и 403
        archive = read(folder, "news.html")
        self.assertIn('href="topics_issue_25.html#Menu"', archive)   # .php с параметром и якорем
        self.assertIn('href="article_article_id_3262_issue_section_1.html"',
                      read(folder, "topic_issue_25_section_1.html"))
        self.assertIn('href="new.html"', archive)              # переход сервера /old.php -> /new.php
        self.assertIn('href="dir/index.html"', archive)        # переход /dir -> /dir/
        self.assertIn('href="download_id_7.zip"', archive)     # тип файла стал известен после загрузки
        self.assertIn('href="manual.pdf"', archive)
        self.assertIn('src="images/logo.png"', archive)
        self.assertIn('src="getimage_id_3.png"', archive)      # картинка по адресу .php
        self.assertIn('src="localhost/images/logo.png"', archive)   # файл другого домена
        self.assertIn('poster="images/poster.jpg"', archive)
        self.assertIn('src="audio/song.mp3"', archive)
        self.assertIn("http://localhost:%d/other.php" % self.port, archive)   # другой сайт — адрес в интернете
        self.assertIn("<h1>Проверка пройдена</h1>", read(folder, "challenge.html"))
        self.assertRegex(archive, r"<meta charset=[\"']utf-8[\"']")
        self.assertIn('url("images/bg.png")', read(folder, "style.css"))
        self.assertIn('href="../news.html#Menu"', read(folder, "dir/index.html"))   # ссылка внутри скрипта страницы
        self.assertGreater(summary["bytes"], 0)

    def test_javascript_check_is_passed_automatically(self):
        self.engine.profile.cookieStore().deleteAllCookies()   # чтобы проверка сработала заново
        end = time.monotonic() + 0.5
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.02)
        summary, folder = self.copy("/challenge.php")
        self.assertIn("challenge.html", names(folder))
        self.assertIn("<h1>Проверка пройдена</h1>", read(folder, "challenge.html"))

    def test_skipped_categories_are_not_saved(self):
        summary, folder = self.copy("/news.php", skip=frozenset(["audio", "video", "document", "archive", "image"]))
        self.assertEqual(names(folder), [
            "_not-saved/audio/song.mp3.html", "_not-saved/blocked.php.html", "_not-saved/docs/readme.pdf.html",
            "_not-saved/download.php_id_7.html", "_not-saved/manual.pdf.html", "_not-saved/missing.php.html",
            "article_article_id_3262_issue_section_1.html", "challenge.html", "dir/index.html",
            "js/app.js", "new.html", "news.html", "print.css", "style.css",
            "topic_issue_25_section_1.html", "topics_issue_25.html",
            "works/tom2.html", "works/tom2_p_106.html", "works/tom2_p_93.html",
        ])
        self.assertEqual(summary["skipped"], 10)
        archive = read(folder, "news.html")
        self.assertIn(PLACEHOLDER_IMAGE, archive)               # вставленные картинки заменены заглушкой
        self.assertNotIn("poster=", archive)
        self.assertIn('href="_not-saved/download.php_id_7.html"', archive)   # не сохранено — страница-заглушка
        stub = read(folder, "_not-saved/download.php_id_7.html")
        self.assertIn("категории «Архивы»", stub)
        self.assertIn('href="http://127.0.0.1:%d/download.php?id=7"' % self.port, stub)

    def test_stub_page_opens_in_browser(self):
        """Ссылка копии на несохранённую страницу ведёт на страницу-заглушку, и браузер её открывает."""
        _summary, folder = self.copy("/news.php")
        seen = self.open_in_browser(os.path.join(folder, "news.html"),
                                    "document.querySelector('a[href$=\"missing.php.html\"]').click()")
        self.assertEqual(seen["path"], os.path.join(folder, "_not-saved", "missing.php.html"))
        self.assertIn("<h1>Эта ссылка не входит в копию сайта</h1>", seen["html"])
        self.assertIn('href="http://127.0.0.1:%d/missing.php"' % self.port, seen["html"])
        self.assertIn("HTTP 404", seen["html"])

    def test_manual_check_lets_copy_continue(self):
        answers = []

        def approve(url):
            self.cookie_set.clear()
            self.helper.set_cookie.emit()                       # «пользователь прошёл проверку»
            self.assertTrue(self.cookie_set.wait(10), "cookie не установился")
            answers.append(url)
            return True

        summary, folder = self.copy("/gate.php", on_blocked=approve)
        self.assertEqual(answers, [self.site.url + "/gate.php"])
        self.assertEqual(names(folder), ["gate.html", "images/bg.png", "js/app.js", "print.css", "style.css"])
        self.assertIn("<h1>Доступ открыт</h1>", read(folder, "gate.html"))

    def test_blocked_page_is_not_saved(self):
        summary, folder = self.copy("/blocked.php", on_blocked=lambda url: False)
        self.assertEqual((summary["pages"], summary["failed"]), (0, 1))
        self.assertEqual(names(folder), [])

    def test_stop_during_page_load(self):
        summary, folder = self.copy("/news.php", stop_timer=300)
        self.assertTrue(summary["stopped"])
        self.assertTrue(os.path.isdir(folder))

    def test_several_threads_copy_the_same_files(self):
        """Три потока одновременно открывают страницы и скачивают файлы — копия та же, что по одному."""
        summary, folder = self.copy("/news.php#Menu", threads=3, delay=0)
        self.assertEqual(names(folder), FULL_COPY)
        self.assertEqual((summary["pages"], summary["failed"], summary["queued"]), (10, 2, 0))
        self.assertLess(len(self.engine.slots), 4, "страниц браузера больше, чем потоков")
        summary_one, folder_one = self.copy("/news.php#Menu", threads=1, delay=0)
        for name in FULL_COPY:
            if name.endswith((".html", ".css")):
                self.assertEqual(read(folder, name), read(folder_one, name), name)

    def test_script_errors_go_to_the_journal_not_to_the_console(self):
        """Ошибки в скриптах сайта — не ошибки программы: в консоль их не печатают, а пишут в журнал."""
        with ConsoleOutput() as console:
            summary, folder = self.copy("/news.php", threads=2)
        self.assertNotIn("js:", console.text, "сообщения скриптов напечатаны в консоль")
        self.assertNotIn("Uncaught", console.text)
        self.assertEqual(summary["failed"], 2)                      # ошибка в скрипте не считается ошибкой копирования
        journal = read(folder, "journal.txt")
        self.assertIn("Ошибки в скриптах самого сайта", journal)
        self.assertIn("Uncaught ReferenceError: openSideMenu is not defined", journal)   # вызов несуществующей функции
        self.assertIn("в скрипте http://127.0.0.1:%d/js/app.js" % self.port, journal)
        counted = re.search(r"всего (\d+) раз", journal)
        self.assertIsNotNone(counted, journal)                     # одна ошибка — одна строка с общим числом
        self.assertGreaterEqual(int(counted.group(1)), 10)         # ошибка есть на каждой из десяти страниц
        self.assertNotIn("Mixed Content", journal)                   # предупреждения браузера — не ошибки скриптов
        self.assertNotIn("compute-pressure", journal)
        self.assertNotIn("openSideMenu", read(folder, "errors.txt"))

    def test_typo_in_address_and_missing_file(self):
        """Адрес картинки, записанный с лишними кавычками (src=\"/…\"), ведёт на сохранённый файл;
        файл, которого сайт не отдал, получает в «errors.txt» код ответа, а не общее «не завершилась»."""
        summary, folder = self.copy("/typo.php")
        self.assertEqual(names(folder), [
            "images/bg.png", "images/logo.png", "js/app.js", "print.css", "style.css", "typo.html",
        ])
        page_text = read(folder, "typo.html")
        self.assertIn("src=\"images/logo.png\"", page_text)         # кавычки в адресе отброшены, картинка найдена
        self.assertNotIn('\\"', page_text)
        self.assertEqual(summary["failed"], 2)                      # отсутствующая картинка встречается два раза
        errors = read(folder, "errors.txt")
        self.assertIn("HTTP 404", errors)
        self.assertIn("/images/missing.png", errors)
        self.assertIn("доступ ограничен (HTTP 403)", errors)        # файл сайт не отдаёт
        self.assertIn("/images/private.png", errors)
        self.assertNotIn("не завершилась", errors)
        self.assertIn("http://127.0.0.1:%d/images/missing.png" % self.port, page_text)   # адрес остался адресом сайта

    def test_file_that_stops_arriving_is_abandoned(self):
        """Файл, данные которого перестали приходить, не ждут бесконечно."""
        saved = self.engine.STALL_MS
        self.engine.STALL_MS = 1500
        try:
            # в программе ожидание длится дольше минуты и потому не повторяется; здесь то же правило
            with mock.patch.object(crawler_module, "FAST_FAILURE_SECONDS", 0.01):
                began = time.monotonic()
                summary, folder = self.copy("/slow.php", threads=1, delay=0)
                elapsed = time.monotonic() - began
        finally:
            self.engine.STALL_MS = saved
        self.assertLess(elapsed, 3.5, "замолчавший файл ждали дольше положенного")
        self.assertEqual((summary["pages"], summary["files"], summary["failed"]), (0, 0, 1))
        self.assertEqual(names(folder), [])
        self.assertIn("Превышено время ожидания\n", read(folder, "errors.txt"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
