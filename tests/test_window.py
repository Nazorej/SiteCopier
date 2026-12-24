"""Проверка главного окна: кнопки и пункты меню, диалоги, сообщение о неожиданной ошибке
и копирование, запущенное из окна.

Запуск:  python tests/test_window.py

Нужен установленный PyQt6-WebEngine. Окна сообщений и диалог выбора папки в этих проверках
подменены: они не открываются, а запоминают, с чем их вызвали. Открывать папки и страницы
в системе программа тоже не делает. Исключение — одна проверка кнопки «Обзор…»: в ней настоящий
диалог выбора папки открывается, в него автоматически вводится путь, и он закрывается.
На Linux без экрана всё происходит в невидимом режиме, иначе окна на мгновение появляются.
"""
import atexit
import os
import shutil
import sys
import tempfile
import time
import traceback
import unittest

if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")         # без экрана окно не показывается
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from imitation_site import ImitationSite  # noqa: E402

from sitecopier import __version__  # noqa: E402

try:
    from PyQt6.QtCore import QEvent, QSettings, QTimer, Qt
    from PyQt6.QtGui import QDesktopServices, QKeyEvent
    from PyQt6.QtWebEngineCore import QWebEngineProfile  # noqa: F401  (нужен до создания QApplication)
    from PyQt6.QtWidgets import QApplication, QFileDialog, QLineEdit, QMessageBox, QPushButton
    import sitecopier.ui as ui
except ImportError as error:
    raise unittest.SkipTest("PyQt6-WebEngine недоступен: %s" % error)

WORK = tempfile.mkdtemp(prefix="sitecopier-window-")
WINDOWS = []                                    # все окна, созданные проверками: в конце работы сбрасываем их настройки


def remove_work_folder():
    """Убирает временную папку после проверок.

    Сначала настройки сбрасываются на диск: иначе Qt дописывает файл настроек уже после удаления,
    и папка появляется снова."""
    for window in WINDOWS:
        window.settings.sync()
    shutil.rmtree(WORK, True)


atexit.register(remove_work_folder)
os.makedirs(os.path.join(WORK, "program"), exist_ok=True)          # папка программы существует, как и у пользователя
ui.program_dir = lambda: os.path.join(WORK, "program")              # настройки — в папке программы
ui.browser_data_dir = lambda: os.path.join(WORK, "browser")           # cookie и кэш — тоже
ui.default_copy_dir = lambda: os.path.join(WORK, "copies")            # и папка копии по умолчанию
APP = ui.create_app([os.path.basename(__file__)])
REAL_FOLDER_DIALOG = QFileDialog.getExistingDirectory              # настоящий диалог нужен одной проверке ниже


def saved_settings():
    """Файл настроек, в который окно записывает параметры."""
    return QSettings(ui.settings_path(), QSettings.Format.IniFormat)


MENU = ("Начать копирование", "Остановить", "Открыть папку копии", "Выход",         # пункты меню по порядку
        "Открыть сайт в браузере программы…", "Удалить данные браузера (cookie и кэш)", "Как пользоваться", "О программе")


def press_enter(field):
    """Нажатие Enter в поле ввода, как если бы его нажал пользователь."""
    key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(field, key)


def wait_until(condition, limit=180.0, each=None):
    """Прокручивает цикл событий, пока условие не выполнится; False — время вышло."""
    end = time.monotonic() + limit
    while not condition():
        if each is not None:
            each()
        APP.processEvents()
        if time.monotonic() > end:
            return False
        time.sleep(0.02)
    APP.processEvents()
    return True


class WindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = ImitationSite().start()

    @classmethod
    def tearDownClass(cls):
        cls.site.stop()

    def setUp(self):
        self.dialogs = []            # окна сообщений: (заголовок, текст, пояснение)
        self.answers = {"question": QMessageBox.StandardButton.No}     # ответ пользователя на вопрос
        self.opened = []             # папки и файлы, которые программа просила открыть в системе
        self.folder_requests = []    # (заголовок, начальная папка, флажки) — вызовы диалога выбора папки
        self.folder_answer = ""      # что пользователь выбрал в диалоге папки
        self.errors = []             # непойманные исключения в обработчиках
        self.saved = []
        self._replace(QFileDialog, "getExistingDirectory", staticmethod(self._folder_dialog))
        self._replace(QDesktopServices, "openUrl", staticmethod(self._open_url))
        for kind in ("warning", "information", "question"):
            self._replace(QMessageBox, kind, staticmethod(
                lambda parent, title, text, *rest, kind=kind: self._message_box(kind, title, text)))
        self._replace(QMessageBox, "exec", lambda box: self._exec_box(box))
        self.saved_hook = sys.excepthook
        sys.excepthook = lambda *info: self.errors.append(info)
        self.window = ui.MainWindow()
        WINDOWS.append(self.window)
        self.window.urls_edit.clear()                           # адреса из настроек прошлых проверок не нужны
        self.window.out_edit.clear()
        self.window.show()

    def tearDown(self):
        if self.window.thread is not None:                      # проверка не должна оставлять копирование
            self.window.stop_copy()
            wait_until(lambda: self.window.thread is None, 30)
        self.window.close()
        sys.excepthook = self.saved_hook
        for owner, name, original in reversed(self.saved):
            if original is None:
                delattr(owner, name)
            else:
                setattr(owner, name, original)
        if self.errors:                                          # ошибка в обработчике — всегда дефект
            self.fail("в обработчике окна возникла непойманная ошибка:\n" + "".join(
                line for info in self.errors for line in traceback.format_exception(*info)))

    def _replace(self, owner, name, replacement):
        self.saved.append((owner, name, owner.__dict__.get(name)))
        setattr(owner, name, replacement)

    def _folder_dialog(self, parent, title, start, options=None):
        self.folder_requests.append((title, start, options))
        return self.folder_answer

    def _open_url(self, url):
        self.opened.append(url.toLocalFile())
        return True

    def _message_box(self, kind, title, text):
        self.dialogs.append((title, text, ""))
        return self.answers.get(kind, QMessageBox.StandardButton.Ok)

    def _exec_box(self, box):
        self.dialogs.append((box.windowTitle(), box.text(), box.informativeText()))
        wanted = {"open_folder": "Открыть папку копии", "open_errors": "Открыть список ошибок"}
        for answer, title in wanted.items():                      # «пользователь» нажимает кнопку в итогах
            if self.answers.get(answer):
                for button in box.buttons():
                    if button.text() == title:
                        button.click()
        return 0

    def log(self):
        return self.window.log_view.toPlainText()

    # ------------------------------------------------------------------ папка копии

    def test_browse_button_asks_for_folder_and_fills_the_field(self):
        chosen = os.path.join(WORK, "моя копия")
        self.folder_answer = chosen
        self.window.browse_btn.click()
        self.assertEqual(self.folder_requests, [
            ("Папка для копии", ui.default_copy_dir(), QFileDialog.Option.DontUseNativeDialog)])
        self.assertEqual(self.window.out_edit.text(), chosen)
        # папка уже указана — диалог открывается в ней; отказ ничего не меняет
        self.window.out_edit.setText(os.path.join(WORK, "старая"))
        self.folder_answer = ""
        self.window.browse_btn.click()
        self.assertEqual(self.folder_requests[-1][1], os.path.join(WORK, "старая"))
        self.assertEqual(self.window.out_edit.text(), os.path.join(WORK, "старая"))

    def test_real_folder_dialog_opens_and_returns_the_chosen_folder(self):
        """Путь, на котором программа закрылась с ошибкой: кнопка «Обзор…» и настоящий диалог папки."""
        chosen = os.path.join(WORK, "выбранная папка")
        os.makedirs(chosen)
        self._replace(QFileDialog, "getExistingDirectory", staticmethod(REAL_FOLDER_DIALOG))

        def open_dialog():
            """Окно выбора папки среди окон программы или None, если его нет.

            Порядок обхода окон в Qt непостоянный, поэтому выбираем именно диалог, а не первое видимое окно."""
            for widget in APP.topLevelWidgets() + self.window.findChildren(QFileDialog):
                if isinstance(widget, QFileDialog) and widget.isVisible():
                    return widget
            return None

        def run_browse(action):
            """Нажимает «Обзор…», выполняет действие в открывшемся диалоге и сообщает,
            что диалог оформлен программой (а не системой) и потому тёмный, как главное окно."""
            done = []

            def react():
                dialog = open_dialog()
                if dialog is None or done:                        # второго раза в закрытый диалог не будет
                    return
                done.append(dialog.testOption(QFileDialog.Option.DontUseNativeDialog))
                action(dialog)

            def rescue():                                         # страховка: проверка не должна зависнуть
                dialog = open_dialog()
                if dialog is not None:
                    dialog.close()

            ask = QTimer(self.window)
            ask.setSingleShot(True)
            ask.timeout.connect(react)
            guard = QTimer(self.window)
            guard.setSingleShot(True)
            guard.timeout.connect(rescue)
            ask.start(300)
            guard.start(10000)
            try:
                self.window.browse_btn.click()
            finally:
                ask.stop()
                guard.stop()
            return done

        def choose(dialog):
            line = dialog.findChild(QLineEdit, "fileNameEdit")    # поле, куда вводят имя папки
            line.setText(chosen)
            press_enter(line)                                     # Enter — то же, что кнопка выбора папки

        self.assertEqual(run_browse(choose), [True], "окно выбора папки не открылось")
        self.assertEqual(self.window.out_edit.text(), chosen, "выбранная папка попала в поле")
        self.assertEqual(run_browse(lambda dialog: dialog.close()), [True])
        self.assertEqual(self.window.out_edit.text(), chosen, "отказ в диалоге не меняет поле")

    def test_open_folder_uses_copy_folder_address_or_site_name(self):
        self.window.open_folder_btn.click()
        self.assertEqual(self.dialogs[-1][0], "Нет адресов")
        self.assertEqual(self.opened, [])
        self.window.urls_edit.setPlainText("https://example.org/news.php")
        self.window.open_folder_btn.click()
        self.assertEqual(self.opened, [os.path.join(ui.default_copy_dir(), "example.org")])
        self.assertTrue(os.path.isdir(self.opened[-1]))
        chosen = os.path.join(WORK, "выбранная")
        self.window.out_edit.setText(chosen)
        self.window.open_folder_btn.click()
        self.assertEqual(self.opened[-1], chosen)
        self.window.last_copy = (os.path.join(WORK, "копия"), None)   # после копирования открывается папка копии
        self.window.open_folder_btn.click()
        self.assertEqual(self.opened[-1], os.path.join(WORK, "копия"))

    def test_open_copy_needs_a_finished_copy(self):
        self.window.open_copy_btn.click()
        self.assertEqual(self.dialogs[-1][:2], ("Копия ещё не создана", "Сначала выполните копирование."))
        entry = os.path.join(WORK, "копия", "index.html")
        os.makedirs(os.path.dirname(entry))
        with open(entry, "w", encoding="utf-8") as handle:
            handle.write("<html></html>")
        self.window.last_copy = (os.path.dirname(entry), entry)
        self.window.open_copy_btn.click()
        self.assertEqual(self.opened, [entry])

    # ------------------------------------------------------------------ меню и справка

    def test_help_and_about_boxes(self):
        self.window.show_help()
        self.window.show_about()
        self.assertEqual(self.dialogs[0], ("SiteCopier", "Как пользоваться программой", ui.HELP_TEXT))
        self.assertEqual(self.dialogs[1][:2], ("SiteCopier", "О программе"))
        self.assertIn("SiteCopier %s" % __version__, self.dialogs[1][2])

    def test_browser_menu_opens_the_site_after_an_address_is_given(self):
        self.window.open_in_browser()
        self.assertEqual(self.dialogs[-1][:2], ("Нет адреса",
                                                "Сначала укажите адрес сайта в поле «Что копировать»."))
        self.assertIsNone(self.window.browser)
        self.window.urls_edit.setPlainText(self.site.url + "/news.php")
        self.window.open_in_browser()
        self.assertIsNotNone(self.window.browser)
        self.assertTrue(self.window.browser.isVisible())
        self.assertIn("Сайт открыт в браузере программы", self.log())

    def test_clearing_browser_data_needs_confirmation(self):
        marker = os.path.join(ui.browser_data_dir(), "Cookies")
        os.makedirs(marker)
        with open(os.path.join(marker, "cookies"), "wb") as handle:
            handle.write(b"cookie")
        self.window.clear_browser_data()
        self.assertEqual(self.dialogs[-1][0], "Удалить данные браузера")
        self.assertTrue(os.path.exists(os.path.join(marker, "cookies")), "ответ «Нет» ничего не удаляет")
        self.answers["question"] = QMessageBox.StandardButton.Yes
        self.window.clear_browser_data()
        self.assertFalse(os.path.exists(ui.browser_data_dir()))
        self.assertIn("Данные браузера удалены", self.log())

    def test_every_menu_item_and_button_runs(self):
        actions = [action for top in self.window.menuBar().actions()
                   for action in top.menu().actions() if not action.isSeparator()]
        self.assertEqual([action.text() for action in actions], list(MENU),
                         "состав или порядок пунктов меню изменились — отметьте это здесь и в проверке ниже")
        for action in actions:
            if action.text() != "Выход":
                action.trigger()
        self.assertEqual(self.errors, [], "пункт меню вызвал ошибку")
        self.assertEqual([dialog[0] for dialog in self.dialogs],
                         ["Нет адресов", "Нет адресов", "Нет адреса", "Удалить данные браузера",
                          "SiteCopier", "SiteCopier"])
        self.window.errors_btn.click()
        self.assertEqual(self.dialogs[-1][0], "Копия ещё не создана", "кнопка «Список ошибок» без копии поясняет ситуацию")
        for button in (self.window.advanced_btn, self.window.open_folder_btn,
                       self.window.open_copy_btn, self.window.browse_btn, self.window.stop_btn, self.window.start_btn):
            button.click()
        self.assertEqual(self.errors, [], "кнопка вызвала ошибку")
        self.assertTrue(self.window.advanced.isVisible(), "кнопка показывает дополнительные параметры")
        self.assertEqual(self.dialogs[-1][0], "Нет адресов")
        self.assertIsNone(self.window.thread, "без адресов копирование не начинается")
        for action in actions:
            if action.text() == "Выход":
                action.trigger()
        self.assertFalse(self.window.isVisible(), "пункт «Выход» закрывает окно")

    # ------------------------------------------------------------------ ошибки

    def test_unexpected_error_in_a_handler_is_reported_and_the_window_stays(self):
        ui.show_errors_in_window(self.window)

        def broken_handler():
            raise ValueError("пример ошибки")

        button = QPushButton("проверка", self.window)
        button.clicked.connect(broken_handler)
        button.click()                                           # Qt передаёт ошибку обработчику, а не завершает программу
        self.assertEqual(self.dialogs[-1][0], "Действие не выполнено")
        self.assertIn("ValueError: пример ошибки", self.dialogs[-1][1])
        self.assertIn("ValueError: пример ошибки", self.log())
        self.assertIn("in broken_handler", self.log(), "в журнале — подробности для сообщения об ошибке")
        self.assertTrue(self.window.isVisible())

    # ------------------------------------------------------------------ копирование из окна

    def start_copy(self, address, folder=None):
        self.window.urls_edit.setPlainText(address)
        self.window.out_edit.setText(folder or tempfile.mkdtemp(dir=WORK))
        self.window.start_btn.click()

    def skip_closed_page(self):
        """Действие «пользователя»: закрытую страницу пропускаем, чтобы копирование шло дальше."""
        browser = self.window.browser
        if self.window.current_check is not None and browser is not None and browser.skip_btn.isVisible():
            browser.skip_btn.click()

    def test_copy_defaults_are_three_downloads_and_a_short_pause(self):
        """По умолчанию программа грузит три адреса одновременно, почти не делает паузу,
        сохраняет до 30 000 страниц и создаёт страницы-заглушки."""
        self.assertEqual(self.window.threads_spin.value(), 3)
        self.assertEqual((self.window.threads_spin.minimum(), self.window.threads_spin.maximum()), (1, 8))
        self.assertAlmostEqual(self.window.delay_spin.value(), 0.1)
        self.assertEqual(self.window.max_pages_spin.value(), 30000)
        self.assertTrue(self.window.stubs_check.isChecked())

    def test_copy_started_from_the_window_finishes(self):
        self.answers["open_folder"] = True                       # в итогах нажимаем «Открыть папку копии»
        self.start_copy(self.site.url + "/news.php")
        self.assertIsNotNone(self.window.thread)
        self.assertTrue(self.window.thread.isRunning(), "копирование идёт в отдельном потоке")
        self.assertFalse(self.window.start_btn.isEnabled())
        self.assertTrue(self.window.stop_btn.isEnabled())
        self.assertFalse(self.window.urls_edit.isEnabled(), "пока идёт копирование, адреса не меняют")
        self.assertTrue(wait_until(lambda: self.window.last_copy is not None and self.window.thread is None,
                                   each=self.skip_closed_page), "копирование не закончилось")
        folder, entry = self.window.last_copy
        self.assertTrue(entry is not None and os.path.isfile(entry), "входная страница сохранена: %r" % entry)
        self.assertTrue(entry.endswith("news.html"), "страница .php сохранена как .html: %s" % entry)
        self.assertEqual(os.path.dirname(entry), folder)
        self.assertEqual(self.dialogs[-1][:2], ("SiteCopier", "Копирование завершено"))
        self.assertEqual(self.opened, [folder], "кнопка в итогах открывает папку копии")
        self.assertIn("Страница: /news.php", self.log())
        self.assertIn("Ссылки в сохранённых файлах переписываются", self.log())
        self.assertIn("Страниц-заглушек для ссылок на несохранённые адреса: 2, в папке «_not-saved».",
                      self.dialogs[-1][2])
        self.assertTrue(os.path.isfile(os.path.join(folder, "_not-saved", "missing.php.html")))
        self.assertTrue(self.window.start_btn.isEnabled())
        self.assertFalse(self.window.stop_btn.isEnabled())
        self.window.open_copy_btn.click()
        self.assertEqual(self.opened, [folder, entry])

    def test_errors_list_opens_from_the_results_and_from_the_window(self):
        """Неудачные адреса видны не только в журнале окна: их можно открыть файлом и показать другому человеку."""
        self.window.errors_btn.click()
        self.assertEqual(self.dialogs[-1][:2], ("Копия ещё не создана", "Сначала выполните копирование."))
        self.assertEqual(self.opened, [])
        self.answers["open_errors"] = True                        # в итогах нажимаем «Открыть список ошибок»
        self.start_copy(self.site.url + "/news.php")
        self.assertTrue(wait_until(lambda: self.window.last_copy is not None and self.window.thread is None,
                                   each=self.skip_closed_page), "копирование не закончилось")
        folder = self.window.last_copy[0]
        errors_file = os.path.join(folder, "errors.txt")
        self.assertEqual(self.opened, [errors_file], "кнопка в итогах открывает файл ошибок")
        with open(errors_file, encoding="utf-8-sig") as handle:
            text = handle.read()
        self.assertIn("/missing.php", text)
        self.assertIn("/blocked.php", text)
        self.assertIn("Не удалось загрузить: 2", text)
        self.assertIn("Ссылки на эти адреса в копии ведут на страницы-заглушки", text)
        self.assertEqual(self.dialogs[-1][:2], ("SiteCopier", "Копирование завершено"))
        self.assertIn("Не удалось загрузить: 2. Список адресов — в файле «errors.txt»", self.dialogs[-1][2])
        self.assertIn("journal.txt", self.dialogs[-1][2])
        with open(os.path.join(folder, "journal.txt"), encoding="utf-8-sig") as handle:
            journal = handle.read()
        self.assertIn("openSideMenu", journal, "ошибка в скрипте сайта записана в журнал, а не в консоль")
        self.assertIn("Копирование завершено.", journal)
        self.window.errors_btn.click()                            # после закрытия итогов — кнопкой в окне
        self.assertEqual(self.opened[-1], errors_file)
        os.remove(errors_file)
        self.window.errors_btn.click()                            # копия без ошибок
        self.assertEqual(self.dialogs[-1][:2], ("Ошибок нет", "В папке копии нет файла «errors.txt»: "
                                                               "все адреса загружены."))

    def test_stubs_can_be_switched_off_in_the_window(self):
        """Со снятым флажком «Страницы-заглушки» ссылки на несохранённые адреса остаются адресами сайта."""
        self.window.stubs_check.setChecked(False)
        self.start_copy(self.site.url + "/news.php")
        self.assertTrue(wait_until(lambda: self.window.last_copy is not None and self.window.thread is None,
                                   each=self.skip_closed_page), "копирование не закончилось")
        folder = self.window.last_copy[0]
        self.assertFalse(os.path.exists(os.path.join(folder, "_not-saved")))
        with open(os.path.join(folder, "news.html"), encoding="utf-8") as handle:
            page = handle.read()
        self.assertIn('href="%s/missing.php"' % self.site.url, page)
        self.assertNotIn("Страниц-заглушек", self.dialogs[-1][2])
        self.assertFalse(self.window.stubs_check.isChecked())

    def test_stop_button_ends_the_copy(self):
        self.start_copy(self.site.url + "/news.php")
        self.assertTrue(wait_until(lambda: self.window.thread is not None and self.window.thread.isRunning(), 30))
        time.sleep(0.5)
        APP.processEvents()
        self.window.clear_browser_data()                        # данные браузера не удаляют во время копирования
        self.assertEqual(self.dialogs[-1][:2], ("Идёт копирование", "Дождитесь окончания копирования или остановите его."))
        self.window.stop_btn.click()
        self.assertFalse(self.window.stop_btn.isEnabled(), "после нажатия кнопка блокируется")
        self.assertTrue(wait_until(lambda: self.window.thread is None), "после «Остановить» поток не закончился")
        self.assertIn(self.dialogs[-1][1], ("Копирование остановлено", "Копирование завершено"))
        self.assertTrue(self.window.start_btn.isEnabled())

    def test_line_without_an_address_is_reported(self):
        self.start_copy("это не адрес")
        self.assertIsNone(self.window.thread, "копирование не начинается")
        self.assertIn("не похожа на адрес", self.log())
        self.assertEqual(self.dialogs[-1][0], "Нет адресов")
        self.assertTrue(self.window.start_btn.isEnabled())

    def test_fields_are_remembered_between_runs(self):
        self.window.urls_edit.setPlainText("  example.org/a  \n\nexample.org/b?x=1\n")
        self.window.out_edit.setText(os.path.join(WORK, "помнить"))
        self.window.depth_spin.setValue(2)
        self.window.threads_spin.setValue(5)
        self.window.delay_spin.setValue(0.7)
        self.window.skip_checks["audio"].setChecked(True)
        self.window.close()
        again = ui.MainWindow()
        WINDOWS.append(again)
        try:
            self.assertEqual(again.urls_edit.toPlainText(), "example.org/a\nexample.org/b?x=1")
            self.assertEqual(again.out_edit.text(), os.path.join(WORK, "помнить"))
            self.assertEqual(again.depth_spin.value(), 2)
            self.assertEqual(again.threads_spin.value(), 5)
            self.assertAlmostEqual(again.delay_spin.value(), 0.7)
            self.assertTrue(again.skip_checks["audio"].isChecked())
            self.assertFalse(again.skip_checks["video"].isChecked())
        finally:
            again.close()
        self.assertEqual(again.settings.format(), QSettings.Format.IniFormat, "настройки — в файле, не в реестре")
        self.assertEqual(os.path.normpath(os.path.dirname(again.settings.fileName())), os.path.normpath(ui.program_dir()),
                         "файл настроек лежит в папке программы")

    def test_settings_are_removed_together_with_the_program_folder(self):
        """Файл настроек лежит в папке программы: удалилась папка — удалились и настройки."""
        folder = os.path.join(WORK, "program-portable")
        os.makedirs(folder, exist_ok=True)
        self._replace(ui, "program_dir", lambda: folder)
        window = ui.MainWindow()
        WINDOWS.append(window)
        window.urls_edit.setPlainText("example.org/a")
        window.exclude_edit.setText("print=")
        window.close()
        window.settings.sync()
        path = os.path.join(folder, "settings.ini")
        self.assertTrue(os.path.isfile(path), "файл настроек создан в папке программы")
        with open(path, encoding="utf-8") as handle:
            self.assertIn("example.org/a", handle.read())
        shutil.rmtree(folder)                                        # пользователь удалил программу
        os.makedirs(folder)                                          # и распаковал её заново
        again = ui.MainWindow()
        WINDOWS.append(again)
        try:
            self.assertEqual(again.urls_edit.toPlainText(), "")
            self.assertEqual(again.exclude_edit.text(), "")
            self.assertEqual(again.depth_spin.value(), -1)
        finally:
            again.close()

    def test_settings_move_to_the_user_data_folder_if_the_program_folder_is_closed_for_writing(self):
        """Папку программы нельзя изменять (например, она в «Program Files») — настройки сохраняются
        в папке данных пользователя, там же, где cookie и кэш браузера."""
        self._replace(ui, "program_dir", lambda: os.path.join(WORK, "program-closed"))
        self._replace(ui, "folder_is_writable", lambda folder: False)
        self.assertEqual(ui.settings_path(), os.path.join(ui.browser_data_dir(), "settings.ini"))

    def test_folder_closed_for_writing_is_not_writable(self):
        folder = os.path.join(WORK, "closed")
        os.makedirs(folder, exist_ok=True)
        self.assertTrue(ui.folder_is_writable(folder))
        self.assertFalse(ui.folder_is_writable(os.path.join(folder, "missing")))
        if getattr(os, "geteuid", lambda: 1)() == 0:                 # root пишет и в закрытую папку
            return
        os.chmod(folder, 0o500)
        try:
            self.assertFalse(ui.folder_is_writable(folder))
        finally:
            os.chmod(folder, 0o700)

    def test_a_warning_is_written_to_the_log_if_the_settings_file_cannot_be_written(self):
        """Записать файл настроек нельзя ни в папке программы, ни в папке данных пользователя —
        журнал предупреждает, что настройки не сохранятся."""
        if getattr(os, "geteuid", lambda: 1)() == 0:
            self.skipTest("root пишет в любую папку")
        closed = os.path.join(WORK, "closed-for-settings")
        os.makedirs(closed, exist_ok=True)
        os.chmod(closed, 0o500)
        try:
            self._replace(ui, "program_dir", lambda: closed)
            self._replace(ui, "folder_is_writable", lambda folder: False)
            self._replace(ui, "browser_data_dir", lambda: closed)
            window = ui.MainWindow()
            WINDOWS.append(window)
            self.assertIn("Настройки не сохраняются", window.log_view.toPlainText())
        finally:
            os.chmod(closed, 0o700)

    def test_settings_from_an_earlier_version_get_the_new_pause(self):
        """Настройки, оставленные версией 1.0.1, не держат старую паузу 0,5 с: она сменяется на 0,1 с.

        Пауза, которую пользователь выбрал сам, не меняется."""
        settings = saved_settings()
        self.window.close()                                       # иначе его закрытие перезапишет проверяемые настройки
        WINDOWS.remove(self.window)
        for saved, expected in ((0.5, 0.1), (0.8, 0.8)):
            settings.remove("threads")                            # в версии 1.0.1 такого поля не было
            settings.setValue("delay", saved)
            settings.sync()
            window = ui.MainWindow()
            WINDOWS.append(window)
            self.assertAlmostEqual(window.delay_spin.value(), expected)
            self.assertEqual(window.threads_spin.value(), 3)
            window.close()
        settings.setValue("delay", 0.1)                           # следующие проверки начинают со стандартных полей
        settings.sync()
        self.window = ui.MainWindow()

    def test_settings_from_an_earlier_version_get_the_new_page_limit(self):
        """Предел 3000 страниц, сохранённый версией до 1.0.4, сменяется на 30 000: он обрывал копию
        на большой части сайта. Предел, выбранный в новой версии, не меняется."""
        settings = saved_settings()
        self.window.close()                                       # иначе его закрытие перезапишет проверяемые настройки
        WINDOWS.remove(self.window)
        for saved, version, expected in ((3000, None, 30000), (3000, 4, 3000), (5000, None, 5000)):
            settings.setValue("max_pages", saved)
            if version is None:
                settings.remove("settings_version")               # в версиях до 1.0.4 такого поля не было
            else:
                settings.setValue("settings_version", version)
            settings.sync()
            window = ui.MainWindow()
            WINDOWS.append(window)
            self.assertEqual(window.max_pages_spin.value(), expected)
            window.close()
        settings.remove("max_pages")
        settings.remove("settings_version")
        settings.sync()
        self.window = ui.MainWindow()


if __name__ == "__main__":
    unittest.main(verbosity=2)
