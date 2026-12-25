"""Shared look & feel: imports the main app's glass/theme modules.

The simulator lives inside the MCU Flasher checkout, so the frosted-glass
scene, palettes and vector icons come from the very same modules the main
window uses — the two applications can never drift apart visually.
"""

from __future__ import annotations

import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[3]  # the MCU Flasher folder that holds SIMULATOR
for _p in (str(_PROJECT_ROOT), str(_PROJECT_ROOT / "src" / "modules"),
           str(_PROJECT_ROOT / "main")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from main.core.theme import Theme  # noqa: E402  (main app palette)
from main.qt import glass  # noqa: E402  (frosted scene painter)
from sim import host  # noqa: E402

INK = None  # resolved per theme
THEMES = (("Frosted Light", "light"), ("Smoked Dark", "default"),
          ("Solarized", "solarized_dark"))


def saved_settings() -> QSettings:
    return QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "Naph", "MCU Simulator")


def sim_icon() -> QIcon:
    """The Simulator's own icon. Its file holds a drawing for every size, so take a pixmap and never scale one."""
    return QIcon(str(_PROJECT_ROOT / "src" / "assets" / "simulator_icon.ico"))


def application(arguments: list[str]) -> QApplication:
    """The simulator's QApplication. Taskbars and docks give its windows their own button, name and icon."""
    from main.qt import taskbar

    taskbar.use_identity(host.APP_ID, "MCU Simulator", "src/assets/simulator_icon.ico", "SIMULATOR/WINDOWS.exe")
    if host.WINDOWS:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(host.APP_ID)
    app = QApplication(arguments)
    app.setApplicationName("MCU Simulator")
    app.setOrganizationName("Naph")
    app.setDesktopFileName(host.DESKTOP_FILE)
    app.setWindowIcon(sim_icon())
    return app


def saved_theme() -> str:
    mode = saved_settings().value("theme", "light", str)
    return mode if any(mode == value for _, value in THEMES) else "light"


def remember_theme(mode: str) -> bool:
    settings = saved_settings()
    settings.setValue("theme", mode)
    settings.sync()
    return settings.status() == QSettings.Status.NoError


def ink() -> str:
    """Primary readable ink on glass, matching the active theme."""
    light = glass.theme_is_light()
    return "#e8f1fa" if not light else "#1d3346"


def glass_is_light() -> bool:
    return glass.theme_is_light()


def soft_ink() -> str:
    return "#9fb4c8" if not glass.theme_is_light() else "#5b7e8c"


def pane_bg() -> str:
    return Theme.BG_DARK


def map_color() -> QColor:
    """The solid ground under the circuit and the schematic."""
    return QColor("#f4f8fb") if glass_is_light() else QColor(Theme.BG_DARK)


def accent() -> str:
    return getattr(Theme, "CYAN", "#4aa3e8")


def ok_color() -> str:
    return getattr(Theme, "GREEN", "#57c99b")


def warn_color() -> str:
    return getattr(Theme, "YELLOW", "#e8b34a")


def danger_color() -> str:
    return getattr(Theme, "RED", "#f05050")


def busy_color() -> str:
    """Orange, for work that is going on. The palettes' own orange is close to their red on dark glass."""
    return "#bc4c00" if glass_is_light() else "#ffa04d"


def muted_color() -> str:
    return Theme.TEXT_DIM


def rounded_path(x: float, y: float, w: float, h: float, r: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(x, y, w, h, r, r)
    return path


def paint_rounded_panel(p: QPainter, x: float, y: float, w: float, h: float,
                        radius: float, fill: str, border: str,
                        border_alpha: int = 60) -> None:
    """The standard glass-child panel: translucent fill + hairline rim."""
    from PySide6.QtGui import QPen
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(QColor(border, border_alpha), 1))
    p.setBrush(QColor(fill, 180))
    p.drawPath(rounded_path(x, y, w, h, radius))


