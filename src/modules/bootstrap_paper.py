"""Lite's paper look for the setup window, worn only when Lite opened Bootstrap.

Every widget, signal and step is the glass window's own; these classes only paint
them the way LITE-MODE/src/ui.rs paints Lite: paper, square cards with 2 px
outlines and hard offset shadows, yellow for the primary action.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QFrame, QLabel, QPushButton, QSizePolicy, QStyle, QStyleOptionButton,
                               QStylePainter)

from main.qt.setup_components import SetupProgressRow, StatusChip

ROOT = Path(__file__).resolve().parents[2]
LOGO = ROOT / "LITE-MODE/assets/lite.svg"
CHECK = ROOT / "src/assets/icons/controls/default-hover.svg"  # an ink check mark

INK, YELLOW, GREEN, CORAL = "#171918", "#f5dc48", "#b3e7ac", "#ffae97"
YELLOW_HOVER = "#e5ce45"  # Lite darkens a colored button 7% toward ink under the pointer
CARD_SHADOW, BUTTON_SHADOW = 4, 3

_LIGHT = dict(paper="#f6f3e8", surface="#fffdf6", ink=INK, muted="#595e58", border=INK, shadow=INK,
              track="#eae7db", handle="#b2afa0", highlight="#fbeda6", disabled="#e5e3d8",
              # Log inks, each at least 4.5:1 on the card, the paper and the selection.
              green="#21642b", red="#992c1e", warn="#714f00", blue="#1f488c", magenta="#6a3d9a")
_DARK = dict(paper="#1c201e", surface="#282e2a", ink="#eff2ea", muted="#b4beb6", border="#6c766e",
             shadow="#080a09", track="#2e3430", handle="#5e6660", highlight="#574b1a", disabled="#323834",
             green=GREEN, red=CORAL, warn=YELLOW, blue="#a1c7ff", magenta="#d9b8ff")


def palette(dark: bool) -> dict[str, str]:
    """The setup window's T_ keys in Lite's light or dark colors."""
    p = _DARK if dark else _LIGHT
    return {
        "T_BG_DARKEST": p["track"], "T_BG_DARK": p["disabled"], "T_BG_MID": p["paper"],
        "T_BG_LIGHT": p["surface"], "T_BG_HOVER": p["highlight"], "T_BORDER": p["border"],
        "T_BORDER_LIT": p["ink"], "T_TEXT": p["ink"], "T_TEXT_DIM": p["muted"], "T_TEXT_BRIGHT": p["ink"],
        "T_GREEN": p["green"], "T_RED": p["red"], "T_YELLOW": p["warn"], "T_CYAN": p["blue"],
        "T_MAGENTA": p["magenta"], "T_SHADOW": p["shadow"], "T_HANDLE": p["handle"],
    }


def style_sheet(pal: dict[str, str]) -> str:
    paper, surface, ink, muted, border = (pal[key] for key in ("T_BG_MID", "T_BG_LIGHT", "T_TEXT", "T_TEXT_DIM", "T_BORDER"))
    track, handle, highlight, disabled = pal["T_BG_DARKEST"], pal["T_HANDLE"], pal["T_BG_HOVER"], pal["T_BG_DARK"]
    bar = f"background: {track}; border: none; margin: 0;"
    return f"""
        QDialog#BootstrapDialog {{ background: {paper}; color: {ink}; font-family: 'Montserrat', 'Segoe UI', sans-serif; }}
        QLabel {{ background: transparent; border: none; color: {ink}; }}
        QLabel#titleLabel {{ font-size: 20px; font-weight: bold; }}
        QLabel#subLabel {{ color: {muted}; font-size: 11px; font-weight: 600; }}
        QLabel#activityLabel {{ font-size: 13px; font-weight: bold; }}
        QPlainTextEdit#summaryEdit, QPlainTextEdit#logEdit {{
            background: transparent; border: none; padding: 2px 0px; color: {ink};
            selection-background-color: {highlight}; selection-color: {ink};
        }}
        QPlainTextEdit#summaryEdit {{ font-family: 'Montserrat', 'Segoe UI'; font-size: 12px; }}
        QPlainTextEdit#logEdit {{ font-family: 'Consolas', 'Cascadia Code', monospace; font-size: 12px; }}
        QPushButton {{
            background: {surface}; color: {ink}; border: 2px solid {border}; border-radius: 0px;
            padding: 5px 12px; font-family: 'Montserrat', 'Segoe UI', sans-serif; font-size: 11px; font-weight: bold;
        }}
        QPushButton:hover {{ background: {highlight}; }}
        QPushButton:checked, QPushButton[tone="primary"] {{ background: {YELLOW}; color: {INK}; border-color: {INK}; }}
        QPushButton:checked:hover, QPushButton[tone="primary"]:hover {{ background: {YELLOW_HOVER}; }}
        QPushButton:disabled {{ background: {disabled}; color: {muted}; border-color: {border}; }}
        QCheckBox {{ background: transparent; color: {ink}; font-size: 11px; font-weight: 600; spacing: 8px; }}
        QCheckBox::indicator {{ width: 12px; height: 12px; border: 2px solid {border}; background: {surface}; }}
        QCheckBox::indicator:hover {{ background: {highlight}; }}
        QCheckBox::indicator:checked {{ background: {YELLOW}; border-color: {INK}; image: url("{CHECK.as_posix()}"); }}
        QCheckBox::indicator:disabled {{ background: {disabled}; border-color: {muted}; }}
        QScrollBar:vertical {{ {bar} width: 12px; }}
        QScrollBar:horizontal {{ {bar} height: 12px; }}
        QScrollBar::handle {{ background: {handle}; border: 2px solid {border}; }}
        QScrollBar::handle:vertical {{ min-height: 28px; }}
        QScrollBar::handle:horizontal {{ min-width: 28px; }}
        QScrollBar::handle:hover {{ background: {highlight}; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width: 0px; height: 0px; border: none; background: none; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
        QToolTip {{ background: {surface}; color: {ink}; border: 2px solid {border}; padding: 4px; }}
    """


class PaperCard(QFrame):
    """A Lite card: surface, 2 px outline and a hard shadow down and to the right."""

    def __init__(self, parent=None, palette=None, accent: bool = False):  # GlassCard's signature
        super().__init__(parent)
        self._palette = palette
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        # The shadow lies outside the layout's box, so the card's padding stays even.
        self.setContentsMargins(0, 0, CARD_SHADOW, CARD_SHADOW)

    def paintEvent(self, event):
        card = QRectF(0, 0, self.width() - CARD_SHADOW, self.height() - CARD_SHADOW)
        painter = QPainter(self)
        painter.fillRect(card.translated(CARD_SHADOW, CARD_SHADOW), QColor(self._palette["T_SHADOW"]))
        painter.fillRect(card, QColor(self._palette["T_BORDER"]))
        painter.fillRect(card.adjusted(2, 2, -2, -2), QColor(self._palette["T_BG_LIGHT"]))


class PaperChip(StatusChip):
    """The timer chip as a square, outlined label."""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(self._colors["BORDER"]))
        painter.fillRect(QRectF(self.rect()).adjusted(2, 2, -2, -2), QColor(self._colors["BG_LIGHT"]))


class PaperProgressRow(SetupProgressRow):
    """A thick square bar: yellow while working, green when done, coral on failure."""
    FILLS = {"active": YELLOW, "warn": YELLOW, "ok": GREEN, "fail": CORAL}

    def __init__(self, parent=None, palette=None):
        super().__init__(parent, palette)
        self.progress_bar.radius, self.progress_bar.border_width = 0, 2
        self.progress_bar.setFixedHeight(12)
        self._refresh()

    def _refresh(self):
        super()._refresh()
        colors = self._colors
        self.progress_bar.set_colors(colors["BG_DARKEST"], colors["BORDER"],
                                     self.FILLS.get(self._tone, colors["TEXT_DIM"]))


class PaperButton(QPushButton):
    """A Lite button: it sits on a hard shadow and presses down into it; disabled ones lie flat."""

    def __init__(self, text="", parent=None, *, shadow=INK):
        super().__init__(text, parent)
        self._shadow = QColor(shadow)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        return super().sizeHint() + QSize(BUTTON_SHADOW, BUTTON_SHADOW)

    def minimumSizeHint(self):
        return super().minimumSizeHint() + QSize(BUTTON_SHADOW, BUTTON_SHADOW)

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        body = self.rect().adjusted(0, 0, -BUTTON_SHADOW, -BUTTON_SHADOW)
        painter = QStylePainter(self)
        if self.isEnabled():
            painter.fillRect(body.translated(BUTTON_SHADOW, BUTTON_SHADOW), self._shadow)
            if self.isDown():
                body.translate(BUTTON_SHADOW, BUTTON_SHADOW)
        option.rect = body
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        state = option.state
        if state & QStyle.StateFlag.State_HasFocus and state & QStyle.StateFlag.State_KeyboardFocusChange:
            painter.setPen(QPen(self.palette().color(QPalette.ColorRole.ButtonText), 1, Qt.PenStyle.DotLine))
            painter.drawRect(body.adjusted(4, 4, -5, -5))


def logo(parent, size: int = 36) -> QLabel | None:
    """Lite's own mark, or None when this copy has no LITE-MODE folder."""
    if not LOGO.is_file():
        return None
    renderer = QSvgRenderer(str(LOGO))
    if not renderer.isValid():
        return None
    ratio = 3  # sharp up to 300% display scale
    pixmap = QPixmap(size * ratio, size * ratio)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    label = QLabel(parent)
    label.setPixmap(pixmap)
    label.setFixedSize(size, size)
    label.setAccessibleName("MCU Flasher Lite")
    return label
