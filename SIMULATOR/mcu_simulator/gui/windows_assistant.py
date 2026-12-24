"""MCU Flasher's assistant panel for Windows, with a terminal that looks like this window (gui/assistant_terminal.py)."""

import json
from pathlib import Path

from gui.assistant_terminal import LOOK
from main.core.log_colors import glass_terminal_colors
from main.qt.ai_panel import AIPanel
from main.qt.glass import PageBackdrop, page_backdrop_for, page_surface


class WindowsAssistant(AIPanel):
    def _build_ui(self) -> None:
        super()._build_ui()
        self._backdrop = PageBackdrop(self._embed_container, lambda _numbers: self._publish_look())

    def _launch_command(self, target_dir: str) -> list[str]:
        python, _script, *words = super()._launch_command(target_dir)
        return [python, str(Path(__file__).with_name("assistant_terminal.py")), *words]

    def _publish_font_size(self) -> None:
        super()._publish_font_size()  # the panel calls this just before the terminal starts
        self._publish_look()

    def apply_theme(self, mode: str) -> None:
        super().apply_theme(mode)
        self._publish_look()

    def _publish_look(self) -> None:
        if self._tool_session is None:
            return
        surface = page_surface(self._theme)
        look = {"mode": self._theme, "colors": glass_terminal_colors(self._theme),
                "surface": surface | {"frost": surface["frost"].replace("../assets/", "/")},  # as the helper serves it
                "backdrop": page_backdrop_for(self._embed_container)}
        try:
            (self._tool_session.directory / LOOK).write_text(json.dumps(look), encoding="utf-8")
        except OSError:
            pass  # the terminal is reading it, or closed. The next change writes it again
