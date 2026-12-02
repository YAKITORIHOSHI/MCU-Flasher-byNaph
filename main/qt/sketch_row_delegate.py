"""Shared language pills for the Recent and Cloud sketch lists."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem


SKETCH_LANGUAGE_ROLE = Qt.ItemDataRole.UserRole + 1


class SketchRowDelegate(QStyledItemDelegate):
    """Keep the language beside the name while Qt handles row selection and hover."""

    def __init__(self, parent, *, recent=False):
        super().__init__(parent)
        self._recent = recent

    def set_colors(self, palette):
        self._name_ink = QColor(palette["TEXT"])
        self._selected_ink = QColor(palette["TEXT_BRIGHT"])
        self._path_ink = QColor(palette["TEXT_DIM"])
        self._tag_outline = QPen(QColor(palette["CYAN"]))

    def sizeHint(self, option, index):
        if self._recent:
            return QSize(0, 2 * option.fontMetrics.height() + 22)
        return super().sizeHint(option, index)

    def paint(self, painter, option, index):
        tag = index.data(SKETCH_LANGUAGE_ROLE)
        if not self._recent and not tag:
            super().paint(painter, option, index)
            return

        row = QStyleOptionViewItem(option)
        self.initStyleOption(row, index)
        style = row.widget.style()
        metrics = row.fontMetrics
        title_height = metrics.height() + 4
        if self._recent:
            path = index.data(Qt.ItemDataRole.UserRole)
            name = Path(path).name
            text_rect = row.rect.adjusted(10, 8, -10, -8)
            row.text = ""
        else:
            name, _, detail = index.data(Qt.ItemDataRole.DisplayRole).rpartition("\n")
            text_rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, row, row.widget)
            margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, row, row.widget) + 1
            top = (text_rect.height() - metrics.lineSpacing() - title_height) // 2
            text_rect.adjust(margin, top, -margin, 0)
            # A blank first line keeps the cloud icon and version text in Qt's layout.
            row.text = self.displayText(f"\n{detail}", row.locale)
        text_rect.setHeight(title_height)
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, row, painter, row.widget)

        tag_width = metrics.horizontalAdvance(tag) + 16 if tag else 0
        name_width = text_rect.width() - (tag_width + 7 if tag else 0)
        name = metrics.elidedText(name, Qt.TextElideMode.ElideRight, max(0, name_width))
        painter.save()
        painter.setClipRect(row.rect, Qt.ClipOperation.IntersectClip)
        painter.setFont(row.font)
        selected = bool(row.state & QStyle.StateFlag.State_Selected)
        name_ink = self._selected_ink if selected else self._name_ink
        painter.setPen(name_ink)
        align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        painter.drawText(text_rect, align, name)
        if tag:
            x = text_rect.x() + metrics.horizontalAdvance(name) + (7 if name else 0)
            pill = QRectF(x + 0.5, text_rect.y() + 0.5, tag_width - 1, text_rect.height() - 1)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(self._tag_outline)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(pill, pill.height() / 2, pill.height() / 2)
            painter.setPen(name_ink)
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, tag)

        if self._recent:
            text_rect.translate(0, text_rect.height() + 2)
            text_rect.setHeight(metrics.height())
            painter.setPen(self._selected_ink if selected else self._path_ink)
            painter.drawText(text_rect, align, metrics.elidedText(path, Qt.TextElideMode.ElideMiddle, text_rect.width()))
        painter.restore()
