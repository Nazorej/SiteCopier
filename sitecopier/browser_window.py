"""Окно встроенного браузера: в нём пользователь проходит проверку «я человек» или входит на сайт."""
from PyQt6.QtCore import QCoreApplication, QEvent, QUrl, pyqtSignal
from PyQt6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QMainWindow, QPushButton, QStyle, QVBoxLayout,
                             QWidget)
from PyQt6.QtWebEngineCore import QWebEnginePage
from PyQt6.QtWebEngineWidgets import QWebEngineView

from .engine import QuietPage

CHECK_TEXT = ("Сайт не пускает программу к этой странице. Пройдите проверку (или войдите на сайт) "
              "и нажмите «Продолжить». Чтобы не сохранять эту страницу и копировать остальные, "
              "нажмите «Пропустить страницу».")


class BrowserWindow(QMainWindow):
    """Простое окно браузера с кнопками продолжения, пропуска страницы и остановки копирования."""
    continued = pyqtSignal()        # пользователь нажал «Продолжить»
    skip_requested = pyqtSignal()   # пользователь нажал «Пропустить страницу»
    stop_requested = pyqtSignal()   # пользователь нажал «Остановить копирование»

    def __init__(self, profile, parent=None, on_message=None):
        """on_message(сообщение, адрес скрипта) — куда передавать ошибки скриптов вместо консоли."""
        super().__init__(parent)
        self.setWindowTitle("Браузер программы — SiteCopier")
        self.resize(1000, 700)
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        nav = QHBoxLayout()
        nav.setSpacing(6)
        self.back_btn = self._icon_button(QStyle.StandardPixmap.SP_ArrowBack, "Назад")
        self.forward_btn = self._icon_button(QStyle.StandardPixmap.SP_ArrowForward, "Вперёд")
        self.reload_btn = self._icon_button(QStyle.StandardPixmap.SP_BrowserReload, "Обновить")
        self.address = QLineEdit()
        self.address.setPlaceholderText("Адрес страницы")
        self.address.returnPressed.connect(self._load_address)
        self.go_btn = QPushButton("Перейти")
        self.go_btn.clicked.connect(self._load_address)
        for widget in (self.back_btn, self.forward_btn, self.reload_btn, self.address, self.go_btn):
            nav.addWidget(widget)
        nav.setStretchFactor(self.address, 1)
        root.addLayout(nav)

        self.view = QWebEngineView()
        if on_message is not None:
            self.page = QuietPage(profile, self.view, on_message)   # ошибки скриптов сайта — в журнал
        else:
            self.page = QWebEnginePage(profile, self.view)
        self.view.setPage(self.page)
        root.addWidget(self.view, 1)

        self.notice = QLabel(CHECK_TEXT)
        self.notice.setWordWrap(True)
        self.notice.hide()
        root.addWidget(self.notice)

        actions = QHBoxLayout()
        actions.addStretch(1)
        self.skip_btn = QPushButton("Пропустить страницу")
        self.skip_btn.setToolTip("Не сохранять эту страницу и продолжить копирование остальных")
        self.skip_btn.clicked.connect(self._skip)
        self.stop_btn = QPushButton("Остановить копирование")
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        self.continue_btn = QPushButton("Проверка пройдена — продолжить")
        self.continue_btn.setProperty("accent", True)
        self.continue_btn.clicked.connect(self._continue)
        actions.addWidget(self.skip_btn)
        actions.addWidget(self.stop_btn)
        actions.addWidget(self.continue_btn)
        self.skip_btn.hide()
        self.stop_btn.hide()
        self.continue_btn.hide()
        root.addLayout(actions)

        self.setCentralWidget(central)
        self.back_btn.clicked.connect(lambda: self.page.triggerAction(QWebEnginePage.WebAction.Back))
        self.forward_btn.clicked.connect(lambda: self.page.triggerAction(QWebEnginePage.WebAction.Forward))
        self.reload_btn.clicked.connect(lambda: self.page.triggerAction(QWebEnginePage.WebAction.Reload))
        self.page.urlChanged.connect(lambda url: self.address.setText(url.toString()))

    def _icon_button(self, icon, tooltip):
        button = QPushButton()
        button.setIcon(self.style().standardIcon(icon))
        button.setToolTip(tooltip)
        button.setFixedWidth(38)
        return button

    def _load_address(self):
        text = self.address.text().strip()
        if text:
            self.page.load(QUrl(text))

    def _continue(self):
        self._hide_check()
        self.continued.emit()

    def _skip(self):
        self._hide_check()
        self.skip_requested.emit()

    def _hide_check(self):
        self.notice.hide()
        self.continue_btn.hide()
        self.skip_btn.hide()
        self.stop_btn.hide()

    def begin_check(self, url):
        """Открывает адрес и показывает кнопки «Продолжить», «Пропустить страницу» и «Остановить»."""
        self.notice.show()
        self.continue_btn.show()
        self.skip_btn.show()
        self.stop_btn.show()
        self.show()
        self.raise_()
        self.activateWindow()
        self.page.load(QUrl(url))

    def open_page(self, url):
        """Открывает адрес для свободного просмотра (например, чтобы заранее войти на сайт)."""
        self._hide_check()
        self.show()
        self.raise_()
        self.activateWindow()
        self.page.load(QUrl(url))

    def end_check(self):
        """Убирает кнопки проверки, когда ожидание пользователя закончилось."""
        self._hide_check()

    def shutdown(self):
        """Останавливает загрузку и освобождает страницу браузера (при выходе из программы)."""
        self.view.stop()
        self.view.deleteLater()                 # страница — дочерний объект окна просмотра
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
