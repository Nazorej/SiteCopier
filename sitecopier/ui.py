"""Главное окно программы: параметры копирования, журнал, запуск и остановка."""
import html
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback

from PyQt6.QtCore import QSettings, QStandardPaths, Qt, QT_VERSION_STR, QThread, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QDesktopServices, QKeySequence
from PyQt6.QtWidgets import (QApplication, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QGroupBox,
                             QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit,
                             QProgressBar, QPushButton, QScrollArea, QSpinBox, QTextEdit, QVBoxLayout, QWidget)

from . import __version__
from . import categories as cats
from .browser_window import BrowserWindow
from .crawler import DEFAULT_MAX_PAGES, STUB_DIR, Crawler, Options
from .engine import BrowserBridge, BrowserEngine
from .report import ERRORS_NAME, JOURNAL_NAME
from .theme import apply_dark_theme
from .widgets import CheckBox
from .urls import clean_input_url, host_of, short

DEFAULT_IGNORE = ", ".join(Options.__dataclass_fields__["ignore_params"].default)
LEVEL_COLORS = {"info": "#d6d8dd", "ok": "#3fb950", "warn": "#d29922", "error": "#e5534b", "skip": "#9aa0ad"}
CATEGORY_NOTES = {
    "audio": "mp3, wav, ogg, flac",
    "video": "mp4, avi, mov, mkv, webm",
    "image": "jpg, png, gif, webp, svg, ico",
    "document": "pdf, doc, docx, xls, xlsx, odt, txt, csv",
    "archive": "zip, rar, 7z, tar, gz, iso",
}
HELP_TEXT = """1. Укажите адреса страниц, с которых нужно начать копирование, — по одному в строке.
2. Выберите папку для копии или оставьте поле пустым: копия будет положена в папку «Загрузки/SiteCopier/имя сайта».
3. Отметьте, какие файлы сохранять не нужно, и нажмите «Начать копирование».

Программа открывает страницы встроенным браузером, сохраняет их на диск и переписывает ссылки так, чтобы копия открывалась без интернета. Страницы .php сохраняются как файлы .html. Ссылки переписываются по ходу работы, поэтому копию можно открывать, не дожидаясь окончания.

Одновременных загрузок по умолчанию три. Если сайт примет это за атаку и станет закрывать доступ, уменьшите число до одного или увеличьте паузу между запросами.

Адреса, которые не удалось загрузить, перечислены в файле «errors.txt» в папке копии, а полный отчёт о работе — в файле «journal.txt» там же.

Если сайт показывает проверку «я человек» или требует входа, откроется окно браузера. Пройдите проверку или войдите на сайт и нажмите в нём «Продолжить». Войти можно и заранее — через меню «Браузер».

Копия получится быстрее, если ограничить глубину переходов и число страниц.

Введённые адреса и параметры программа запоминает в файле settings.ini рядом с собой. Удаляется папка программы — удаляются и настройки."""


def browser_data_dir():
    """Папка с данными встроенного браузера (cookie и кэш) — вне папки программы."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    return os.path.join(base or os.path.expanduser("~"), "SiteCopier")


def default_copy_dir():
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    return os.path.join(base or os.path.expanduser("~"), "SiteCopier")


SETTINGS_FILE = "settings.ini"


def program_dir():
    """Папка программы — в ней лежит файл запуска SiteCopier.pyw."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def folder_is_writable(folder):
    """Можно ли создать файл в папке: в ней создаётся и сразу удаляется служебный файл."""
    try:
        descriptor, path = tempfile.mkstemp(dir=folder, prefix=".settings-")
    except OSError:
        return False
    os.close(descriptor)
    os.remove(path)
    return True


def settings_path():
    """Путь к файлу настроек — settings.ini рядом с программой.

    Если папку программы нельзя изменять (например, она лежит в «Program Files»), настройки
    сохраняются в папке данных пользователя, там же, где cookie и кэш браузера."""
    folder = program_dir()
    path = os.path.join(folder, SETTINGS_FILE)
    if os.path.exists(path) or folder_is_writable(folder):
        return path
    return os.path.join(browser_data_dir(), SETTINGS_FILE)


def open_settings():
    """Открывает файл настроек — settings.ini рядом с программой."""
    return QSettings(settings_path(), QSettings.Format.IniFormat)     # файл настроек, не реестр


def size_text(count):
    """Размер файла в удобных единицах."""
    value = float(count)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if value < 1024 or unit == "ТБ":
            return "%d %s" % (value, unit) if unit == "Б" else "%.1f %s" % (value, unit)
        value /= 1024
    return ""


