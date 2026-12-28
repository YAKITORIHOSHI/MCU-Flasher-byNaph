"""The Simulator's theme: which look is on, and the colors that the rest of the window asks for.

Its controls, icons and shared windows come from MCU Flasher's own modules. ``gui/look.py`` gives those modules the
Simulator's look in this program, so MCU Flasher itself keeps its own.
"""

from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[3]  # the MCU Flasher folder that holds SIMULATOR
for _p in (str(_PROJECT_ROOT), str(_PROJECT_ROOT / "src" / "modules"),
           str(_PROJECT_ROOT / "main")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QIcon, QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from main.core.theme import Theme  # noqa: E402  (main app palette)
from gui import look, palette  # noqa: E402
from sim import host  # noqa: E402

look.install()  # every module here imports this one first, so no window of MCU Flasher's is made before

THEMES = (("Light", palette.LIGHT), ("Dark", palette.DARK))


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
    try:
        from main.qt.sketch_tools.browser import register_preview_scheme
        register_preview_scheme()  # for the Web page of a board. Qt takes it before the application only
    except ImportError:
        pass  # a runtime without Qt WebEngine
    app = QApplication(arguments)
    from main.qt.window_frame import frame_message_boxes
    frame_message_boxes()
    app.setApplicationName("MCU Simulator")
    app.setOrganizationName("Naph")
    app.setDesktopFileName(host.DESKTOP_FILE)
    app.setWindowIcon(sim_icon())
    return app


def saved_theme() -> str:
    """Light or dark. Solarized, a choice until December 2026, was dark."""
    return palette.DARK if saved_settings().value("theme", palette.LIGHT, str) in (palette.DARK, "solarized_dark") else palette.LIGHT


def remember_theme(mode: str) -> bool:
    settings = saved_settings()
    settings.setValue("theme", mode)
    settings.sync()
    return settings.status() == QSettings.Status.NoError


def glass_is_light() -> bool:
    return look.light()


def ink() -> str:
    """The color of ordinary text."""
    return Theme.TEXT


def map_ink() -> str:
    """Words on the map itself, which is white on paper."""
    return look.PAPER["TEXT"] if _paper else Theme.TEXT


def tile_color() -> QColor:
    """The quiet ground behind a picture of a part."""
    return QColor(palette.SURFACES[look.mode()]["well"])


_paper = False


@contextmanager
def on_paper():
    """Draw the circuit for a white page, whichever theme the window has."""
    global _paper
    _paper = True
    try:
        yield
    finally:
        _paper = False


def is_paper() -> bool:
    return _paper


def map_color() -> QColor:
    """The solid ground under the circuit and the schematic."""
    return QColor("#ffffff" if _paper else palette.MAP[look.mode()])


def grid_color() -> QColor:
    """The dots on the map."""
    return QColor(20, 22, 24, 62) if glass_is_light() else QColor(255, 255, 255, 36)


def accent() -> str:
    """What is chosen, pointed at or live. The one color in the window, for small things only."""
    return palette.ACCENT[look.mode()]


def ok_color() -> str:
    return look.PAPER["GREEN"] if _paper else Theme.GREEN


def warn_color() -> str:
    return Theme.YELLOW


def danger_color() -> str:
    return Theme.RED


def busy_color() -> str:
    """Orange, for work that is going on."""
    return Theme.ORANGE


def muted_color() -> str:
    return Theme.TEXT_DIM


def mono_font(size: int = 10) -> QFont:
    f = QFont("Mono")
    f.setStyleHint(QFont.StyleHint.Monospace)
    f.setPointSize(size)
    return f


def no_background(w: QWidget) -> None:
    """The window paints the panel, and what lies on it shows it through."""
    w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    w.setAutoFillBackground(False)


def apply_application_theme(app, mode: str = "light") -> str:
    """Put on the light or the dark look, with MCU Flasher's stylesheet under ours."""
    from main.core import config  # noqa: F401  Loading it applies MCU Flasher's own theme, so it goes first.
    from main.core.theme import Theme as _Theme
    from main.qt.theme import build_stylesheet, install_no_focus_lines, register_fonts

    canonical = _Theme.apply_theme(palette.LIGHT if mode == palette.LIGHT else palette.DARK)
    register_fonts()
    look.register_fonts()
    install_no_focus_lines(app)
    font = QFont(look.FONT, 10)
    font.setFamilies([look.FONT, "Montserrat"])
    font.setStyleHint(QFont.StyleHint.SansSerif)
    app.setFont(font)
    colors = app.palette()  # a formatted Markdown note takes its link colour from here
    colors.setColor(QPalette.ColorRole.Link, QColor(accent()))
    app.setPalette(colors)
    app.setStyleSheet(build_stylesheet(canonical) + look.stylesheet(canonical))
    app.setProperty("mcuAppliedTheme", canonical)
    return canonical