def mono_font(size: int = 10) -> QFont:
    f = QFont("Mono")
    f.setStyleHint(QFont.StyleHint.Monospace)
    f.setPointSize(size)
    return f


def no_background(w: QWidget) -> None:
    """Glass children paint nothing themselves; the frosted scene shows through."""
    w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    w.setAutoFillBackground(False)


def extra_stylesheet() -> str:
    """Simulator-specific selectors appended to the main app's stylesheet."""
    from main.qt.theme import glass_tokens
    mode = Theme.active_theme
    tokens = glass_tokens(mode)
    ink_col = Theme.TEXT_BRIGHT if glass_is_light() else Theme.TEXT
    return f"""
QLabel#sim-status {{
    color: {ink_col}; background: {tokens['glass']}; border: 1px solid {tokens['rim']};
    border-radius: 10px; padding: 5px 12px;
}}
QLabel[simRole="muted"] {{ color: {Theme.TEXT_DIM}; background: transparent; }}
QLabel[simRole="section"] {{
    color: {Theme.TEXT_DIM}; font-size: 11px; font-weight: 600; background: transparent;
}}
QToolBar#sim-toolbar {{ background: transparent; border: none; padding: 0px; spacing: 6px; }}
QGroupBox[inspected="true"] {{ border: 1px solid {Theme.CYAN}; }}
QWidget#sim-part-card QGroupBox {{ background: transparent; border: none; }}
QListWidget#sim-library {{ background: transparent; border: 0; }}
QListWidget#sim-library::item {{ background: {tokens['well']}; border: 1px solid {tokens['rim']};
    border-radius: 10px; margin: 2px; padding: 5px; color: {ink_col}; }}
QListWidget#sim-library::item:hover, QListWidget#sim-library::item:selected {{ border-color: {Theme.CYAN}; }}
QListWidget#sim-library::item:disabled {{ color: {Theme.TEXT_DIM}; }}
QTabWidget#sim-board-pages {{ background: transparent; }}
QToolButton#sim-build-close {{ background: transparent; border: none; border-radius: 6px; padding: 0; }}
QToolButton#sim-build-close:hover {{ background: {tokens['button_hover']}; }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages QTabBar::tab {{ background: transparent;
    border: 1px solid transparent; border-radius: 8px; padding: 4px 10px; margin: 2px 4px 4px 0;
    color: {Theme.TEXT_DIM}; }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages QTabBar::tab:hover:!selected {{ color: {ink_col};
    background: {tokens['hover']}; }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages QTabBar::tab:selected {{ background: {tokens['selected']};
    color: {ink_col}; }}
QTabWidget#workspace-tabs QTabBar#sim-view-tabs {{ background: {tokens['well']}; border: 1px solid {tokens['rim']};
    border-radius: 12px; }}
QTabWidget#workspace-tabs QTabBar#sim-view-tabs::tab {{ background: transparent; border: 2px solid transparent;
    border-radius: 12px; padding: 2px 12px; margin: 0; color: {Theme.TEXT_DIM}; }}
QTabWidget#workspace-tabs QPushButton#sim-print {{ margin: 0 4px 0 0; padding: 1px 12px; min-height: 0; border-radius: 10px; }}
QTabWidget#workspace-tabs QTabBar#sim-view-tabs::tab:hover:!selected {{ color: {ink_col}; }}
QTabWidget#workspace-tabs QTabBar#sim-view-tabs::tab:selected {{ background: {tokens['selected']};
    border-color: {Theme.CYAN}; color: {ink_col}; }}
QTableWidget#sim-parts-table::item {{ padding: 4px 10px; border: none; }}
QTableWidget#sim-parts-table QHeaderView::section {{ padding: 8px 10px; font-weight: 600; }}
QTabWidget#sim-board-pages::tab-bar {{ left: 10px; }}
QTabBar#sim-board-tabs {{ background: transparent; }}
QScrollArea#sim-board-scroll {{ background: transparent; border: none; }}
QScrollArea#sim-board-scroll QScrollBar:horizontal {{ height: 10px; }}
QTabWidget#workspace-tabs QTabBar#sim-board-tabs::tab {{ padding: 6px 14px; margin: 2px 8px 2px 0; border-radius: 9px;
    border: 1px solid {tokens['rim']}; background: {tokens['well']}; color: {ink_col}; }}
QTabWidget#workspace-tabs QTabBar#sim-board-tabs::tab:selected {{ border: 1px solid {Theme.CYAN};
    background: {tokens['glass']}; color: {ink_col}; }}
QLabel#sim-beta {{ color: {Theme.CYAN}; border: 1px solid {Theme.CYAN}; border-radius: 7px; padding: 0 5px;
    margin: 0 6px 0 2px; font-size: 9px; font-weight: 700; }}
QTabBar#sim-file-tabs {{ background: transparent; }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages QTabBar#sim-file-tabs::tab {{ padding: 4px 10px; margin: 2px 6px 2px 0;
    border-radius: 12px; border: 1px solid {tokens['rim']}; background: {tokens['well']}; color: {ink_col}; }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages QTabBar#sim-file-tabs::tab:hover:!selected {{
    border: 1px solid {Theme.CYAN}; }}
QTabWidget#workspace-tabs QTabWidget#sim-board-pages QTabBar#sim-file-tabs::tab:selected {{
    border: 1px solid {Theme.CYAN}; background: {tokens['glass']}; color: {ink_col}; }}
QGraphicsView#sim-canvas {{ background: transparent; border: none; }}
QWidget#sim-schematic QPushButton[wiringZoom="true"],
QGraphicsView#sim-canvas QPushButton[wiringZoom="true"] {{ padding: 2px; }}
QSpinBox, QDoubleSpinBox {{
    background: {tokens['well']}; color: {Theme.TEXT}; border: 1px solid {tokens['rim']};
    border-radius: 10px; padding: 4px 8px; min-height: 20px;
}}
QSpinBox:focus, QDoubleSpinBox:focus {{ border: 2px solid {Theme.CYAN}; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    width: 0; border: none; }}
"""