class ManualCheck:
    """Ожидание пользователя: сайт не пускает программу, нужно пройти проверку в окне браузера."""

    def __init__(self, url):
        self.url = url
        self.done = threading.Event()
        self.approved = False


class CopyThread(QThread):
    """Копирование в отдельном потоке, чтобы окно продолжало отвечать."""
    logged = pyqtSignal(str, str)        # уровень сообщения, текст
    progressed = pyqtSignal(dict)        # счётчики копирования
    check_needed = pyqtSignal(object)    # ManualCheck: нужно участие пользователя
    completed = pyqtSignal(dict)         # итоги копирования

    def __init__(self, options, engine, parent=None):
        super().__init__(parent)
        self.bridge = BrowserBridge(engine)
        self.crawler = Crawler(options, self.bridge.fetch, log=self._log, progress=self.progressed.emit,
                               on_blocked=self._manual_check,
                               script_errors=getattr(engine, "script_messages", None))

    def run(self):
        try:
            summary = self.crawler.run()
        except Exception:
            self._log("error", "Сбой внутри программы:\n" + traceback.format_exc())
            summary = dict(self.crawler.summary(), crashed=True)
        self.completed.emit(summary)

    def stop(self):
        self.crawler.stop()

    def _log(self, level, message):
        self.logged.emit(level, message)

    def _manual_check(self, url):
        """Показывает окно браузера и ждёт, пока пользователь нажмёт «Продолжить» или «Остановить»."""
        check = ManualCheck(url)
        self.check_needed.emit(check)
        while not check.done.wait(0.25):
            if self.crawler.stop_event.is_set():
                return False
        return check.approved


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SiteCopier — копирование сайтов")
        self.setMinimumSize(720, 600)
        self.resize(900, 860)
        self.settings = open_settings()
        self.engine = None               # движок браузера, создаётся при первом запуске
        self.thread = None
        self.browser = None
        self.current_check = None
        self.last_copy = None            # (папка копии, путь к первой сохранённой странице)
        self.skip_checks = {}
        self._build_menu()
        self._build_ui()
        self._load_settings()
        self._set_running(False)
        if not self.settings.isWritable():
            self._log("warn", "Настройки не сохраняются: программа не может записать файл настроек в папку %s. "
                              "Проверьте права на эту папку." % os.path.dirname(self.settings.fileName()))

    # ------------------------------------------------------------------ построение окна

    def _build_menu(self):
        bar = self.menuBar()
        file_menu = bar.addMenu("Файл")
        self.start_action = QAction("Начать копирование", self)
        self.start_action.setShortcut("Ctrl+Return")
        self.start_action.triggered.connect(self.start_copy)
        file_menu.addAction(self.start_action)
        self.stop_action = QAction("Остановить", self)
        self.stop_action.triggered.connect(self.stop_copy)
        file_menu.addAction(self.stop_action)
        file_menu.addSeparator()
        file_menu.addAction("Открыть папку копии", self.open_folder)
        quit_action = QAction("Выход", self)
        quit_action.setShortcuts(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        browser_menu = bar.addMenu("Браузер")
        browser_menu.addAction("Открыть сайт в браузере программы…", self.open_in_browser)
        browser_menu.addAction("Удалить данные браузера (cookie и кэш)", self.clear_browser_data)

        help_menu = bar.addMenu("Справка")
        help_menu.addAction("Как пользоваться", self.show_help)
        help_menu.addAction("О программе", self.show_about)

    def _build_ui(self):
        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)
        self.settings_widgets = []

        # --- что копировать
        box = QGroupBox("Что копировать")
        layout = QVBoxLayout(box)
        layout.setSpacing(8)
        self.urls_edit = QPlainTextEdit()
        self.urls_edit.setPlaceholderText("Адреса страниц — по одному в строке, например:\n"
                                          "https://example.org/news.php\n"
                                          "https://example.org/topics.php?id=25")
        # поле адресов — от трёх до шести строк: при увеличении окна оно немного подрастает,
        # а остальная высота достаётся журналу
        lines = self.urls_edit.fontMetrics().lineSpacing()
        self.urls_edit.setMinimumHeight(lines * 3 + 18)
        self.urls_edit.setMaximumHeight(lines * 6 + 18)
        layout.addWidget(self.urls_edit)
        row = QHBoxLayout()
        row.addWidget(QLabel("Папка для копии:"))
        self.out_edit = QLineEdit()
        self.out_edit.setPlaceholderText("оставьте пустым — будет «Загрузки/SiteCopier/имя сайта»")
        self.browse_btn = QPushButton("Обзор…")
        self.browse_btn.clicked.connect(self.choose_folder)
        row.addWidget(self.out_edit, 1)
        row.addWidget(self.browse_btn)
        layout.addLayout(row)
        root.addWidget(box)
        self.settings_widgets.append(box)

        # --- параметры
        box = QGroupBox("Параметры")
        grid = QGridLayout(box)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        grid.addWidget(QLabel("Глубина переходов:"), 0, 0)
        self.depth_spin = QSpinBox()
        self.depth_spin.setRange(-1, 20)
        self.depth_spin.setSpecialValueText("без ограничения")
        self.depth_spin.setToolTip("Сколько переходов по ссылкам делать от стартовых страниц.\n"
                                   "0 — только указанные страницы, 1 — плюс страницы, на которые они ссылаются.")
        grid.addWidget(self.depth_spin, 0, 1)
        grid.addWidget(QLabel("Максимум страниц:"), 0, 2)
        self.max_pages_spin = QSpinBox()
        self.max_pages_spin.setRange(1, 1000000)
        self.max_pages_spin.setGroupSeparatorShown(True)
        self.max_pages_spin.setToolTip("Сколько страниц можно сохранить за одно копирование.\n"
                                       "Когда предел достигнут, остальные страницы не загружаются:\n"
                                       "ссылки на них ведут на страницы-заглушки, и журнал сообщает об этом.")
        grid.addWidget(self.max_pages_spin, 0, 3)
        grid.addWidget(QLabel("Пауза между запросами:"), 1, 0)
        self.delay_spin = QDoubleSpinBox()
        self.delay_spin.setRange(0.0, 60.0)
        self.delay_spin.setDecimals(1)
        self.delay_spin.setSingleStep(0.1)
        self.delay_spin.setSuffix(" с")
        grid.addWidget(self.delay_spin, 1, 1)
        grid.addWidget(QLabel("Одновременных загрузок:"), 1, 2)
        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(1, 8)
        self.threads_spin.setToolTip("Сколько адресов программа загружает в одно и то же время.\n"
                                     "Больше — быстрее, но сайт может принять это за атаку и закрыть доступ.\n"
                                     "Тогда уменьшите число или увеличьте паузу.")
        grid.addWidget(self.threads_spin, 1, 3)
        self.same_site_check = CheckBox("Только страницы этого сайта")
        self.same_site_check.setToolTip("Не переходить по ссылкам на другие сайты.")
        grid.addWidget(self.same_site_check, 2, 0, 1, 2)
        self.other_files_check = CheckBox("Файлы с других доменов")
        self.other_files_check.setToolTip("Стили, скрипты и картинки, которые сайт берёт с других доменов "
                                          "(например, со своего CDN).")
        grid.addWidget(self.other_files_check, 2, 2, 1, 2)
        self.php_check = CheckBox("Сохранять .php как .html")
        self.php_check.setToolTip("Страницы с адресами вида page.php?id=25 сохраняются как page_id_25.html "
                                  "и открываются без веб-сервера.")
        grid.addWidget(self.php_check, 3, 0, 1, 2)
        self.stubs_check = CheckBox("Страницы-заглушки")
        self.stubs_check.setToolTip("Ссылки на адреса, не попавшие в копию (не удалось загрузить, исключены,\n"
                                    "категория не сохраняется, превышен предел или глубина), ведут\n"
                                    "в копии на небольшие страницы: на каждой указаны причина и адрес в интернете.\n"
                                    "Страницы лежат в папке «_not-saved».")
        grid.addWidget(self.stubs_check, 3, 2, 1, 2)
        root.addWidget(box)
        self.settings_widgets.append(box)

        # --- файлы, которые не нужно сохранять
        box = QGroupBox("Не сохранять файлы")
        layout = QVBoxLayout(box)
        layout.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(18)
        for key, label in cats.CATEGORIES:
            check = CheckBox(label)
            check.setToolTip("Не сохранять файлы форматов %s и похожие." % CATEGORY_NOTES[key])
            self.skip_checks[key] = check
            row.addWidget(check)
        row.addStretch(1)
        layout.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Другие расширения:"))
        self.skip_ext_edit = QLineEdit()
        self.skip_ext_edit.setPlaceholderText("через запятую или пробел, например: flac, swf, epub")
        row.addWidget(self.skip_ext_edit, 1)
        layout.addLayout(row)
        root.addWidget(box)
        self.settings_widgets.append(box)

        # --- дополнительные параметры (свёрнуты)
        self.advanced_btn = QPushButton("Дополнительные параметры…")
        self.advanced_btn.setCheckable(True)
        self.advanced_btn.toggled.connect(self.show_advanced)
        root.addWidget(self.advanced_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.advanced = QWidget()
        adv = QVBoxLayout(self.advanced)
        adv.setContentsMargins(0, 0, 0, 0)
        adv.setSpacing(8)
        row = QHBoxLayout()
        row.addWidget(QLabel("Не учитывать параметры адреса:"))
        self.ignore_edit = QLineEdit()
        self.ignore_edit.setPlaceholderText(DEFAULT_IGNORE)
        self.ignore_edit.setToolTip("Страницы, различающиеся только этими параметрами, считаются одной и той же "
                                    "страницей. Можно писать шаблоны вида utm_*.")
        row.addWidget(self.ignore_edit, 1)
        adv.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Не переходить по ссылкам, содержащим:"))
        self.exclude_edit = QLineEdit()
        self.exclude_edit.setPlaceholderText("например: logout, /admin/, print=")
        row.addWidget(self.exclude_edit, 1)
        adv.addLayout(row)
        self.advanced.hide()
        root.addWidget(self.advanced)
        self.settings_widgets += [self.advanced_btn, self.advanced]

        # --- управление
        row = QHBoxLayout()
        self.start_btn = QPushButton("Начать копирование")
        self.start_btn.setProperty("accent", True)
        self.start_btn.setMinimumWidth(210)
        self.start_btn.clicked.connect(self.start_copy)
        self.stop_btn = QPushButton("Остановить")
        self.stop_btn.clicked.connect(self.stop_copy)
        self.open_folder_btn = QPushButton("Открыть папку")
        self.open_folder_btn.clicked.connect(self.open_folder)
        self.open_copy_btn = QPushButton("Открыть копию")
        self.open_copy_btn.clicked.connect(self.open_copy)
        for widget in (self.start_btn, self.stop_btn):
            row.addWidget(widget)
        row.addStretch(1)
        row.addWidget(self.open_folder_btn)
        row.addWidget(self.open_copy_btn)
        root.addLayout(row)

        # --- прогресс
        row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.stats_label = QLabel("")
        row.addWidget(self.progress_bar, 1)
        row.addWidget(self.stats_label)
        root.addLayout(row)

        # --- журнал
        box = QGroupBox("Журнал")
        layout = QVBoxLayout(box)
        layout.setSpacing(6)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(120)
        self.log_view.document().setMaximumBlockCount(4000)
        self.errors_btn = QPushButton("Список ошибок")
        self.errors_btn.setToolTip("Открыть файл «%s» из папки копии: в нём адреса, которые не удалось загрузить"
                                   % ERRORS_NAME)
        self.errors_btn.clicked.connect(lambda: self.open_errors())   # без лямбды Qt передал бы в слот лишний аргумент
        clear_btn = QPushButton("Очистить журнал")
        clear_btn.clicked.connect(self.log_view.clear)
        layout.addWidget(self.log_view, 1)
        line = QHBoxLayout()
        line.addWidget(self.errors_btn)
        line.addStretch(1)
        line.addWidget(clear_btn)
        layout.addLayout(line)
        root.addWidget(box, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(content)
        self.setCentralWidget(scroll)

    def show_advanced(self, opened):
        """Показывает или прячет дополнительные параметры."""
        self.advanced.setVisible(opened)
        self.advanced_btn.setText("Скрыть дополнительные параметры" if opened else "Дополнительные параметры…")

    # ------------------------------------------------------------------ настройки

    def _load_settings(self):
        s = self.settings
        urls = s.value("urls", "")
        if urls is None:
            urls = ""                                   # пустой список в старых настройках записан как @Invalid()
        elif not isinstance(urls, str):
            urls = "\n".join(urls)                      # список строк в старых настройках
        self.urls_edit.setPlainText(urls)
        self.out_edit.setText(s.value("out_dir", "", str))
        self.depth_spin.setValue(s.value("depth", -1, int))
        max_pages = s.value("max_pages", DEFAULT_MAX_PAGES, int)
        if max_pages == 3000 and s.value("settings_version", 0, int) < 4:
            max_pages = DEFAULT_MAX_PAGES                # предел 3000 задан версией до 1.0.4 и обрывал копию
            s.setValue("settings_version", 4)            # на большой части сайта
        self.max_pages_spin.setValue(max_pages)
        delay = s.value("delay", 0.1, float)
        if not s.contains("threads") and abs(delay - 0.5) < 1e-6:
            delay = 0.1                               # настройки оставлены версией до 1.0.2 со старой паузой
        self.delay_spin.setValue(delay)
        self.threads_spin.setValue(s.value("threads", 3, int))
        self.same_site_check.setChecked(s.value("same_site", True, bool))
        self.other_files_check.setChecked(s.value("other_files", True, bool))
        self.php_check.setChecked(s.value("php_as_html", True, bool))
        self.stubs_check.setChecked(s.value("stubs", True, bool))
        for key, check in self.skip_checks.items():
            check.setChecked(s.value("skip/" + key, False, bool))
        self.skip_ext_edit.setText(s.value("skip_ext", "", str))
        self.ignore_edit.setText(s.value("ignore_params", "", str))
        self.exclude_edit.setText(s.value("exclude", "", str))
        self.advanced_btn.setChecked(s.value("advanced", False, bool))
        geometry = s.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)

    def _save_settings(self):
        s = self.settings
        # одним текстом со строками: пустой список QSettings не сумел бы сохранить
        s.setValue("urls", "\n".join(line.strip() for line in self.urls_edit.toPlainText().splitlines()
                                     if line.strip()))
        s.setValue("out_dir", self.out_edit.text().strip())
        s.setValue("depth", self.depth_spin.value())
        s.setValue("max_pages", self.max_pages_spin.value())
        s.setValue("settings_version", 4)
        s.setValue("delay", self.delay_spin.value())
        s.setValue("threads", self.threads_spin.value())
        s.setValue("same_site", self.same_site_check.isChecked())
        s.setValue("other_files", self.other_files_check.isChecked())
        s.setValue("php_as_html", self.php_check.isChecked())
        s.setValue("stubs", self.stubs_check.isChecked())
        for key, check in self.skip_checks.items():
            s.setValue("skip/" + key, check.isChecked())
        s.setValue("skip_ext", self.skip_ext_edit.text().strip())
        s.setValue("ignore_params", self.ignore_edit.text().strip())
        s.setValue("exclude", self.exclude_edit.text().strip())
        s.setValue("advanced", self.advanced_btn.isChecked())
        s.setValue("geometry", self.saveGeometry())

    # ------------------------------------------------------------------ запуск и остановка

    def _split(self, text):
        return [part for part in re.split(r"[,\s;]+", text) if part]

    def _collect_options(self):
        """Читает форму и составляет параметры копирования; None — если форму нужно исправить."""
        urls, rejected = [], []
        for line in self.urls_edit.toPlainText().splitlines():
            url = clean_input_url(line)
            if not url:
                rejected.append(line.strip())
            elif url not in urls:
                urls.append(url)
        for line in rejected:
            self._log("warn", "Строка «%s» не похожа на адрес страницы и пропущена." % line)
        if not urls:
            QMessageBox.warning(self, "Нет адресов", "Укажите хотя бы один адрес страницы, с которой нужно начать.")
            return None
        folder = os.path.expanduser(self.out_edit.text().strip())
        if folder:
            out_dir = os.path.abspath(folder)
        else:
            out_dir = os.path.join(default_copy_dir(), host_of(urls[0]) or "site")
        ignore = self._split(self.ignore_edit.text()) or list(DEFAULT_IGNORE.split(", "))
        return Options(
            start_urls=urls,
            out_dir=out_dir,
            depth=self.depth_spin.value(),
            max_pages=self.max_pages_spin.value(),
            delay=self.delay_spin.value(),
            threads=self.threads_spin.value(),
            same_site_pages=self.same_site_check.isChecked(),
            other_host_files=self.other_files_check.isChecked(),
            php_as_html=self.php_check.isChecked(),
            stubs=self.stubs_check.isChecked(),
            skip=frozenset(key for key, check in self.skip_checks.items() if check.isChecked()),
            skip_ext=frozenset(ext.lstrip(".").lower() for ext in self._split(self.skip_ext_edit.text())),
            ignore_params=tuple(ignore),
            exclude=tuple(part.strip() for part in self.exclude_edit.text().split(",") if part.strip()),
        )

    def start_copy(self):
        if self.thread is not None:
            return
        options = self._collect_options()
        if options is None:
            return
        self._save_settings()
        self.log_view.clear()
        self.last_copy = None
        self._set_running(True)
        self.progress_bar.setRange(0, 0)
        self.stats_label.setText("Подготовка…")
        self._log("info", "Папка для копии: %s" % options.out_dir)
        self.thread = CopyThread(options, self._ensure_engine(), self)
        self.thread.logged.connect(self._log)
        self.thread.progressed.connect(self.on_progress)
        self.thread.check_needed.connect(self.on_check_needed)
        self.thread.completed.connect(self.on_completed)
        self.thread.finished.connect(self.on_thread_finished)
        self.thread.start()

    def stop_copy(self):
        if self.thread is not None and self.thread.isRunning():
            self._log("warn", "Остановка: ждём окончания текущего запроса…")
            self.stop_btn.setEnabled(False)
            self.stop_action.setEnabled(False)
            self.answer_check(False)
            self.thread.stop()

    def _set_running(self, running):
        for widget in self.settings_widgets:
            widget.setEnabled(not running)
        self.start_btn.setEnabled(not running)
        self.start_action.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.stop_action.setEnabled(running)

    def on_progress(self, stats):
        if "rewrite_total" in stats:
            self.progress_bar.setRange(0, max(stats["rewrite_total"], 1))
            self.progress_bar.setValue(stats["rewrite_done"])
            self.stats_label.setText("Ссылки переписаны: %d из %d файлов" % (stats["rewrite_done"],
                                                                           stats["rewrite_total"]))
            return
        parts = ["Страниц: %d" % stats["pages"], "Файлов: %d" % stats["files"]]
        if stats["skipped"]:
            parts.append("Пропущено: %d" % stats["skipped"])
        if stats["failed"]:
            parts.append("Ошибок: %d" % stats["failed"])
        if stats["queued"]:
            parts.append("В очереди: %d" % stats["queued"])
        self.progress_bar.setRange(0, 0)
        self.stats_label.setText("    ".join(parts))

    def on_completed(self, summary):
        self.current_check = None
        if self.browser is not None:
            self.browser.end_check()
        self._set_running(False)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(1)
        entry = os.path.join(summary["out_dir"], *summary["entry_page"].split("/")) if summary["entry_page"] else None
        self.last_copy = (summary["out_dir"], entry)
        self.stats_label.setText(self._stats_line(summary))
        lines = []
        if summary.get("crashed"):
            lines.append("Копирование прервано сбоем внутри программы. Подробности — в журнале.")
        elif summary["stopped"]:
            lines.append("Копирование остановлено. Сохранённое остаётся в папке копии.")
        else:
            lines.append("Копирование завершено.")
        lines.append("")
        lines.append("Сохранено страниц: %d" % summary["pages"])
        lines.append("Сохранено других файлов: %d" % summary["files"])
        if summary["skipped"]:
            lines.append("Пропущено файлов: %d (%s)" % (
                summary["skipped"],
                ", ".join("%s — %d" % (reason, count) for reason, count in sorted(
                    summary["skipped_by_reason"].items()))))
        if summary["failed"]:
            lines.append("Не удалось загрузить: %d. Список адресов — в файле «%s» в папке копии." % (
                summary["failed"], ERRORS_NAME))
        if summary.get("limited"):
            lines.append("Страниц не сохранено сверх предела (%d): %d. %sУвеличьте «Максимум страниц» "
                         "и запустите копирование заново."
                         % (summary["max_pages"], summary["limited"],
                            "Ссылки на них ведут на страницы-заглушки. "
                            if summary.get("stubs_enabled") else
                            "Ссылки на них остались адресами сайта. "))
        if summary.get("stubs"):
            lines.append("Страниц-заглушек для ссылок на несохранённые адреса: %d, в папке «%s»."
                         % (summary["stubs"], STUB_DIR))
        lines.append("Объём копии: %s" % size_text(summary["bytes"]))
        lines.append("")
        lines.append("Папка копии:")
        lines.append(summary["out_dir"])
        lines.append("Подробный отчёт о копировании — в файле «%s»." % JOURNAL_NAME)
        title = "Копирование прервано" if summary.get("crashed") else (
            "Копирование остановлено" if summary["stopped"] else "Копирование завершено")
        self._log("error" if summary.get("crashed") else "ok", title + " Страниц: %d, файлов: %d." % (
            summary["pages"], summary["files"]))
        box = QMessageBox(self)
        box.setWindowTitle("SiteCopier")
        box.setIcon(QMessageBox.Icon.Warning if summary.get("crashed") else QMessageBox.Icon.Information)
        box.setText(title)
        box.setInformativeText("\n".join(lines))
        open_button = box.addButton("Открыть папку копии", QMessageBox.ButtonRole.ActionRole)
        errors_button = None
        if summary["failed"]:
            errors_button = box.addButton("Открыть список ошибок", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if box.clickedButton() is open_button:
            self.open_folder()
        elif errors_button is not None and box.clickedButton() is errors_button:
            self.open_errors(summary["out_dir"])

    def open_errors(self, folder=None):
        """Открывает файл «errors.txt» в папке копии — в нём перечислены адреса, которые не удалось загрузить."""
        if folder is None:
            if self.last_copy is None:
                QMessageBox.information(self, "Копия ещё не создана", "Сначала выполните копирование.")
                return
            folder = self.last_copy[0]
        path = os.path.join(folder, ERRORS_NAME)
        if not os.path.isfile(path):
            QMessageBox.information(self, "Ошибок нет", "В папке копии нет файла «%s»: все адреса загружены." % ERRORS_NAME)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def on_thread_finished(self):
        if self.thread is not None:
            self.thread.deleteLater()
            self.thread = None

    def _stats_line(self, summary):
        parts = ["Страниц: %d" % summary["pages"], "Файлов: %d" % summary["files"]]
        if summary["skipped"]:
            parts.append("Пропущено: %d" % summary["skipped"])
        if summary["failed"]:
            parts.append("Ошибок: %d" % summary["failed"])
        return "    ".join(parts)

    # ------------------------------------------------------------------ проверка и браузер

    def _ensure_engine(self):
        if self.engine is None:
            self.engine = BrowserEngine(browser_data_dir(), self)
            self.engine.requested.connect(self.engine.handle_request)
            self.engine.cancelling.connect(self.engine.handle_cancel)
        return self.engine

    def _browser_window(self):
        if self.browser is None:
            engine = self._ensure_engine()
            self.browser = BrowserWindow(engine.profile, self, engine.note_console_message)
            self.browser.continued.connect(lambda: self.answer_check(True))
            self.browser.skip_requested.connect(self.skip_check)
            self.browser.stop_requested.connect(self.stop_copy)
        return self.browser

    def on_check_needed(self, check):
        """Сайт не пускает программу к странице: открываем окно браузера и ждём решения пользователя."""
        self.current_check = check
        self._log("warn", "Сайт не пускает программу к странице %s. В открывшемся окне браузера пройдите "
                          "проверку или войдите на сайт и нажмите «Продолжить» — либо пропустите страницу."
                  % short(check.url))
        self._browser_window().begin_check(check.url)

    def answer_check(self, approved):
        """Передаёт решение пользователя обходчику: True — проверка пройдена, False — страница пропускается."""
        check = self.current_check
        if check is not None and not check.done.is_set():
            check.approved = approved
            check.done.set()
            self.current_check = None
            if approved:
                self._log("info", "Повторяем запрос после проверки.")

    def skip_check(self):
        """Пользователь пропустил страницу, к которой сайт не пускает; остальные страницы копируются дальше."""
        check = self.current_check
        self.answer_check(False)
        if check is not None:
            self._log("warn", "Страница пропущена: %s" % short(check.url))

    def open_in_browser(self):
        if self.current_check is not None:
            self._browser_window().show()
            return
        url = ""
        for line in self.urls_edit.toPlainText().splitlines():
            url = clean_input_url(line)
            if url:
                break
        if not url:
            QMessageBox.warning(self, "Нет адреса", "Сначала укажите адрес сайта в поле «Что копировать».")
            return
        self._browser_window().open_page(url)
        self._log("info", "Сайт открыт в браузере программы. Если войти на сайт в этом окне, вход сохранится "
                          "и при копировании.")

    def clear_browser_data(self):
        if self.thread is not None:
            QMessageBox.warning(self, "Идёт копирование", "Дождитесь окончания копирования или остановите его.")
            return
        answer = QMessageBox.question(
            self, "Удалить данные браузера", "Удалить сохранённые cookie и кэш встроенного браузера? "
            "После этого вход на сайты придётся выполнить заново.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self.browser is not None:
            self.browser.shutdown()
            self.browser = None
        if self.engine is not None:
            self.engine.shutdown()
            self.engine = None
        shutil.rmtree(browser_data_dir(), ignore_errors=True)
        self._log("info", "Данные браузера удалены.")

    # ------------------------------------------------------------------ папка копии

    def choose_folder(self):
        start = os.path.expanduser(self.out_edit.text().strip()) or default_copy_dir()
        folder = QFileDialog.getExistingDirectory(self, "Папка для копии", start,
                                                  QFileDialog.Option.DontUseNativeDialog)
        if folder:
            self.out_edit.setText(folder)

    def open_folder(self):
        if self.last_copy is not None:
            folder = self.last_copy[0]
        else:
            urls = [clean_input_url(line) for line in self.urls_edit.toPlainText().splitlines()]
            urls = [url for url in urls if url]
            if not urls:
                QMessageBox.warning(self, "Нет адресов", "Укажите адрес сайта — папка копии называется по его имени.")
                return
            text = os.path.expanduser(self.out_edit.text().strip())
            folder = os.path.abspath(text) if text else os.path.join(default_copy_dir(), host_of(urls[0]) or "site")
        os.makedirs(folder, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def open_copy(self):
        if self.last_copy is None or self.last_copy[1] is None or not os.path.exists(self.last_copy[1]):
            QMessageBox.information(self, "Копия ещё не создана", "Сначала выполните копирование.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.last_copy[1]))

    # ------------------------------------------------------------------ журнал и справка

    def _log(self, level, message):
        color = LEVEL_COLORS.get(level, LEVEL_COLORS.get("info", "#d6d8dd"))
        stamp = "[%s] " % time.strftime("%H:%M:%S")
        self.log_view.append('<span style="color:%s">%s%s</span>' % (color, stamp, html.escape(message).replace("\n", "<br>")))

    def _show_box(self, title, text, icon=QMessageBox.Icon.Information):
        box = QMessageBox(self)
        box.setWindowTitle("SiteCopier")
        box.setIcon(icon)
        box.setText(title)
        box.setInformativeText(text)
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.exec()

    def show_help(self):
        self._show_box("Как пользоваться программой", HELP_TEXT)

    def show_about(self):
        try:
            from PyQt6.QtWebEngineCore import qWebEngineChromiumVersion, qWebEngineVersion
            engine = "Qt WebEngine %s, Chromium %s.\n" % (qWebEngineVersion(), qWebEngineChromiumVersion())
        except ImportError:
            engine = ""
        self._show_box("О программе", "SiteCopier %s\n\nПрограмма сохраняет копию сайта на диск: страницы, стили, "
                       "скрипты и другие файлы, на которые они ссылаются.\n\nQt %s. %s" % (
                           __version__, QT_VERSION_STR, engine.rstrip(". ")))

    # ------------------------------------------------------------------ закрытие окна

    def closeEvent(self, event):
        if self.thread is not None and self.thread.isRunning():
            answer = QMessageBox.question(
                self, "Копирование не закончено", "Остановить копирование и выйти?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.answer_check(False)
            self.thread.stop()
            self.thread.wait(20000)
        self._save_settings()
        if self.browser is not None:
            self.browser.shutdown()
            self.browser = None
        if self.engine is not None:
            self.engine.shutdown()
            self.engine = None
        event.accept()


def create_app(argv=None):
    """Приложение Qt, подготовленное для программы: тёмная тема и имя SiteCopier в заголовках.

    Имя организации программа не задаёт: иначе QSettings() без параметров стал бы хранить
    настройки в реесте Windows."""
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv if argv is None else argv)
    app.setApplicationDisplayName("SiteCopier")
    app.setStyle("Fusion")
    apply_dark_theme(app)
    return app


def show_errors_in_window(window):
    """Сообщает о неожиданной ошибке в окне и в журнале вместо того, чтобы молча закрыть программу.

    Без такого обработчика Qt завершает программу при первой же непойманной ошибке
    в обработчике кнопки или пункта меню, не показывая причины."""
    def report_error(exc_type, exc_value, exc_traceback):
        details = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback)).rstrip()
        if sys.stderr is not None:
            sys.stderr.write(details + "\n")                  # в консоль, если она есть
        window._log("error", "Действие не выполнено.\n" + details)
        QMessageBox.warning(window, "Действие не выполнено", "%s: %s\n\nПодробности — в журнале программы, "
                            "последняя запись." % (exc_type.__name__, exc_value))
    sys.excepthook = report_error


def main():
    """Запуск программы. Возвращает код завершения."""
    app = create_app()
    window = MainWindow()
    show_errors_in_window(window)
    window.show()
    return app.exec()
