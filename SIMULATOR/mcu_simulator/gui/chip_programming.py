"""How an ATtiny gets its program: the chip's own page in the MCU tab, and the uploads through an Arduino Uno.

A bare chip has no USB. So its sketch is written and uploaded at the Uno that works as the programmer, as on a bench.
"""

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from gui import board_sketches, theme
from sim.avr.machine import UNO_GROUND, UNO_RESET, UNO_VCC
from sim.firmware import FirmwareError, load_firmware
from sim.isp import WIRES
from sim.pinhub import MCU, board_pin

ISP_SKETCH = Path(__file__).resolve().parents[1] / "assets/ArduinoISP/ArduinoISP.ino"
NO_UNO = "Place an Arduino Uno R3 on the map first. It works as the programmer."


def wired(window, uno, chip) -> list[bool]:
    """Whether each of the four programming wires is there."""
    net = lambda uid, pin: window.engine.hub.term_net.get((MCU, board_pin(uid, pin)))
    return [net(uno, pin) is not None and net(uno, pin) == net(chip, UNO_RESET if leg is None else leg)
            for _, pin, _, leg in WIRES]


def programmer(window, chip):
    """The Uno that programs this chip: the one with the most wires to it, or else the one that is open."""
    unos = [uid for uid, board in window.scene.boards.items() if board.board_key == "uno"]
    return max(unos, key=lambda uid: (sum(wired(window, uid, chip)), uid == window._active_board), default=None)


def steps(window, chip) -> list[tuple[bool, str]]:
    """What an upload needs, and whether it is there."""
    uno = programmer(window, chip)
    board, program = window.scene.boards.get(uno), window._programs.get(uno)
    wires = wired(window, uno, chip) if board else [False] * len(WIRES)
    with window.engine_thread.lock:
        engine = window.engine
        power = engine.board_power if engine.live else engine.planned_power(
            {uid for uid, item in window.scene.boards.items() if item.usb_enabled})
    return [(board is not None and board.usb_enabled, "Arduino Uno R3 with its USB cable plugged in"),
            (program is not None and "STK_INSYNC" in (program.active and program.running_source
                                                     or program.sketch.current_code()).text, "ArduinoISP sketch on the Uno"),
            *((ok, f"Wire {pin} of the Uno to {leg}") for ok, (pin, _, leg, _) in zip(wires, WIRES)),
            (chip in power and power[chip].ready, "Power at VCC and GND, such as the Uno's 5V and GND")]


def holds(window, uid) -> str:
    """What is in the chip's memory, in words."""
    program = window._programs[uid]
    if program.inherited:
        return "Its sketch, as in the project from before"
    if not program.image:
        return "Empty. Upload a sketch through an Arduino Uno"
    source = program.running_source
    if source is None:
        return f"A program of {len(program.image)} bytes"
    changed = source != program.sketch.current_code()
    return f"{source.name}, {len(program.image)} bytes" + (" (the sketch has changes that are not uploaded)" if changed else "")


class ChipPage(QWidget):
    """The Program page of an ATtiny. It takes the place of Sketch, Build and Serial, which a bare chip does not have."""

    isp_wanted, sketch_wanted = Signal(), Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        theme.no_background(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)
        self.title, self.memory = QLabel(), QLabel()
        self.title.setProperty("simRole", "section")
        self.memory.setWordWrap(True)
        intro = QLabel("A bare chip has no USB. An Arduino Uno R3 writes its program over four wires, as on a real bench, "
                       "and the chip keeps it without power.")
        note = QLabel("With real parts, put 10 µF between RESET and GND of the Uno after ArduinoISP is on it, so that an upload does not "
                      "restart it. A new chip runs at 1 MHz until Burn Bootloader has set it to 16 MHz, which is done here already.")
        for label in (intro, note):
            label.setProperty("simRole", "muted")
            label.setWordWrap(True)
        self._rows = QGridLayout()
        self._rows.setHorizontalSpacing(10)
        self._rows.setVerticalSpacing(6)
        self._rows.setColumnStretch(1, 1)
        self._labels = []
        self.isp_button, self.sketch_button = QPushButton("Put ArduinoISP on the Uno"), QPushButton("Open its sketch at the Uno")
        self.sketch_button.setProperty("look", "key")
        self.isp_button.setToolTip("Give the Uno Arduino's own programmer sketch. The sketch it has now stays in the project.")
        self.sketch_button.setToolTip("Write this chip's sketch and upload it through the Uno.")
        self.isp_button.clicked.connect(self.isp_wanted)
        self.sketch_button.clicked.connect(self.sketch_wanted)
        for widget in (self.title, self.memory, intro):
            layout.addWidget(widget)
        layout.addLayout(self._rows)
        layout.addWidget(self.isp_button)
        layout.addWidget(self.sketch_button)
        layout.addWidget(note)
        layout.addStretch(1)
        self._shown = None

    def refresh(self, window, uid) -> None:
        found = steps(window, uid)
        uno = programmer(window, uid)
        shown = window.scene.boards[uid].title, holds(window, uid), found, uno, window._compiling, theme.Theme.active_theme
        if shown == self._shown:
            return
        self._shown = shown
        self.title.setText(f"Program of {shown[0]}")
        self.memory.setText(shown[1])
        for index, (done, text) in enumerate(found):
            if index == len(self._labels):
                self._labels.append((QLabel(), QLabel()))
                for column, label in enumerate(self._labels[index]):
                    self._rows.addWidget(label, index, column, Qt.AlignmentFlag.AlignTop)
                self._labels[index][1].setWordWrap(True)
            mark, label = self._labels[index]
            mark.setText("●" if done else "○")
            mark.setStyleSheet(f"background: transparent; color: {theme.ok_color() if done else theme.muted_color()};")
            label.setText(text)
            label.setAccessibleName(f"{text}: {'done' if done else 'missing'}")
        self.isp_button.setEnabled(uno is not None and not found[1][0] and not window._compiling)
        self.sketch_button.setEnabled(uno is not None)


