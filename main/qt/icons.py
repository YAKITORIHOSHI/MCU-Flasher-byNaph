"""Theme-aware Qt rendering of the app-owned SVG action assets."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from PySide6.QtCore import QByteArray, QEvent, QSize, Qt, QRectF, QVariantAnimation
from PySide6.QtGui import QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel, QPushButton, QWidget, QAbstractButton, QTabBar
from main.core.theme import Theme
from src.modules.svg_icons import NAMES, svg_source, action_name
from src.modules.ui_palette import contrast_ratio, readable_foreground

# Retain the public membership contract used by existing action owners.
PATHS = NAMES


APP_ICON = Path(__file__).resolve().parents[2] / "src" / "assets" / "mcu_icon.ico"


def app_icon() -> QIcon:
    """The app's own picture; its file holds a drawing for each size."""
    return QIcon(str(APP_ICON))


def icon(name: str, color: str | None = None, *, size: int = 20) -> QIcon:
    return QIcon(_render_icon(name, color or Theme.TEXT, max(8, min(128, int(size)))))


@lru_cache(maxsize=192)
def _render_icon(name, color, size):
    return _render_svg(svg_source(name, color), size)


def _render_svg(source, size):
    result = QIcon()
    renderer = QSvgRenderer(QByteArray(source.encode()))
    for ratio in (1, 2):
        pixmap = QPixmap(size * ratio, size * ratio)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter, QRectF(0, 0, size, size))
        painter.end()
        result.addPixmap(pixmap)
    return result


def tab_icon_inks(theme_mode: str | None = None) -> tuple[str, str]:
    """(unselected, selected) glyph inks for a tab, each readable on its own surface.

    An unselected tab is translucent glass in the text color; a selected tab is a solid
    chip. In the dark themes that chip is nearly white, so a glyph left in the text
    color vanishes into it. The selected ink always comes from the chip itself.
    """
    from main.qt.theme import get_palette, glass_tokens
    mode = theme_mode or Theme.active_theme
    tokens = glass_tokens(mode)
    chip, chip_ink = tokens["chip"], tokens["chip_ink"]
    if contrast_ratio(chip_ink, chip) < 4.5:
        chip_ink = readable_foreground(chip)
    return get_palette(mode).get("TEXT", Theme.TEXT), chip_ink


