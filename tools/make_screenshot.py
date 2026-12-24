#!/usr/bin/env python3
"""Снимки окон программы для README.md. Окна при этом на экране не появляются.

Программа в снимках работает с демонстрационным сайтом. Его обслуживает tests/imitation_site.py,
а адрес demo.example в окне программы направлен на этот сайт. Сайт и адреса в нём выдуманные;
настройки, данные браузера и папка копии на время съёмки лежат во временной папке.

Запуск:  python tools/make_screenshot.py                   → screenshot.png и screenshot_check.png
         python tools/make_screenshot.py --font Carlito    → другой шрифт интерфейса

screenshot.png        главное окно после копирования демонстрационного сайта
screenshot_check.png  окно браузера, которое открывается, когда сайт не пускает программу к странице
"""
import argparse
import os
import shutil
import sys
import tempfile
import time
from urllib.parse import urlsplit

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT)
sys.path.insert(0, os.path.join(PROJECT, "tests"))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")     # окна не показываются на экране
os.environ.setdefault("QT_SCALE_FACTOR", "2")             # снимки вдвое крупнее: чёткие на плотных экранах

DEMO_HOST = "demo.example"
START_URLS = ["http://%s/news.php" % DEMO_HOST, "http://%s/topics.php?issue=25" % DEMO_HOST]
NOT_SAVED = ("audio", "video", "archive")                  # что не сохранять в снимке
NO_LINKS_TO = "blocked, missing"                          # страницы с отказом и с ошибкой в копию не входят
CHECK_URL = "http://%s/blocked.php" % DEMO_HOST           # страница, к которой сайт не пускает без входа
CHECK_WINDOW_SIZE = (1000, 600)
LOG_LINES = 12                                           # сколько строк журнала видно в снимке

from imitation_site import ImitationSite  # noqa: E402
from PyQt6.QtCore import QPoint  # noqa: E402
from PyQt6.QtWebEngineCore import QWebEngineLoadingInfo, QWebEngineProfile  # noqa: E402,F401  (до QApplication)
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import sitecopier.ui as ui  # noqa: E402

LOAD_STARTED = QWebEngineLoadingInfo.LoadStatus.LoadStartedStatus


def point_demo_host_to_site(site):
    """Встроенный браузер открывает demo.example на локальном сайте-имитации."""
    port = urlsplit(site.url).port
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").strip()
    rule = '--host-resolver-rules="MAP %s 127.0.0.1:%d"' % (DEMO_HOST, port)   # правило — один аргумент
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (flags + " " + rule).strip()


def wait_until(condition, limit=180):
    """Обрабатывает события окон, пока условие не выполнится; False — время вышло."""
    deadline = time.time() + limit
    while not condition():
        QApplication.processEvents()
        if time.time() > deadline:
            return False
        time.sleep(0.01)
    for _ in range(5):                                   # события, накопившиеся к этому моменту
        QApplication.processEvents()
    return True


def pause(seconds):
    """Даёт окнам и странице время отрисоваться."""
    end = time.time() + seconds
    wait_until(lambda: time.time() >= end)


def main_window_shot(window, path):
    """Главное окно после копирования; текст ошибки или None, если снимок готов."""
    window.out_edit.clear()                                     # в снимке — папка по умолчанию
    scroll = window.centralWidget()                             # окно выше: всё видно без прокрутки,
    grown = scroll.verticalScrollBar().maximum()                # а в журнале видно LOG_LINES строк
    window.resize(window.width(), window.height() + grown)
    pause(0.2)
    lines = window.log_view.fontMetrics().lineSpacing()
    while window.log_view.height() < LOG_LINES * lines and grown < 2000:   # предел — на случай сбоя раскладки
        grown += lines
        window.resize(window.width(), window.height() + lines)
        pause(0.2)
    pixmap = window.grab()
    if not pixmap.save(path):
        return "Не удалось сохранить снимок: " + path
    log = window.log_view
    print("Снимок: %s, %d×%d, окно: %d×%d, журнал %d px, видно строки %d–%d из %d" % (
        os.path.relpath(path, PROJECT), pixmap.width(), pixmap.height(), window.width(), window.height(),
        log.height(), log.cursorForPosition(QPoint(0, 0)).blockNumber() + 1, log.document().blockCount(),
        log.document().blockCount()))
    return None


