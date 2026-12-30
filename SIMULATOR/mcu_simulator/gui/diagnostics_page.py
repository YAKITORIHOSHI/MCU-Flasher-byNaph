"""The view Diagnostics beside the circuit: what will not run, and what would burn, each with a way to fix it.

``sim/diagnostics.py`` finds everything on a thread of its own, a moment after the last change of a stopped circuit. While
the circuit runs, the page also has what the engine warns about."""

import threading
import time
from collections import defaultdict

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from gui import theme
from gui.schematic_view import references
from sim.diagnostics import ERROR, WARNING, Finding, counts, diagnose, plan

WAIT = 500        # milliseconds after the last change of the circuit, so that a drag or an assistant is not followed step by step
MOST_ROWS = 150   # that are made at once
HEADINGS = {ERROR: "Errors", WARNING: "Warnings"}


def _color(severity) -> str:
    return theme.danger_color() if severity == ERROR else theme.warn_color()


class Checker(QObject):
    """Runs the checks beside the window. A newer circuit ends a check that is still at work."""

    done = Signal(list)
    _ended = Signal(int, object)

    def __init__(self, window):
        super().__init__(window)
        self._window, self._turn, self._busy = window, 0, False
        self._again = self._missed = False
        self.findings: list[Finding] = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(WAIT)
        self._timer.timeout.connect(self._begin)
        self._ended.connect(self._take)

    @property
    def waiting(self) -> bool:
        return self._busy or self._timer.isActive()

    def changed(self) -> None:
        """The circuit is another one now."""
        self._turn += 1
        self._timer.start()

    def plan(self):
        window = self._window
        with window.engine_thread.lock:
            usb = [uid for uid, board in window.scene.boards.items() if board.usb_enabled]
            return plan(window.engine, usb, references(window.scene))

    def now(self) -> list[Finding]:
        """The findings of the circuit as it is, for whoever cannot wait."""
        self._timer.stop()
        self._turn += 1
        self._show(diagnose(self.plan()))
        return self.findings

    def _begin(self) -> None:
        if self._busy:
            self._again = True
            return
        if self._window.engine.live:
            self._missed = True  # it cannot change while it runs, so this is a circuit that was opened and played at once
            return
        self._busy, turn, circuit = True, self._turn, self.plan()

        def cancelled():
            time.sleep(.001)  # the window goes first
            return turn != self._turn

        def work():
            try:
                found = diagnose(circuit, cancelled)
            except Exception as error:  # noqa: BLE001  A circuit that it does not understand must not stop the window.
                print(f"Diagnostics: {type(error).__name__}: {error}")
                found = None
            try:
                self._ended.emit(turn, found)
            except RuntimeError:
                pass  # the window closed meanwhile

        threading.Thread(target=work, name="diagnostics", daemon=True).start()

    def _take(self, turn, found) -> None:
        self._busy = False
        if turn == self._turn and found is not None:
            self._show(found)
        if self._again:
            self._again = False
            self._begin()

    def _show(self, found) -> None:
        self.findings = found
        self.done.emit(found)

    def stopped(self) -> None:
        if self._missed and not self._window.engine.live:
            self._missed = False
            self.changed()

    def close(self) -> None:
        self._turn += 1
        self._timer.stop()


class _Row(QFrame):
    """One finding: a dot, its code, what is wrong, and what to do."""

    def __init__(self, page, finding, names):
        super().__init__()
        self.finding = finding
        self.setObjectName("sim-finding")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Show it on the circuit")
        self._page = page
        color = _color(finding.severity)
        line = QHBoxLayout(self)
        line.setContentsMargins(12, 10, 12, 10)
        line.setSpacing(10)
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {color}; background: transparent;")
        line.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(3)
        top = QHBoxLayout()
        code = QLabel(finding.code)
        code.setFont(theme.mono_font(9))
        code.setStyleSheet(f"color: {color}; background: transparent;")
        code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top.addWidget(code)
        top.addStretch(1)
        owner = QLabel(names.get(finding.owner, ""))
        owner.setProperty("simRole", "muted")
        top.addWidget(owner)
        words.addLayout(top)
        words.addWidget(self._text(finding.text))
        words.addWidget(self._text(f'<span style="color: {theme.ok_color()}">Fix</span>&nbsp; {_plain(finding.fix)}', rich=True))
        self._more = self._text(finding.more, muted=True)
        self._more.hide()
        words.addWidget(self._more)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        name = names.get(finding.owner, "it")
        self.buttons = {}
        for shown, label, act in ((finding.wires, "Wire it", page.wire), (finding.remove, "Delete the wire", page.unwire),
                                  (finding.drop, f"Delete {name}", page.drop)):
            if shown:
                button = self.buttons[label] = QPushButton(label)
                button.setProperty("look", "quiet")
                button.setEnabled(page.editable)
                button.setToolTip("" if page.editable else "Pause or stop the simulation to change the circuit.")
                button.clicked.connect(lambda _=False, act=act: act(finding))
                buttons.addWidget(button)
        if finding.more:
            guide = self.buttons["Guide"] = QPushButton("Guide")
            guide.setProperty("look", "quiet")
            guide.setCheckable(True)
            guide.toggled.connect(self._more.setVisible)
            buttons.addWidget(guide)
        buttons.addStretch(1)
        words.addLayout(buttons)
        line.addLayout(words, 1)

    @staticmethod
    def _text(text, *, rich=False, muted=False):
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.RichText if rich else Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        if muted:
            label.setProperty("simRole", "muted")
        return label

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self._page.show_owner(self.finding)


def _plain(text) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;")