class TabCloseButton(QAbstractButton):
    """A painted round close mark: styled native tab primitives can be blank.

    The mark takes its owner tab's ink (the selected chip's or the ordinary tab's),
    sits inset from the tab's rounded edge and turns into a red disc under the
    pointer, so it reads as a target in every theme without moving the label.
    """
    _WIDTH, _HEIGHT, _DISC = 22, 18, 16

    def __init__(self, tabbar):
        super().__init__(tabbar)
        self.setFixedSize(self._WIDTH, self._HEIGHT)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Close terminal tab")
        self.setAccessibleName("Close terminal tab")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.clicked.connect(self._close_tab)

    def sizeHint(self):
        return QSize(self._WIDTH, self._HEIGHT)

    def _close_tab(self):
        bar = self.parentWidget()
        index = bar.tabAt(self.mapTo(bar, self.rect().center()))
        if index >= 0:
            bar.tabCloseRequested.emit(index)

    def event(self, event):
        if event.type() in (QEvent.Type.HoverEnter, QEvent.Type.HoverLeave):
            self.update()
        return super().event(event)

    def paintEvent(self, event):
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QColor, QPen
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bar = self.parentWidget()
        selected = bar.tabAt(self.mapTo(bar, self.rect().center())) == bar.currentIndex()
        inks = bar.close_inks() if hasattr(bar, "close_inks") else tab_icon_inks()
        # The disc sits left of the button's spare pixels, clear of the chip's rounded end.
        disc = QRectF(1, (self.height() - self._DISC) / 2, self._DISC, self._DISC)
        hovered, pressed = self.underMouse(), self.isDown()
        if hovered or pressed:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(196, 43, 50, 240) if pressed else QColor(229, 72, 77, 232))
            painter.drawEllipse(disc)
            ink = QColor("#ffffff")
        else:
            ink = QColor(inks[selected])
            ink.setAlphaF(0.9 if selected else 0.78)
        pen = QPen(ink, 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        center, arm = disc.center(), 3.4
        painter.drawLine(QPointF(center.x() - arm, center.y() - arm), QPointF(center.x() + arm, center.y() + arm))
        painter.drawLine(QPointF(center.x() + arm, center.y() - arm), QPointF(center.x() - arm, center.y() + arm))
        painter.end()


def terminal_tab_rules(theme_mode: str | None = None) -> str:
    """Session-tab chips shared by the Windows and POSIX terminals.

    Selected tabs are solid chips and the others glass, the same as the workspace's
    tool tabs; ClosableTerminalTabs.close_inks() follows these exact surfaces.
    """
    from main.qt.theme import get_palette, glass_tokens
    mode = theme_mode or Theme.active_theme
    pal, glass = get_palette(mode), glass_tokens(mode)
    return f"""
        QTabBar {{ background: transparent; border: none; }}
        QTabBar::tab {{
            background: {glass['button']}; color: {pal.get('TEXT', Theme.TEXT)}; border: 1px solid {glass['rim']};
            border-radius: 9px; padding: 3px 4px 3px 10px; font-family: Consolas, 'Segoe UI', monospace;
            font-size: 11px; font-weight: 600; margin: 2px 5px 2px 0; min-height: 18px;
        }}
        QTabBar::tab:selected {{
            background: {glass['chip']}; color: {glass['chip_ink']}; border: 1px solid {glass['chip']};
        }}
        QTabBar::tab:hover:!selected {{
            background: {glass['button_hover']}; color: {pal.get('TEXT_BRIGHT', Theme.TEXT)};
        }}
    """


class ClosableTerminalTabs(QTabBar):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.currentChanged.connect(self._refresh_close_buttons)

    def close_inks(self) -> tuple[str, str]:
        """(unselected, selected) close-mark inks for the chips terminal_tab_rules paints."""
        return tab_icon_inks()

    def _refresh_close_buttons(self, _index):
        for index in range(self.count()):
            button = self.tabButton(index, QTabBar.ButtonPosition.RightSide)
            if button is not None:
                button.update()

    def tabInserted(self, index):
        super().tabInserted(index)
        old = self.tabButton(index, QTabBar.ButtonPosition.RightSide)
        self.setTabButton(index, QTabBar.ButtonPosition.RightSide, TabCloseButton(self))
        if old is not None:
            old.deleteLater()


def tab_icon(name: str, size: int = 20) -> QIcon:
    """A selected tab is a solid chip, so its icon needs that chip's ink instead of the text color.

    Qt paints a selected tab's icon in QIcon.State.On and the others in State.Off.
    """
    ink, selected_ink = tab_icon_inks()
    return _tab_icon(name, ink, selected_ink, size)


@lru_cache(maxsize=48)
def _tab_icon(name, ink, selected_ink, size):
    result = QIcon()
    extent = QSize(size, size)
    for state, color in ((QIcon.State.Off, ink), (QIcon.State.On, selected_ink)):
        rendered = icon(name, color, size=size)
        for ratio in (1, 2):
            result.addPixmap(rendered.pixmap(extent, ratio), QIcon.Mode.Normal, state)
    return result


@lru_cache(maxsize=96)
def _button_icon(name, active, disabled, size):
    """One shared multi-state icon per name, ink pair and size."""
    result = QIcon()
    extent = QSize(size, size)
    for mode, color in ((QIcon.Mode.Normal, active), (QIcon.Mode.Active, active),
                        (QIcon.Mode.Disabled, disabled), (QIcon.Mode.Selected, active)):
        rendered = icon(name, color, size=size)
        for ratio in (1, 2):
            pixmap = rendered.pixmap(extent, ratio)
            result.addPixmap(pixmap, mode, QIcon.State.Off)
            result.addPixmap(pixmap, mode, QIcon.State.On)
    return result


def _ink(widget, role, background, group=QPalette.ColorGroup.Active):
    palette = widget.palette()
    color = palette.color(group, role).name()
    brush = palette.brush(group, background)
    surface = brush.color()
    # Glass says nothing about the pixels behind it, and a gradient brush has no color at all.
    if brush.style() != Qt.BrushStyle.SolidPattern or surface.alpha() < 255:
        return color
    surface = surface.name()
    return color if contrast_ratio(color, surface) >= 3 else readable_foreground(surface)


class ActionButton(QPushButton):
    """Text and SVG are independent; compact controls keep accessible names."""

    def __init__(self, text="", parent=None, *, icon_name=""):
        super().__init__(parent)
        self._icon_name = icon_name
        self._explicit_icon = bool(icon_name)
        self._action_name = str(text)
        self._refreshing_icon = False
        self.setIconSize(QSize(16, 16))
        self.setText(text)

    def set_icon(self, name):
        if name not in NAMES:
            raise ValueError(f"Unknown action icon: {name}")
        self._icon_name = name
        self._explicit_icon = True
        self.refresh_icon()

    def setObjectName(self, name):
        super().setObjectName(name)
        candidate = name.removeprefix("btn-")
        if candidate in NAMES:
            self.set_icon(candidate)

    def setText(self, text):
        label = str(text).strip()
        candidate = action_name(label)
        if candidate and not getattr(self, "_explicit_icon", False):
            self._icon_name = candidate
        if label:
            self._action_name = label
        super().setText(label)
        self.setAccessibleName(getattr(self, "_action_name", "") or
                               getattr(self, "_icon_name", "").replace("_", " ").capitalize())
        self.refresh_icon()

    def refresh_icon(self):
        name = getattr(self, "_icon_name", "")
        if not name or getattr(self, "_refreshing_icon", False):
            return
        # Style, palette and enabled events are frequent and rarely change the ink.
        key = (name, _ink(self, QPalette.ColorRole.ButtonText, QPalette.ColorRole.Button, QPalette.ColorGroup.Active),
               _ink(self, QPalette.ColorRole.ButtonText, QPalette.ColorRole.Button, QPalette.ColorGroup.Disabled),
               self.iconSize().width())
        if key == getattr(self, "_icon_key", None):
            return
        self._icon_key = key
        self._refreshing_icon = True
        try:
            self.setIcon(_button_icon(*key))
        finally:
            self._refreshing_icon = False

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.PaletteChange,
                            QEvent.Type.ApplicationPaletteChange, QEvent.Type.EnabledChange):
            self.refresh_icon()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_icon()