def check_window_shot(window, path):
    """Окно браузера для ручной проверки: сайт не пускает программу к странице; текст ошибки или None."""
    browser = window._browser_window()
    browser.resize(*CHECK_WINDOW_SIZE)
    statuses = []
    browser.page.loadingChanged.connect(lambda info: statuses.append(info.status()))
    window.on_check_needed(ui.ManualCheck(CHECK_URL))             # как при копировании: ждёт решения человека
    if not wait_until(lambda: any(status != LOAD_STARTED for status in statuses), limit=60):
        return "Страница в окне проверки не загрузилась: " + CHECK_URL
    pause(1.5)                                                    # страница должна успеть отрисоваться
    pixmap = browser.grab()                                       # снимок — пока окно открыто
    if not pixmap.save(path):
        return "Не удалось сохранить снимок: " + path
    print("Снимок: %s, %d×%d, окно проверки: %d×%d, адрес: %s" % (
        os.path.relpath(path, PROJECT), pixmap.width(), pixmap.height(), browser.width(), browser.height(),
        browser.address.text()))
    return None


def main():
    parser = argparse.ArgumentParser(description="Снимки окон программы для README.md")
    parser.add_argument("--font", help="шрифт интерфейса в снимках (например, Carlito)")
    parser.add_argument("-o", "--output", default=os.path.join(PROJECT, "screenshot.png"),
                        help="путь к снимку главного окна (снимок окна проверки ложится рядом)")
    parser.add_argument("-v", "--verbose", action="store_true", help="печатать журнал копирования")
    args = parser.parse_args()
    site = ImitationSite().start()
    point_demo_host_to_site(site)
    temp = tempfile.mkdtemp(prefix="sitecopier-screenshot-")
    window = None
    problem = None
    try:
        app = ui.create_app([os.path.basename(__file__)])   # Qt нужен хотя бы имя программы
        if args.font:
            font = app.font()
            font.setFamily(args.font)
            app.setFont(font)
        ui.settings_path = lambda: os.path.join(temp, "settings.ini")       # настройки снимков — во временной папке
        ui.browser_data_dir = lambda: os.path.join(temp, "browser")        # cookie и кэш — тоже

        QMessageBox.exec = lambda self: 0                                 # итоговое окно в снимки не входит

        window = ui.MainWindow()
        window.urls_edit.setPlainText("\n".join(START_URLS))
        window.out_edit.setText(os.path.join(temp, "copy"))
        for category in NOT_SAVED:
            window.skip_checks[category].setChecked(True)
        window.exclude_edit.setText(NO_LINKS_TO)
        window.advanced_btn.setChecked(True)
        window.show()

        window.start_copy()
        if window.thread is None:
            problem = "Копирование не началось: проверьте поля окна"
        else:
            if args.verbose:
                window.thread.logged.connect(lambda level, text: print("[%s] %s" % (level, text), flush=True))
            if not wait_until(lambda: window.thread is None):             # окно вернулось в исходное состояние
                problem = "Копирование не закончилось за отведённое время"
        print("Шрифт интерфейса: %s" % app.font().family())
        if problem is None:
            problem = main_window_shot(window, args.output)
        if problem is None:
            problem = check_window_shot(window, os.path.join(os.path.dirname(args.output), "screenshot_check.png"))
    finally:
        if window is not None:                   # остановить копирование, если оно ещё идёт
            window.stop_copy()
            wait_until(lambda: window.thread is None, limit=30)
            window.close()
        site.stop()
        shutil.rmtree(temp, ignore_errors=True)
    if problem:
        sys.exit(problem)


if __name__ == "__main__":
    main()
