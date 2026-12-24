"""Тёмная тема интерфейса: палитра и таблица стилей."""
import re

from PyQt6.QtGui import QColor, QPalette

STYLESHEET = """
QWidget {
    background-color: $window;
    color: $text;
    font-size: 14px;
}
QMainWindow, QDialog, QMessageBox, QFileDialog, QMenu {
    background-color: $window;
}
QLabel, QCheckBox, QRadioButton, QFrame {
    background: transparent;
}
QToolTip {
    background-color: $surface;
    color: $text;
    border: 1px solid $border;
    padding: 4px 6px;
}
QGroupBox {
    background-color: $surface;
    border: 1px solid $border;
    border-radius: 8px;
    margin-top: 14px;
    padding: 14px 10px 10px 10px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    color: $muted;
}
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox {
    background-color: $field;
    border: 1px solid $border;
    border-radius: 6px;
    padding: 6px 8px;
    color: $text;
    selection-background-color: $accent;
    selection-color: #ffffff;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border: 1px solid $accent;
}
QLineEdit:read-only {
    background-color: $surface2;
}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
    width: 0;
    border: none;
}
QPushButton {
    background-color: $button;
    border: 1px solid $border;
    border-radius: 6px;
    padding: 7px 16px;
    color: $text;
}
QPushButton:hover {
    background-color: $button_hover;
    border-color: $border_light;
}
QPushButton:pressed {
    background-color: $button_pressed;
}
QPushButton:checked {
    background-color: $button_pressed;
    border-color: $accent;
}
QPushButton:disabled {
    color: $disabled;
    background-color: $surface2;
    border-color: $border;
}
QPushButton[accent="true"] {
    background-color: $accent;
    border: none;
    color: #ffffff;
    font-weight: 600;
}
QPushButton[accent="true"]:hover {
    background-color: $accent_hover;
}
QPushButton[accent="true"]:pressed {
    background-color: $accent_pressed;
}
QPushButton[accent="true"]:disabled {
    background-color: $accent_disabled;
    color: #b9c4d8;
}
QCheckBox {
    spacing: 8px;
}
QCheckBox::indicator {
    width: 18px;
    height: 18px;
    border-radius: 4px;
    border: 1px solid $border_light;
    background-color: $field;
}
QCheckBox::indicator:hover {
    border-color: $accent;
}
QCheckBox::indicator:checked {
    background-color: $accent;
    border-color: $accent;
}
QCheckBox::indicator:disabled {
    background-color: $surface2;
    border-color: $border;
}
QProgressBar {
    border: none;
    border-radius: 4px;
    background-color: $field;
    max-height: 8px;
    min-height: 8px;
    color: transparent;
}
QProgressBar::chunk {
    background-color: $accent;
    border-radius: 4px;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: $scrollbar;
    min-height: 30px;
    border-radius: 5px;
}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
    background: $border_light;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: $scrollbar;
    min-width: 30px;
    border-radius: 5px;
}
QScrollBar::add-line, QScrollBar::sub-line {
    width: 0;
    height: 0;
}
QScrollBar::add-page, QScrollBar::sub-page {
    background: none;
}
QMenuBar {
    background-color: $window;
    padding: 4px;
}
QMenuBar::item {
    padding: 6px 10px;
    background: transparent;
    border-radius: 6px;
}
QMenuBar::item:selected {
    background-color: $button;
}
QMenu {
    border: 1px solid $border;
    border-radius: 8px;
    padding: 6px;
}
QMenu::item {
    padding: 6px 26px;
    border-radius: 6px;
}
QMenu::item:selected {
    background-color: $accent;
}
QMenu::separator {
    height: 1px;
    background: $border;
    margin: 6px 4px;
}
QStatusBar {
    color: $muted;
}
"""


def apply_dark_theme(app):
    """Применяет к приложению тёмную палитру и таблицу стилей."""
    c = {
        "window": "#1b1d22",
        "surface": "#23262d",
        "surface2": "#2b303b",
        "button": "#2b303b",
        "button_hover": "#343b49",
        "button_pressed": "#22262f",
        "border": "#343945",
        "border_light": "#4a5162",
        "scrollbar": "#3a4150",
        "text": "#d6d8dd",
        "muted": "#9aa0ad",
        "disabled": "#666c78",
        "field": "#111317",
        "accent": "#2f6fed",
        "accent_hover": "#3d7bfa",
        "accent_pressed": "#245fd0",
        "accent_disabled": "#35507f",
    }
    stylesheet = re.sub(r"\$(\w+)", lambda match: c[match.group(1)], STYLESHEET)
    app.setStyleSheet(stylesheet)

    palette = QPalette()
    groups = (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive)
    roles = {
        QPalette.ColorRole.Window: "window",
        QPalette.ColorRole.WindowText: "text",
        QPalette.ColorRole.Base: "field",
        QPalette.ColorRole.AlternateBase: "surface",
        QPalette.ColorRole.Text: "text",
        QPalette.ColorRole.Button: "button",
        QPalette.ColorRole.ButtonText: "text",
        QPalette.ColorRole.PlaceholderText: "muted",
        QPalette.ColorRole.Highlight: "accent",
        QPalette.ColorRole.ToolTipBase: "surface",
        QPalette.ColorRole.ToolTipText: "text",
        QPalette.ColorRole.Link: "accent_hover",
        QPalette.ColorRole.Dark: "#14161a",
        QPalette.ColorRole.Shadow: "#000000",
        QPalette.ColorRole.Mid: "surface2",
        QPalette.ColorRole.Midlight: "#313744",
        QPalette.ColorRole.Light: "border_light",
    }
    for group in groups:
        for role, name in roles.items():
            palette.setColor(group, role, QColor(c.get(name, name)))   # имя из набора или готовый цвет
        palette.setColor(group, QPalette.ColorRole.HighlightedText, QColor("#ffffff"))

    disabled = QPalette.ColorGroup.Disabled
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        palette.setColor(disabled, role, QColor(c["disabled"]))
    for role, name in ((QPalette.ColorRole.Window, "window"), (QPalette.ColorRole.Base, "field"),
                       (QPalette.ColorRole.Button, "surface2"), (QPalette.ColorRole.Highlight, "accent_disabled"),
                       (QPalette.ColorRole.Text, "disabled"), (QPalette.ColorRole.WindowText, "disabled")):
        palette.setColor(disabled, role, QColor(c[name]))
    app.setPalette(palette)
    return palette