def apply_application_theme(app, mode: str = "light") -> str:
    """Apply a palette with the main app's own stylesheet builder and fonts.

    This is the same path `main/mcu_flash_gui.py` takes at startup, so controls,
    tabs, fields, scrollbars and dialogs look identical in both applications.
    """
    from main.core import config  # noqa: F401  Loading it applies MCU Flasher's own theme, so it goes first.
    from main.core.theme import Theme as _Theme
    from main.qt.theme import build_stylesheet, install_no_focus_lines, register_fonts
    from PySide6.QtGui import QFont

    canonical = _Theme.apply_theme(mode)
    register_fonts()
    install_no_focus_lines(app)
    font = QFont("Montserrat", 10)
    font.setStyleHint(QFont.StyleHint.SansSerif)
    app.setFont(font)
    colors = app.palette()  # a formatted Markdown note takes its link colour from here
    colors.setColor(QPalette.ColorRole.Link, QColor(accent()))
    app.setPalette(colors)
    app.setStyleSheet(build_stylesheet(canonical) + extra_stylesheet())
    app.setProperty("mcuAppliedTheme", canonical)
    return canonical


def chip_style() -> str:
    """A small translucent status pill that reads on every palette."""
    from main.qt.theme import glass_tokens
    mode = Theme.active_theme
    tokens = glass_tokens(mode)
    ink_col = Theme.TEXT_BRIGHT if glass_is_light() else Theme.TEXT
    return (
        f"QLabel {{ color: {ink_col}; background: {tokens['glass']};"
        f" border: 1px solid {tokens['rim']}; border-radius: 10px;"
        " padding: 5px 12px; }")


def muted_label_style() -> str:
    return f"QLabel {{ color: {Theme.TEXT_DIM}; background: transparent; }}"


def section_title_style() -> str:
    return (f"QLabel {{ color: {Theme.TEXT_DIM}; background: transparent;"
            " font-size: 11px; font-weight: 600; }")