class TargetRow(QWidget):
    """Above an Uno's sketch while there is an ATtiny: for which of them the sketch is, as the board menu of the Arduino IDE."""

    chosen = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        theme.no_background(self)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        label = QLabel("Upload to")
        label.setProperty("simRole", "section")
        self.combo = QComboBox()
        self.combo.setAccessibleName("Upload to")
        self.combo.setToolTip("Write and upload the sketch of the Uno itself, or of a chip that the Uno programs.")
        layout.addWidget(label)
        layout.addWidget(self.combo, 1)
        self.combo.activated.connect(lambda index: self.chosen.emit(self.combo.itemData(index)))
        self.hide()

    def show_targets(self, rows, current) -> None:
        with QSignalBlocker(self.combo):
            if [(self.combo.itemData(index), self.combo.itemText(index)) for index in range(self.combo.count())] != rows:
                self.combo.clear()
                for uid, text in rows:
                    self.combo.addItem(text, uid)
            self.combo.setCurrentIndex(max(0, self.combo.findData(current)))


class ChipUploads:
    """The uploads that wait and the one that runs. They go one after the other, because the Uno has one USB port."""

    def __init__(self, window):
        self.window, self.waiting, self.current = window, [], None
        window.bridge.chip_upload.connect(self._told)
        window.bridge.programmed.connect(self._programmed)

    def begin(self, *, started=False) -> None:
        """Send the next finished build. The Uno has to run its sketch for that, so a stopped circuit starts first."""
        window = self.window
        if self.current is not None or not self.waiting:
            return
        chip = self.waiting[0]
        uno = programmer(window, chip)
        problem = (NO_UNO if uno is None else "" if window.scene.boards[uno].usb_enabled
                   else "The USB cable of the Uno is out. Plug it in.")
        if not problem and not window.engine.runs(uno):
            if not started:
                window._request_run(window.scene.boards)  # it comes back here once everything runs
                return
            problem = "The Uno does not run. " + window.scene.boards[uno].power_note
        self.current = self.waiting.pop(0), uno
        program = window._programs[chip]
        program.compiled = "upload"
        program.sketch._append(f"\nUploading through {window.scene.boards[uno].title if uno else 'an Arduino Uno'}\n")
        try:
            image, _ = load_firmware(program.build.path, window.scene.boards[chip].avr.FLASH_BYTES)
        except (FirmwareError, OSError) as exc:
            problem = problem or str(exc)
        if problem:
            self._told(chip, "", problem, False)
            return
        flash = bytes(image).rstrip(b"\xff")
        window.engine.post(lambda: window.engine.program_chip(uno, chip, flash))
        window._update_controls()

    def check(self) -> None:
        """The Uno may have stopped in the middle."""
        if self.current is not None and not self.window.engine.runs(self.current[1]):
            self._told(self.current[0], "", "The Uno stopped.", False)

    def cancel(self) -> None:
        self.waiting.clear()
        if self.current is not None:
            chip, _ = self._leave()
            if (program := self.window._programs.get(chip)) is not None:
                program.compiled = "stopped"
                program.sketch._append("Upload stopped.\n")

    def _leave(self):
        (chip, uno), self.current = self.current, None
        self.window.engine.post(lambda: self.window.engine.drop_upload(uno))
        return chip, uno

    def _programmed(self, uid, flash) -> None:
        """The chip came out of reset with another program, from this window or from a sketch that programs chips."""
        if (program := self.window._programs.get(uid)) is not None:
            ours = self.current is not None and self.current[0] == uid
            program.image, program.inherited = flash.rstrip(b"\xff"), False
            program.running_source = program.build.source if ours and program.build else None
            self.window._update_window_title()

    def _told(self, chip, line, problem, done) -> None:
        window, program = self.window, self.window._programs.get(chip)
        if self.current is None or self.current[0] != chip or program is None:
            return
        if line:
            program.sketch._append(f"{line}\n")
        if not (problem or done):
            return
        self._leave()
        program.compiled = "refused" if problem else "programmed"
        program.sketch._append(f"\nUpload failed. {problem}\n" if problem
                               else f"\nUploaded to {window.scene.boards[chip].title}. It runs its new program.\n")
        if problem:
            window._failed_builds.append(chip)
            if not window.assistant.working:  # it reads the console itself
                window._open_build_console(chip)
        self.begin()
        window._update_controls()


def put_isp_sketch(window, chip) -> None:
    """Give the Uno Arduino's programmer sketch, or the project's own copy of it. What it had stays in the project."""
    uno = programmer(window, chip)
    if window._programs[uno].sketch.files.folder is not None and window._programs[uno].sketch.files.folder.root.name == ISP_SKETCH.stem:
        pass  # it only has to run
    elif ISP_SKETCH.stem in (window._folder.names() if window._folder is not None else ()):
        board_sketches._use(window, uno, ISP_SKETCH.stem)
    elif problem := board_sketches.add_copy(window, uno, ISP_SKETCH):
        window._programs[uno].sketch._append(f"\n{problem}\n")
    if window._programs[uno].active:
        window._request_run((uno,), upload=True)
