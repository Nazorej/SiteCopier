"""Элементы интерфейса, которым нужна собственная отрисовка."""
from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QCheckBox, QStyle, QStyleOptionButton


class CheckBox(QCheckBox):
    """Флажок с галочкой, нарисованной кодом.

    Сам квадратик задаётся таблицей стилей, а картинку галочки таблица стилей
    не всегда отображает, поэтому галочка рисуется поверх него.
    """

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        rect = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#ffffff" if self.isEnabled() else "#8a93a6"), 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(QPointF(x + w * 0.24, y + h * 0.53), QPointF(x + w * 0.43, y + h * 0.72))
        painter.drawLine(QPointF(x + w * 0.43, y + h * 0.72), QPointF(x + w * 0.78, y + h * 0.30))