class DiagnosticsPage(QWidget):
    counted = Signal(int, int)

    def __init__(self, window, parent=None):
        super().__init__(parent)
        theme.no_background(self)
        self._window = window
        self.checker = Checker(window)
        self.checker.done.connect(lambda _found: self.refresh())
        self._live: tuple = ()
        self._shown = None
        page = QVBoxLayout(self)
        page.setContentsMargins(8, 8, 8, 8)
        page.setSpacing(8)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.chips = {}
        for severity, heading in HEADINGS.items():
            chip = self.chips[severity] = QPushButton(f"{heading} 0")
            chip.setCheckable(True)
            chip.setChecked(True)
            chip.setProperty("look", "quiet")
            chip.setToolTip(f"Show or hide the {heading.lower()}")
            chip.toggled.connect(lambda _on: self.refresh(force=True))
            bar.addWidget(chip)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by code, part or text")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _text: self.refresh(force=True))
        bar.addWidget(self.search, 1)
        self.group = QCheckBox("Group by severity")
        self.group.setChecked(True)
        self.group.toggled.connect(lambda _on: self.refresh(force=True))
        bar.addWidget(self.group)
        self.total = QLabel()
        self.total.setProperty("simRole", "muted")
        bar.addWidget(self.total)
        page.addLayout(bar)
        self._area = QScrollArea()
        self._area.setWidgetResizable(True)
        self._area.setFrameShape(QFrame.Shape.NoFrame)
        self._area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        theme.no_background(self._area)
        page.addWidget(self._area, 1)
        self.rows: list[_Row] = []

    @property
    def editable(self) -> bool:
        return self._window.scene.editable

    @property
    def findings(self) -> list[Finding]:
        return [*self._live, *self.checker.findings]

    def watch(self, alerts, names) -> None:
        """What the running engine warns about. Without its readings, which change all the time and would move the page."""
        if not alerts and not self._live:
            return
        live = tuple(Finding(ERROR if broken or title.startswith(("Burning", "Short")) else WARNING,
                             "E_DAMAGED" if broken else "E_BURNING" if title.startswith("Burning") else "W_NOW", uid,
                             f"{names.get(uid, 'A part')} right now: {title.removeprefix('Burning · ').lower()}.",
                             "Correct the circuit and press Reset." if broken else "Stop, and correct the circuit.")
                     for uid, (title, _message, broken) in sorted(alerts.items(), key=str))
        if live != self._live:
            self._live = live
            self.refresh()

    def refresh(self, *, force=False) -> None:
        self.checker.stopped()
        found = self.findings
        errors, warnings = counts(found)
        self.counted.emit(errors, warnings)
        for severity, number in ((ERROR, errors), (WARNING, warnings)):
            self.chips[severity].setText(f"{HEADINGS[severity]} {number}")
        if not self.isVisible():
            self._shown = None
            return
        state = found, self.editable, theme.Theme.active_theme, references(self._window.scene)
        if state == self._shown and not force:
            return
        self._shown = state
        self._fill(found, state[-1])

    def _fill(self, found, names) -> None:
        words = self.search.text().casefold().split()
        wanted = [finding for finding in found if self.chips[finding.severity].isChecked() and all(
            word in f"{finding.code} {names.get(finding.owner, '')} {finding.text} {finding.fix}".casefold() for word in words)]
        self.total.setText(f"{len(wanted)} shown")
        sheet = QWidget()
        theme.no_background(sheet)
        column = QVBoxLayout(sheet)
        column.setContentsMargins(0, 0, 4, 0)
        column.setSpacing(6)
        self.rows = []
        groups = defaultdict(list)
        for finding in wanted[:MOST_ROWS]:
            groups[finding.severity if self.group.isChecked() else None].append(finding)
        for severity, some in groups.items():
            if severity is not None:
                heading = QLabel(f"{HEADINGS[severity]} ({len(some)})")
                heading.setProperty("simRole", "section")
                column.addWidget(heading)
            for finding in some:
                row = _Row(self, finding, names)
                self.rows.append(row)
                column.addWidget(row)
        if not wanted:
            note = QLabel("Nothing matches this filter." if found else "No problems found. Every part has what it needs to run."
                          if self._window.scene.boards or self._window.scene.part_items else "This circuit has no components yet.")
            note.setProperty("simRole", "muted")
            note.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(note, 1)
        column.addStretch(1)
        column.addSpacing(56)  # the card of the builds lies over the lower left corner
        place = self._area.verticalScrollBar().value()
        rim, ground = QColor(theme.ink()), theme.tile_color().name()
        rim.setAlpha(28)
        sheet.setStyleSheet(f"QFrame#sim-finding {{ background: {ground}; border-radius: 10px; "
                            f"border: 1px solid rgba({rim.red()}, {rim.green()}, {rim.blue()}, {rim.alpha()}); }}")
        self._area.setWidget(sheet)
        for widget in (sheet, self._area.viewport()):  # setWidget() gives it a background of its own
            theme.no_background(widget)
        QTimer.singleShot(0, self, lambda: self._area.verticalScrollBar().setValue(place))

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    # ── what the buttons do ──────────────────────────────────────────────────
    def show_owner(self, finding) -> None:
        self._window.show_on_circuit(finding.owner, finding.remove)

    def wire(self, finding) -> None:
        for source, target in finding.wires:
            self._window.scene.wire_terminals(source, target)

    def unwire(self, finding) -> None:
        uid = self._window.scene.wire_between(*finding.remove)
        if uid is not None:
            self._window.scene.remove_wire(uid)

    def drop(self, finding) -> None:
        self._window._delete_part(finding.owner)