class IconLabel(QLabel):
    """A painted SVG beside literal text, with no glyph in selected/copied text."""

    def __init__(self, text="", parent=None, *, icon_name=""):
        if isinstance(text, QWidget):
            parent, text = text, ""
        super().__init__(str(text), parent)
        self._icon_name = ""
        if icon_name:
            self.set_icon(icon_name)

    def set_icon(self, name):
        if name and name not in NAMES:
            raise ValueError(f"Unknown label icon: {name}")
        if name and not self.text():
            self.setAccessibleName(name.replace("_", " ").capitalize())
        if name == self._icon_name:
            return
        self._icon_name = name
        self.setIndent(22 if name else 0)
        self.setMinimumWidth(22 if name else 0)
        self.updateGeometry()
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        name = getattr(self, "_icon_name", "")
        if name:
            painter = QPainter(self)
            group = QPalette.ColorGroup.Active if self.isEnabled() else QPalette.ColorGroup.Disabled
            color = _ink(self, QPalette.ColorRole.WindowText, QPalette.ColorRole.Window, group)
            x = max(2, (self.width() - 16) // 2) if not self.text() and self.alignment() & Qt.AlignmentFlag.AlignHCenter else 2
            icon(name, color, size=16).paint(painter, x, max(0, (self.height() - 16) // 2), 16, 16)
            painter.end()


_CLOUD_UPLOAD_STEPS = 16


@lru_cache(maxsize=96)
def _cloud_upload_frame(color: str, frame: int) -> QIcon:
    progress = frame / _CLOUD_UPLOAD_STEPS
    offset = -4.5 * progress
    opacity = min(1.0, 5.0 * (1.0 - progress))
    source = svg_source("cloud", color).replace('id="upload-arrow"',
                                               f'id="upload-arrow" transform="translate(0 {offset:.3f})" opacity="{opacity:.3f}"')
    return _render_svg(source, 16)


class SketchStatusIcon(IconLabel):
    """Keep the project glyph fixed while the linked cloud's arrow rises."""

    def __init__(self, parent):
        super().__init__(parent=parent)
        self._linked = False
        self._pushing = False
        self._animation = QVariantAnimation(self)
        self._animation.setStartValue(0)
        self._animation.setEndValue(_CLOUD_UPLOAD_STEPS)
        self._animation.setDuration(1000)
        self._animation.setLoopCount(-1)
        self._animation.valueChanged.connect(self._show_upload_frame)
        self.refresh_icon()

    def set_cloud_state(self, linked: bool, pushing: bool) -> None:
        state = linked, linked and pushing
        if state == (self._linked, self._pushing):
            return
        self._linked, self._pushing = state
        self.setAccessibleDescription("Saving this sketch to the cloud" if self._pushing else "")
        self._sync_animation()

    def _sync_animation(self) -> None:
        from main.qt.motion import motion_enabled

        if self._pushing and self.isVisible() and motion_enabled():
            if self._animation.state() != QVariantAnimation.State.Running:
                self._animation.start()
        else:
            self._animation.stop()
        self.refresh_icon()

    def _show_upload_frame(self, frame: int) -> None:
        if self._pushing:
            self.setPixmap(_cloud_upload_frame(Theme.TEXT, frame).pixmap(16, 16))

    def refresh_icon(self) -> None:
        if self._pushing:
            animated = self._animation.state() == QVariantAnimation.State.Running
            self._show_upload_frame(self._animation.currentValue() if animated else _CLOUD_UPLOAD_STEPS // 2)
        else:
            self.setPixmap(icon("cloud" if self._linked else "project").pixmap(16, 16))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_animation()

    def hideEvent(self, event) -> None:
        self._animation.stop()
        super().hideEvent(event)
