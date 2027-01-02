"""The Simulator's main window."""

from __future__ import annotations

import os
import threading
import time
from functools import partial
from collections import Counter, defaultdict, deque
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import (QDate, QEvent, QObject, QPoint, QPointF, QRect, QSize, Qt, QSignalBlocker, QThreadPool, QTimer,
                            Signal)
from PySide6.QtGui import QAction, QCursor, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QPushButton, QSizePolicy, QSplitter, QStackedWidget, QTabBar, QTabWidget, QVBoxLayout, QWidget)

from gui import board_sketches, schematic, theme
from gui.about import BrandMark, show_about, show_tickets
from gui.assistant import AssistantPage
from gui.autosave import SECONDS as AUTOSAVE_SECONDS, AutoSave
from gui.board_tabs import BoardTabs
from gui.build_status import BuildCard, BuildNotice
from gui.canvas_items import DATA_RGB, BoardItem, PartItem
from gui.chip_programming import ChipPage, ChipUploads, TargetRow, holds, programmer, put_isp_sketch
from gui.circuit_canvas import CircuitScene, CircuitView
from gui.map_surface import MapSurface, find_card
from gui.component_library import ComponentLibrary
from gui.diagnostics_page import DiagnosticsPage
from gui.drawer import Drawer
from gui.drawing_tools import DrawingTools
from gui.esp_session import EspSession
from gui.inspector import BoardPanel, NoBoard, boards_by_part
from gui.note_items import ImageItem, copied_picture, picture_text
from gui.panels import EmptyNote, PartsPanel, PropertyDialog, SerialPanel
from gui.part_card import PartCard
from gui.parts_table import PartsTable
from gui.pc_camera import PcCamera
from gui.pins_panel import PinsPanel, pin_connections
from gui.printout import PrintDialog, exports_folder, free_name, save_pdf
from gui.projects import GHOST, CloudDialog, Project, ProjectPicker, SaveProject, cloud_service, new_project, open_project
from gui.schematic_editor import HINT as SCHEMATIC_HINT, SchematicCanvas
from gui.schematic_view import CircuitSchematic, drawn_from, references
from gui.sketch_project import BoardSketch, GhostFolder, ProjectFolder, Sketch
from gui.top_bar import ThemeToggle, TopBar, dock_icon
from gui.trigger_keys import TriggerKeys
from gui.uno_sketch import ArduinoSketchPanel, BuiltSketch, empty_sketch
from gui.web_page import WebPage, is_web_app, server_ports
from gui.wire_routes import PITCH
from gui.wireless import open_board_page
from main.core.cloud_sketch_service import read_project_link
from main.core.constants import MONITOR_BAUD_RATES
from main.core.simulator_link import listen_for_flasher
from main.qt.garbage_collection import install_gui_garbage_collector
from main.qt.icons import icon
from main.qt.signals import signals
from main.qt.sketch_tools.wiring_theme import drawing_theme
from main.qt.window_frame import FramedWindow, TitleBar, frame_window
from sim.avr.machine import ATmega328P, UNO_VCC
from sim.engine import EngineThread, SimulatorEngine
from sim.esp_link import Air
from sim.firmware import FirmwareError
from sim.host import note_crash
from sim.light import DataLight
from sim.own_core import OwnCoreEngine
from sim.part_files import PartFiles
from sim.parts import create_part
from sim.parts.basic import ResistorPart
from sim.parts.integrated import SUPPLIES
from sim.parts.meter import MultimeterPart
from sim.parts.storage import CardSlot
from sim.parts.wireless import WIRELESS
from sim.pinhub import MCU, board_pin
from sim.power import BoardPower
from sim.uart import rate_name, received

SPEEDS = (("0.05×", 0.05), ("0.1×", 0.1), ("0.25×", 0.25), ("0.5×", 0.5),
          ("Full speed", 1.0))
DEFAULT_SPEED_INDEX = 4
CARD_RESTS = 30  # days that the processor draws the map after two starts in a row that ended before the graphics card had drawn it


@dataclass
class _BoardProgram:
    key: str
    sketch: ArduinoSketchPanel
    serial: SerialPanel
    esp: EspSession | None
    build: BuiltSketch | None = None
    image: Path | bytes | None = None  # what is loaded. For an ATtiny it is the program in its memory
    inherited: bool = False  # an ATtiny from an older project, which gets its sketch without an upload on Play
    running_source: Sketch | None = None
    active: bool = False
    paused: bool = False
    compiled: str = ""  # how its last build went, a key of build_status.STATES
    replaced: object = None  # the folder of the untouched sketch that a copied one took the place of
    baud: float | None = None  # of an Uno's serial port. An ESP32 keeps its own in esp.rates
    tx_light: DataLight = field(default_factory=DataLight)
    rx_light: DataLight = field(default_factory=DataLight)
    web: WebPage | None = None  # while its sketch is a web app


class EngineBridge(QObject):
    """Marshals engine-thread activity onto the Qt main thread."""

    baud = Signal(str, int)
    reset = Signal(str, str)
    power_changed = Signal()
    brownout = Signal(str)
    chip_upload = Signal(str, str, str, bool)
    programmed = Signal(str, bytes)
    drive = Signal(str, object)  # what the circuit does to the pins of an ESP32
    circuit_lost = Signal(str)

    def __init__(self, engine: SimulatorEngine, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._rx = defaultdict(bytearray)
        self._lines = defaultdict(bytearray)
        engine.on("serial_tx", self._push_serial)
        engine.on("line_byte", self._push_line)
        engine.on("baud", lambda baud, board_id: self.baud.emit(board_id, baud))
        engine.on("reset", lambda reason, board_id: self.reset.emit(board_id, reason or ""))
        engine.on("power_changed", self.power_changed.emit)
        engine.on("brownout", lambda board_id: self.brownout.emit(board_id))
        engine.on("chip_upload", lambda board_id, line, problem, done: self.chip_upload.emit(board_id, line, problem, done))
        engine.on("circuit_lost", lambda reason: self.circuit_lost.emit(reason))
        engine.on("programmed", lambda board_id, flash: self.programmed.emit(board_id, flash))

    def _push_serial(self, byte: int, board_id: str) -> None:
        with self._lock:
            self._rx[board_id].append(byte & 0xFF)

    def _push_line(self, byte: int, board_id: str, uart: int) -> None:
        with self._lock:
            self._lines[board_id, uart].append(byte)

    def take_lines(self) -> dict[tuple[str, int], bytearray]:
        """What hardware ports have heard from SoftwareSerial since the last call."""
        with self._lock:
            data, self._lines = self._lines, defaultdict(bytearray)
        return data

    def take_serial(self) -> dict[str, bytearray]:
        """What each Uno has sent since the last call."""
        with self._lock:
            data, self._rx = self._rx, defaultdict(bytearray)
        return data

    def drop_serial(self, board_id) -> None:
        """Forget what this Uno sent, because another program starts on it. The other boards keep theirs."""
        with self._lock:
            self._rx.pop(board_id, None)


class MainWindow(FramedWindow, QMainWindow):
    _folder_looked = Signal(object, bool)
    _project_windows = set()

    def __init__(self, initial_firmware: str | None = None, initial_board: str = "uno", project=None):
        super().__init__()
        install_gui_garbage_collector(QApplication.instance())  # Python would do it on any thread, and Qt crashes when a window goes there
        self.setWindowTitle("MCU Simulator")
        self.setMenuWidget(frame_window(self, TitleBar(self, icon=False)))  # the toolbar has the app's logo
        signals.cloud_project_updated.connect(self._show_place)
        self.resize(1480, 900)
        self.setMinimumSize(1120, 660)

        self.engine = OwnCoreEngine(usb_power=False)
        self.pc_camera = PcCamera(self)
        self.engine.air = Air(self._locked(self.engine.esp_i2c), self._locked(self.engine.esp_spi), self._locked(self.engine.esp_spi_readers),
                              camera_pins=self._camera_pins, take=self.pc_camera.take)
        self.engine.files = PartFiles(lambda: self._saved_folder.root if self._saved_folder is not None else None)
        self.engine.set_live(False)  # nothing has power until Play
        self.bridge = EngineBridge(self.engine, self)
        self.engine_thread = EngineThread(self.engine,
                                          speed=SPEEDS[DEFAULT_SPEED_INDEX][1])
        self._programs = {}
        self._monaco = None  # the shared code editor, made when a sketch first shows
        self._part_boards = {}  # part id -> the boards whose Inspector shows it
        self._retired_sketches = {}
        self._kept_sketches = {}  # deleted board: its sketch, until a save gives that a folder
        self._dropped_sketches = {}  # deleted board: its sketch's folder to delete, and where a save moved it
        self._active_board = None
        self._targets = {}  # Uno -> the ATtiny whose sketch its Sketch and Build pages show
        self._uart_links, self._soft_lines, self._tx_pins = {}, {}, {}
        self._build_queue = deque()
        self._building = set()
        self._failed_builds = []
        self._starting_builds = False
        self._build_jobs = 2
        self._builds_at_once = 1
        self._run_targets = ()
        self._uploading = False
        self._bench_state = "stopped"
        self._firmware_name: str | None = None
        self._firmware_format: str | None = None
        self._status_text = "Choose a project"
        self._pin_wiring_key, self._pin_wiring = None, {}
        self._perf = {"cycles": 0, "t": time.monotonic(), "mhz": 0.0}
        self._last_title = ""
        self._folder: ProjectFolder | None = None  # where the project is saved
        self._links = {}                # how MCU Flasher finds this window, by each folder that is open here
        self._checking_folder = False
        self._project_open = False
        self._project_label = ""
        self._project_picker = None
        self._history = deque(maxlen=64)
        self._removed_parts = {}  # what left the paused circuit, so that Undo brings it back as it was
        self._redo = []
        self._clipboard = []
        QApplication.clipboard().dataChanged.connect(self._copied)
        self._paste_offset = 0
        self._history_timer = QTimer(self)
        self._history_timer.setSingleShot(True)
        self._history_timer.timeout.connect(self._record_edit)
        self._schematic_shown = None  # what the schematic was last drawn from
        self._schematic_timer = QTimer(self)
        self._schematic_timer.setSingleShot(True)
        self._schematic_timer.setInterval(400)
        self._schematic_timer.timeout.connect(self._refresh_schematic)
        self._power_timer = QTimer(self)
        self._power_timer.setSingleShot(True)
        self._power_timer.timeout.connect(self._sync_board_power)
        self._follow_timer = QTimer(self)
        self._follow_timer.setInterval(1000)
        self._follow_timer.timeout.connect(self._look_at_folder)
        self._following = False
        self._folder_looked.connect(self._folder_was_looked_at)

        self.autosave = AutoSave(self)
        self._build_ui()
        self._saved_schematic = self._circuit_snapshot()
        self._reset_history()
        self._wire_engine()
        self._apply_icons()
        self.engine_thread.start()
        self.engine.prepare()

        self._ui_timer = QTimer(self)
        self._ui_timer.timeout.connect(self._refresh_live)
        self._ui_timer.timeout.connect(self.autosave.look)
        self._ui_timer.start(60)
        self._frame_timer = QTimer(self)
        self._frame_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._frame_timer.setInterval(16)
        self._frame_timer.timeout.connect(self._refresh_frame)
        self._last_frame = 0.0

        if project is not None:
            self._replace_project(project)
        elif initial_firmware or initial_board != "uno":
            self._replace_project(new_project(board_key=initial_board))
        if initial_firmware:
            QTimer.singleShot(0, self, lambda: self._load_firmware(initial_firmware))

    @property
    def _sketch_board(self):
        """Whose sketch the Sketch page shows: the open board's, or that of an ATtiny which this Uno programs."""
        chip = self._targets.get(self._active_board)
        return chip if chip in self._programs else self._active_board

    @property
    def sketch_panel(self):
        program = self._programs.get(self._sketch_board)
        return program.sketch if program is not None else self._no_sketch

    @property
    def serial_panel(self):
        program = self._programs.get(self._active_board)
        return program.serial if program is not None else self._no_serial

    # ── UI assembly ──────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        central = QWidget()
        theme.no_background(central)
        self.setCentralWidget(central)
        self._root_layout = QVBoxLayout(central)
        self._root_layout.setContentsMargins(8, 3, 8, 8)
        self._root_layout.setSpacing(6)

        # ── toolbar ──────────────────────────────────────────────────────────
        bar = self._toolbar = TopBar()

        self._brand_icon = BrandMark()
        self._brand_icon.clicked.connect(self._brand_clicked)
        self._ticket_window = None
        bar.addWidget(self._brand_icon)

        self._project_btn = QPushButton("Project", bar)
        self._project_btn.clicked.connect(self.show_project_picker)
        self._project_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._project_btn.customContextMenuRequested.connect(lambda _: self.show_project_picker(native=True))
        bar.addWidget(self._project_btn)
        self._cloud_btn = QPushButton("Cloud", bar)
        self._cloud_btn.clicked.connect(self.show_cloud)
        bar.addWidget(self._cloud_btn)
        self._resources = None
        self._resources_btn = QPushButton("Resources", bar)
        self._resources_btn.clicked.connect(self._open_resources)
        bar.addWidget(self._resources_btn)

        bar.separator()

        self._play_btn = QPushButton("Play", bar)
        self._pause_btn = QPushButton("Pause", bar)
        self._stop_btn = QPushButton("Stop", bar)
        for button, action, tip in (
            (self._play_btn, self._play, "Build and run the circuit’s sketches (F5)"),
            (self._pause_btn, self._pause, "Pause the simulation (F6)"),
            (self._stop_btn, self._stop_simulation, "Stop and reset the simulation (F7)"),
        ):
            button.setToolTip(tip)
            button.setProperty("run", True)
            button.setEnabled(False)
            button.clicked.connect(action)
            bar.addWidget(button)

        self._reset_btn = QPushButton("Reset", bar)
        self._reset_btn.setProperty("run", True)
        self._reset_btn.setToolTip("Reset the simulation (F8)")
        self._reset_btn.setEnabled(False)
        self._reset_btn.clicked.connect(self._reset)
        bar.addWidget(self._reset_btn)
        bar.dock(self._brand_icon, self._reset_btn)

        self._speed_combo = QComboBox()
        for label, _factor in SPEEDS:
            self._speed_combo.addItem(label)
        self._speed_combo.setCurrentIndex(DEFAULT_SPEED_INDEX)
        self._speed_combo.setToolTip(
            "Full speed targets the Uno’s 16 MHz clock. The slower settings\n"
            "make it easier to watch circuit changes.")
        self._speed_combo.currentIndexChanged.connect(self._speed_changed)
        self._speed_action = bar.addWidget(self._speed_combo)

        self._charge_flow_check = QCheckBox("Charge flow", bar)
        self._charge_flow_check.setChecked(theme.saved_settings().value("charge_flow", True, bool))
        self._charge_flow_check.toggled.connect(self._set_charge_flow)
        self._charge_flow_check.setToolTip("Show the charges that flow through the wires (F9)")
        bar.addWidget(self._charge_flow_check)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        theme.no_background(spacer)
        bar.addWidget(spacer)

        self._theme_toggle = ThemeToggle(bar)
        self._theme_toggle.chosen.connect(self._theme_chosen)
        bar.addWidget(self._theme_toggle)

        self._status_chip = QLabel(self._status_text)
        self._status_chip.setObjectName("sim-status")
        self._status_chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bar.addWidget(self._status_chip)
        self._root_layout.addWidget(bar)

        # ── main splitter: canvas | workspace tabs ──────────────────────────
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(6)
        split.setEnabled(False)
        self._splitter = split
        self._root_layout.addWidget(split, 1)

        self.scene = CircuitScene(self, board_key=None)
        self.view = CircuitView(self.scene)
        self.view.engine_lock = self.engine_thread.lock
        self._canvas_tabs = QTabWidget(split)
        self._canvas_tabs.setObjectName("workspace-tabs")
        self._canvas_tabs.setProperty("views", True)
        self._canvas_tabs.tabBar().setObjectName("sim-view-tabs")
        self._canvas_tabs.setUsesScrollButtons(False)
        self._canvas_tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self._canvas_tabs.installEventFilter(self)
        self._print_btn = QPushButton("Print", self._canvas_tabs)
        self._print_btn.setObjectName("sim-print")
        self._print_btn.setProperty("look", "quiet")
        self._print_btn.setAccessibleName("Print")
        self._print_btn.setToolTip("Save the circuit, the schematic and the components table as a PDF (Ctrl+P)")
        self._print_btn.setEnabled(False)
        self._print_btn.clicked.connect(self._print)
        self._canvas_tabs.setCornerWidget(self._print_btn, Qt.Corner.TopRightCorner)
        self._canvas_tabs.addTab(self.view, "Circuit")
        self._schematic_tab = QWidget()
        self._schematic_tab.setObjectName("sim-schematic")
        schematic_layout = QVBoxLayout(self._schematic_tab)
        schematic_layout.setContentsMargins(0, 0, 0, 0)
        schematic_layout.setSpacing(3)
        schematic_actions = QHBoxLayout()
        hint = QLabel(SCHEMATIC_HINT, self._schematic_tab)
        hint.setProperty("simRole", "muted")
        hint.setWordWrap(True)
        schematic_actions.addSpacing(4)
        schematic_actions.addWidget(hint, 1)
        self._rotate_symbol_btn = QPushButton("Rotate", self._schematic_tab)
        self._rotate_symbol_btn.setProperty("look", "quiet")
        self._rotate_symbol_btn.setToolTip("Rotate the selected component (R, or Shift+R the other way)")
        self._rotate_symbol_btn.setEnabled(False)
        schematic_actions.addWidget(self._rotate_symbol_btn)
        self._auto_arrange_btn = QPushButton("Auto arrange", self._schematic_tab)
        self._auto_arrange_btn.setProperty("look", "quiet")
        self._auto_arrange_btn.setToolTip("Lay the schematic out automatically again (Ctrl+Z brings your version back)")
        self._auto_arrange_btn.setEnabled(False)
        self._auto_arrange_btn.clicked.connect(self._auto_arrange)
        schematic_actions.addWidget(self._auto_arrange_btn)
        schematic_layout.addLayout(schematic_actions)
        self._schematic_canvas = SchematicCanvas(self._schematic_tab)
        editor = self._schematic_canvas.viewport
        editor.setAccessibleName("Circuit schematic")
        self._no_drawing = EmptyNote(editor, "Nothing is here yet. The schematic draws itself from the parts and wires on the Circuit tab.")
        editor.arranged.connect(self._schematic_arranged)
        editor.rewired.connect(self._rewire_schematic)
        editor.selection_changed.connect(self._rotate_symbol_btn.setEnabled)
        self._rotate_symbol_btn.clicked.connect(lambda: editor.turn(rotation=90))
        schematic_layout.addWidget(self._schematic_canvas, 1)
        self._canvas_tabs.addTab(self._schematic_tab, "Schematic")
        self._parts_table = PartsTable(self._canvas_tabs)
        self._canvas_tabs.addTab(self._parts_table, "Components")
        self.diagnostics = DiagnosticsPage(self, self._canvas_tabs)
        self._canvas_tabs.addTab(self.diagnostics, "Diagnostics")
        self._problems = QLabel(self._canvas_tabs.tabBar())  # how many there are, beside the name of the tab
        self._problems.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._problems.hide()
        self.diagnostics.counted.connect(self._count_problems)
        self._canvas_tabs.currentChanged.connect(self._canvas_tab_changed)
        split.addWidget(self._canvas_tabs)
        split.setStretchFactor(0, 1)
        self._build_card = BuildCard(self._canvas_tabs, self.view)
        self._no_circuit = EmptyNote(self.view, "")
        self._part_card = PartCard(self.view)
        self._drawing = DrawingTools(self)
        self._build_notice = BuildNotice(self)
        self._build_notice.opened.connect(self._open_build_console)

        self.right = QWidget()
        theme.no_background(self.right)
        right_lay = self._right_layout = QVBoxLayout(self.right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(4)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("workspace-tabs")
        self.tabs.setProperty("compactPane", True)
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        # MCU: a row of boards, then the pages of the chosen one.
        self._mcu_page = QWidget()
        theme.no_background(self._mcu_page)
        mcu_layout = QVBoxLayout(self._mcu_page)
        mcu_layout.setContentsMargins(0, 4, 0, 0)
        mcu_layout.setSpacing(2)
        self._board_row = BoardTabs(self._mcu_page)
        self._board_tabs = self._board_row.bar
        self._board_tabs.currentChanged.connect(self._board_tab_changed)
        self._board_row.hide()
        mcu_layout.addWidget(self._board_row)
        self._no_board = NoBoard()
        self._no_board.add_board.connect(self._browse_boards)
        mcu_layout.addWidget(self._no_board, 1)
        self._target_row = TargetRow()
        self._target_row.chosen.connect(self._show_sketch)
        mcu_layout.addWidget(self._target_row)
        self._board_pages = QTabWidget()
        self._board_pages.setObjectName("sim-board-pages")
        self._board_pages.setUsesScrollButtons(False)
        self._board_pages.hide()
        mcu_layout.addWidget(self._board_pages, 1)
        self._serial_pages = QStackedWidget()
        self._sketch_pages = QStackedWidget()
        self._no_serial = SerialPanel()
        self._no_serial.setEnabled(False)
        self._serial_pages.addWidget(self._no_serial)
        self._no_sketch = ArduinoSketchPanel()
        self._no_sketch.setEnabled(False)
        self._sketch_pages.addWidget(self._no_sketch)
        self._build_pages = QStackedWidget()
        self._build_pages.addWidget(self._no_sketch.build_page)
        self._web_pages = QStackedWidget()
        self.pins_panel = PinsPanel()
        self._chip_page = ChipPage()
        self._chip_page.isp_wanted.connect(lambda: put_isp_sketch(self, self._active_board))
        self._chip_page.sketch_wanted.connect(lambda: self._show_sketch(self._active_board))
        self._board_panel = BoardPanel()
        self._inspector_page = PartsPanel(top=self._board_panel)
        self._no_values = EmptyNote(self._inspector_page, "Nothing is here yet. The values and controls of the boards and components on the map show here.")
        self._inspector_page.board_title = lambda uid: self.scene.boards[uid].title if uid in self.scene.boards else uid
        self._board_panel.own_changed.connect(lambda ma: self._set_own_current(self._active_board, ma))
        self._board_panel.page.clicked.connect(lambda: open_board_page(self.engine.air, self._active_board))
        for page, name in ((self._chip_page, "Program"), (self._sketch_pages, "Sketch"), (self._build_pages, "Build"), (self._serial_pages, "Serial"),
                           (self.pins_panel, "Pins"), (self._web_pages, "Web")):
            self._board_pages.addTab(page, name)
        self._board_pages.setTabToolTip(self._board_pages.indexOf(self._build_pages), "Build Console of this board")
        self._board_pages.setTabToolTip(self._board_pages.indexOf(self._web_pages), "HTML Viewer: the sketch's page, and the one that the board serves")
        self._board_pages.setTabVisible(0, False)
        self._board_pages.setTabVisible(self._board_pages.indexOf(self._web_pages), False)
        self._web_timer = QTimer(self)  # a sketch that changes is looked at when the typing pauses
        self._web_timer.setSingleShot(True)
        self._web_timer.setInterval(350)
        self._web_timer.timeout.connect(self._look_for_web_apps)
        self._board_pages.currentChanged.connect(lambda _index: self._refresh_live())
        self._board_pages.currentChanged.connect(lambda _index: self._show_targets())

        self.palette = ComponentLibrary()
        self.palette.picked.connect(self._pick_part)
        self.tabs.addTab(self._mcu_page, "MCU")
        self.tabs.addTab(self._inspector_page, "Inspector")
        self.assistant = AssistantPage(self)
        self.tabs.addTab(self.palette, "Components")
        self.tabs.addTab(self.assistant, "AI")
        self.tabs.currentChanged.connect(lambda _index: self._refresh_live())
        right_lay.addWidget(self.tabs)
        self._drawer = Drawer(split, self.right, 450)
        self._drawer.closing.connect(self.assistant.release_input)
        split.setStretchFactor(1, 0)
        split.setSizes([980, 480])

        from main.qt.combo_popup import install_combo_popup
        for combo in (self._speed_combo, self._target_row.combo):
            combo.ensurePolished()
            install_combo_popup(combo)

        # ── scene + panel signals ────────────────────────────────────────────
        self._connect_scene()
        for panel in (self._inspector_page, self._part_card.panel):
            panel.interact.connect(self._interact)
            panel.hold.connect(self._hold_button)
            panel.prop_changed.connect(self._prop_changed)
            panel.property_requested.connect(self._edit_properties)
        self.trigger_keys = TriggerKeys(self)
        for panel in (self._inspector_page, self._part_card.panel):
            panel.keys_of = self.trigger_keys.fields
        self._part_card.edited.connect(lambda uid, name, value: self._set_properties(uid, {name: value}))

        self.drawn_by = ""  # who draws the map, for About
        self._use_graphics_card()  # before the window is on the screen, or Qt would have to make it anew
        for keys, action in (("F5", self._toggle_run), ("F6", self._pause_btn.click), ("F7", self._stop_btn.click),
                             ("F8", self._reset_btn.click), ("F9", self._charge_flow_check.click)):
            QShortcut(QKeySequence(keys), self, action).setAutoRepeat(False)
        QShortcut(QKeySequence.StandardKey.Print, self, self._print)
        QShortcut(QKeySequence.StandardKey.Open, self, self.show_project_picker)
        QShortcut(QKeySequence("Ctrl+Shift+O"), self, self.show_project_picker)
        self._save_schematic_action = QAction("Save Project", self)
        self._save_schematic_action.setShortcut(QKeySequence("Ctrl+S"))
        self._save_schematic_action.setEnabled(False)
        self._save_schematic_action.triggered.connect(self._choose_save_project)
        self.addAction(self._save_schematic_action)

        for keys, action in (("Ctrl+Z", self._undo_edit), ("Ctrl+Y", self._redo_edit),
                             ("Ctrl+C", self._copy_parts), ("Ctrl+V", self._paste_parts)):
            shortcut = QShortcut(QKeySequence(keys), self.view, action)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        for keys, action in (("Ctrl+Z", self._undo_edit), ("Ctrl+Y", self._redo_edit)):
            shortcut = QShortcut(QKeySequence(keys), self._schematic_tab, action)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)

    def _connect_scene(self) -> None:
        self.scene.part_deleted.connect(self._ask_delete_part)
        self.scene.part_properties.connect(self._edit_properties)
        self.scene.part_interact.connect(self._interact)
        self.scene.part_hold.connect(self._hold_button)
        self.scene.supply_changed.connect(self._set_supply_control)
        self.scene.setting_chosen.connect(self._set_properties)
        self.scene.supply_properties.connect(self._edit_properties)
        self.scene.part_placed.connect(self._place_part)
        self.scene.placement_changed.connect(self._update_palette_hint)
        self.scene.placement_changed.connect(self._show_empty_map)
        self.scene.board_reset.connect(self._hold_board_reset)
        self.scene.board_button.connect(lambda uid, name, down: self.engine.press_button(uid, name, down))
        self.scene.selectionChanged.connect(self._selection_changed)
        self.scene.inspected.connect(self._inspect)
        self.scene.board_edit.connect(lambda uid: self._select_board(uid, edit=True))
        self.scene.board_usb_toggled.connect(self._toggle_usb)
        self.scene.changed.connect(self._push_wires)
        self.scene.edited.connect(self._queue_edit)

    def _apply_icons(self) -> None:

        accent = theme.Theme.CYAN
        self.setWindowIcon(theme.sim_icon())
        self._brand_icon.setPixmap(theme.sim_icon().pixmap(24, 24))
        for button, glyph in ((self._reset_btn, "reload"), (self._project_btn, "file"), (self._cloud_btn, "cloud"),
                              (self._resources_btn, "package"),
                              (self._play_btn, "resume"), (self._pause_btn, "pause"), (self._stop_btn, "stop")):
            button.setIcon(dock_icon(glyph))
        self._print_btn.setIcon(icon("print", accent, size=16))
        # Room for the longest usual status, so the toolbar stays still when the text changes.
        self._status_chip.ensurePolished()  # its own font, or the width would change with the first change of look
        self._status_chip.setMinimumWidth(
            self._status_chip.fontMetrics().horizontalAdvance("running · 1 burned out") + 28)
        from main.qt.theme import glass_tokens
        chip_ink = glass_tokens(theme.Theme.active_theme)["chip_ink"]
        for tabs, page, glyph in ((self.tabs, self._mcu_page, "pin"), (self.tabs, self._inspector_page, "inspect"),
                                  (self.tabs, self.palette, "package"), (self.tabs, self.assistant, "ai"),
                                  (self._canvas_tabs, self.view, "circuit"),
                                  (self._canvas_tabs, self._schematic_tab, "schematic"),
                                  (self._canvas_tabs, self._parts_table, "table"),
                                  (self._canvas_tabs, self.diagnostics, "alerts"),
                                  (self._board_pages, self._chip_page, "upload"),
                                  (self._board_pages, self._sketch_pages, "file"),
                                  (self._board_pages, self._build_pages, "compile"),
                                  (self._board_pages, self._serial_pages, "serial"),
                                  (self._board_pages, self.pins_panel, "pin")):
            picture = QIcon(icon(glyph, accent, size=15))
            if tabs is self.tabs:  # the open top tab is filled with the accent colour
                for ratio in (1, 2):
                    picture.addPixmap(icon(glyph, chip_ink, size=15).pixmap(QSize(15, 15), ratio),
                                      QIcon.Mode.Normal, QIcon.State.On)
            tabs.setTabIcon(tabs.indexOf(page), picture)

    def _wire_engine(self) -> None:
        self.bridge.baud.connect(self._uno_baud)
        self.bridge.reset.connect(self._on_watchdog_reset)
        self.bridge.power_changed.connect(self._queue_power_sync)
        self.bridge.brownout.connect(self._report_brownout)
        self.bridge.drive.connect(self._drive_esp)
        self.bridge.circuit_lost.connect(self._circuit_lost, Qt.ConnectionType.QueuedConnection)
        self._chips = ChipUploads(self)

    def _uno_baud(self, uid, baud):
        if (program := self._programs.get(uid)) is not None:
            program.baud = baud
            program.serial.set_baud(baud)
            self._update_uart_links()

    def _close_program(self, uid, *, keep_source=False):
        program = self._programs.pop(uid)
        if keep_source:  # undo brings the board back with its code, which is still built
            self._retired_sketches[uid] = (program.key, program.sketch.board_sketch(), program.build,
                                           program.image if program.sketch.attiny else None)
        program.sketch.cancel()
        if program.esp is not None:
            program.esp.close()
            program.esp.deleteLater()
        self._sketch_pages.removeWidget(program.sketch)
        self._build_pages.removeWidget(program.sketch.build_page)
        program.sketch.build_page.deleteLater()
        self._serial_pages.removeWidget(program.serial)
        self._drop_web_page(program)
        self.engine.air.ports.pop(uid, None)
        program.sketch.deleteLater()
        program.serial.deleteLater()

    def _sync_programs(self, sources=None):
        from main.qt.combo_popup import install_combo_popup

        sources, on = sources or {}, self._circuit_on
        for uid in tuple(self._programs):
            board = self.scene.boards.get(uid)
            if board is None or board.board_key != self._programs[uid].key:
                self._close_program(uid, keep_source=True)
        if on and not self._circuit_on:  # the last board that ran is gone, but the circuit stays paused
            self._bench_state = "paused"
        for uid, board in self.scene.boards.items():
            if uid in self._programs:
                continue
            sketch = ArduinoSketchPanel(board_key=board.board_key)
            key, source, build, flash = self._retired_sketches.pop(uid, (None, None, None, None))
            board_sketches.came_back(self, uid)
            if source and source.folder and source.folder.root in {files.folder.root for files in self._sketch_files() if files.folder}:
                source = replace(source, folder=None)  # another board took it meanwhile, and each edits its own
            source = sources.get(uid) or source or BoardSketch(empty_sketch(board.board_key, {
                *(files.sketch().label for files in self._sketch_files()),
                *(self._folder.names() if self._folder is not None else ())}), unstarted=True)
            sketch.set_sketch(source.sketch, source.folder, source.origin, source.unstarted)
            sketch.sketch_button.menu().aboutToShow.connect(lambda uid=uid: board_sketches.fill_menu(self, uid))
            sketch.language_chosen.connect(lambda language, uid=uid: board_sketches.start_in(self, uid, language))
            sketch.files.secret_keys_requested.connect(self._open_secret_keys)
            if board.esp:
                sketch.files.edited.connect(self._web_timer.start)
            sketch.upload_requested.connect(lambda uid=uid: self._request_run((uid,), upload=True))
            sketch.compiling.connect(lambda busy, uid=uid: self._compile_changed(uid, busy))
            sketch.firmware_ready.connect(lambda path, uid=uid: self._start_compiled_firmware(uid, path))
            self._sketch_pages.addWidget(sketch)
            self._build_pages.addWidget(sketch.build_page)
            serial = SerialPanel(channel="UART0" if board.esp else "Serial")
            serial.set_send_enabled(False)
            serial.set_python(sketch.files.is_micropython)
            sketch.named.connect(lambda serial=serial, files=sketch.files: serial.set_python(files.is_micropython))
            for combo in (serial.eol, serial.baud):
                combo.ensurePolished()
                install_combo_popup(combo)
            serial.send_requested.connect(lambda data, uid=uid, monitor=serial: self._send_serial(
                uid, data, sent=monitor.rate))
            self._serial_pages.addWidget(serial)
            esp = EspSession(self, radio=lambda uid=uid: self.engine.air.radio(uid)) if board.esp else None
            self._programs[uid] = _BoardProgram(board.board_key, sketch, serial, esp,
                                                build=build if key == board.board_key else None, image=flash)
            self._programs[uid].compiled = "done" if self._programs[uid].build is not None else ""
            if esp is not None:
                esp.changed.connect(self._update_controls)
                esp.changed.connect(self._queue_power_sync)
                esp.failed.connect(lambda message, uid=uid: self._esp_failed(uid, message))
                esp.gpio_unavailable.connect(lambda message, uid=uid: self._esp_message(uid, message))
                esp.gpio_sample.connect(lambda state, uid=uid: self._esp_gpio_sample(uid, state))
                esp.circuit_reset.connect(lambda uid=uid: self._reset_esp_circuit(uid))
                esp.uarts_changed.connect(lambda uid=uid: self._esp_uarts_changed(uid))
        with QSignalBlocker(self._board_tabs):
            while self._board_tabs.count():
                self._board_tabs.removeTab(0)
            active = self._active_board if self._active_board in self.scene.boards else next(iter(self.scene.boards), None)
            for uid, board in self.scene.boards.items():
                index = self._board_tabs.addTab(board.title)
                self._board_tabs.setTabData(index, uid)
                self._board_tabs.setTabToolTip(index, board.title)
                if uid == active:
                    self._board_tabs.setCurrentIndex(index)
        self._look_for_web_apps()
        self._board_row.setVisible(bool(self._programs))
        self._board_pages.setVisible(bool(self._programs))
        self._no_board.setVisible(not self._programs)
        self._board_row.fit()
        self._select_board(active)
        self._sync_links()
        self._speed_action.setVisible(self.engine.uno_id is not None)
        self._sync_board_power()

    def _select_board(self, uid, *, edit=False):
        self._active_board = uid
        self._sketch_pages.setCurrentWidget(self.sketch_panel)
        self._build_pages.setCurrentWidget(self.sketch_panel.build_page)
        self._serial_pages.setCurrentWidget(self.serial_panel)
        board = self.scene.boards.get(uid)
        chip, pages = board is not None and board.chip, self._board_pages
        page = pages.currentWidget()
        for widget in (self._chip_page, self._sketch_pages, self._build_pages, self._serial_pages):
            pages.setTabVisible(pages.indexOf(widget), (widget is self._chip_page) == chip)
        self._show_web_page()
        if page is not self.pins_panel and not pages.isTabVisible(pages.indexOf(page)):
            pages.setCurrentWidget(self._chip_page if chip else self._sketch_pages)
        self._show_targets()
        self.pins_panel.set_board(board and board.esp, board.avr if board else ATmega328P, empty=board is None)
        self._no_board.set_project_open(self._project_open)
        self._sync_inspector()
        with QSignalBlocker(self._board_tabs):
            for index in range(self._board_tabs.count()):
                if self._board_tabs.tabData(index) == uid:
                    self._board_tabs.setCurrentIndex(index)
                    self._board_row.reveal(index)
                    break
        if edit and chip and not self.assistant.working:
            self._open_page(self._chip_page)
        elif edit and not self.assistant.working:  # its commands leave the person on the page that is open
            self._open_page(self._sketch_pages)
            self.sketch_panel.editor.setFocus()

    def _look_for_web_apps(self) -> None:
        """Give each ESP32 whose sketch is a web app its Web page, and take it away again when the sketch is none."""
        for uid, program in self._programs.items():
            if program.esp is None:
                continue
            sketch = program.sketch.current_sketch()
            self.engine.air.ports[uid] = server_ports(sketch)
            if not is_web_app(sketch):
                self._drop_web_page(program)
                continue
            if program.web is None:
                program.web = WebPage(self.engine.air, uid)
                self._web_pages.addWidget(program.web)
            program.web.set_sketch(sketch)
        self._show_web_page()

    def _drop_web_page(self, program) -> None:
        if program.web is not None:
            program.web.retire()
            self._web_pages.removeWidget(program.web)
            program.web.deleteLater()
            program.web = None

    def _show_web_page(self) -> None:
        program, pages = self._programs.get(self._active_board), self._board_pages
        web, index = program.web if program is not None else None, pages.indexOf(self._web_pages)
        if web is not None:
            self._web_pages.setCurrentWidget(web)
        elif pages.currentWidget() is self._web_pages:
            pages.setCurrentWidget(self._sketch_pages)
        pages.setTabVisible(index, web is not None)
        if pages.property("web") != (web is not None):  # it has a color of its own, so that nobody misses it
            pages.setProperty("web", web is not None)
            pages.tabBar().style().unpolish(pages.tabBar())
            pages.tabBar().style().polish(pages.tabBar())

    def _show_targets(self) -> None:
        """The row above an Uno's sketch: the Uno itself, and every ATtiny on the map."""
        uid, boards = self._active_board, self.scene.boards
        chips = [chip for chip, board in boards.items() if board.chip and chip in self._programs]
        shown = uid in boards and boards[uid].board_key == "uno" and bool(chips)
        if shown:
            names = Counter(board.name for board in boards.values())
            self._target_row.show_targets(
                [(uid, self._build_name(uid, names)), *((chip, f"{self._build_name(chip, names)}, programmed by this Uno")
                                                        for chip in chips)], self._sketch_board)
        self._target_row.setVisible(shown and self._board_pages.currentWidget() in (self._sketch_pages, self._build_pages))

    def _show_sketch(self, uid) -> None:
        """Open a board's sketch. An ATtiny has its sketch at the Uno that programs it."""
        chip = self.scene.boards[uid].chip
        if (home := programmer(self, uid) if chip else uid) is None:
            self._select_board(uid, edit=True)
            return
        self._targets.pop(home, None)
        if chip:
            self._targets[home] = uid
        page = self._board_pages.currentWidget()
        self._select_board(home, edit=page is not self._build_pages)

    def _open_page(self, page) -> None:
        """Bring one of the right-hand pages to the front."""
        if self._board_pages.indexOf(page) >= 0:
            self._board_pages.setCurrentWidget(page)
            page = self._mcu_page
        self.tabs.setCurrentWidget(page)

    def _open_build_console(self, uid) -> None:
        if uid in self._programs:
            self._show_sketch(uid)
            self._open_page(self._build_pages if self._board_pages.isTabVisible(self._board_pages.indexOf(self._build_pages))
                            else self._chip_page)

    def _show_builds(self) -> None:
        """Bring the card on the map up to date. Boards of the same kind also show their number."""
        names = Counter(board.name for board in self.scene.boards.values())
        self._build_card.show_builds([(uid, self._build_name(uid, names), program.compiled or (
            "" if not program.sketch.attiny else "programmed" if program.image or program.inherited else "blank"))
                                      for uid, program in self._programs.items() if uid in self.scene.boards])

    def _build_name(self, uid, names) -> str:
        board = self.scene.boards[uid]
        return board.title if names[board.name] > 1 else board.name

    def _browse_boards(self) -> None:
        self.palette.show_category("Boards")
        self._open_page(self.palette)

    def _selection_changed(self) -> None:
        """Outline the selected parts in the Inspector, and show a single one on the map's card."""
        chosen = self.scene.selectedItems()
        parts = [item.part for item in chosen if isinstance(item, PartItem)]
        self._inspector_page.mark([part.id for part in parts])
        part = parts[0] if len(chosen) == len(parts) == 1 else None
        self._part_card.show_part(part, part is not None and self._can_edit_properties(part), self._controls_live())

    def _inspect(self, uid) -> None:
        """Follow a click on the canvas: a board opens its own tab, and an open Inspector scrolls to a part."""
        if uid in self._programs:
            self._select_board(uid)
            if self.tabs.currentWidget() is not self._inspector_page:  # it follows the selected board as well
                self._open_page(self._mcu_page)
        elif uid in self.scene.part_items and self._inspector_page.isVisible():
            boards = self._part_boards.get(uid, ())
            if boards and self._active_board not in boards:
                self._select_board(boards[0])
            if not self.scene.part_items[uid].isSelected():
                self._inspector_page.mark((uid,))
            self._inspector_page.reveal(uid)
            self._refresh_live()
        self.view.setFocus()  # Copy, rotate and delete still belong to the canvas.

    def _board_tab_changed(self, index):
        if index >= 0:
            self._select_board(self._board_tabs.tabData(index))

    def _queue_power_sync(self):
        self._power_timer.start(0)

    def _hold_board_reset(self, uid, down) -> None:
        """A board stays in reset while its button is down, and starts its sketch again when it comes up."""
        if uid not in self.engine.esp_boards:
            self.engine.hold_reset_button(down, uid)
            return
        with self.engine_thread.lock:
            self.engine.hold_esp(uid, down)
        self._sync_board_power()

    def _toggle_usb(self, uid):
        self._set_usb_enabled(uid, not self.scene.boards[uid].usb_enabled)

    def _set_usb_enabled(self, uid, enabled):
        board = self.scene.boards.get(uid)
        if board is not None and board.usb_enabled != enabled:
            board.usb_enabled = enabled
            self._history_timer.start(0)
            self._sync_board_power()
            self._refresh_live()

    def _set_own_current(self, uid, milliamps) -> None:
        """What a board takes for itself, which may change while it runs."""
        board = self.scene.boards.get(uid)
        if board is not None and board.own_ma != milliamps:
            board.own_ma = milliamps
            self._history_timer.start(0)
            self._sync_board_power()
            with self.engine_thread.lock:
                self.engine.refresh_power()
            self._refresh_live()

    @property
    def _circuit_on(self) -> bool:
        """Power reaches the circuit from Play until Stop, also while it is paused."""
        return self._bench_state != "stopped" or any(program.active for program in self._programs.values())

    def _sync_board_power(self):
        self._power_timer.stop()
        for program in self._programs.values():
            session = program.esp
            if session and session.state == "stopped" and not (session.can_control or session._command):
                program.active = False
        usb = {uid for uid, board in self.scene.boards.items()
               if board.usb_enabled and uid in self._programs and self._programs[uid].active}
        with self.engine_thread.lock:
            self.engine.set_live(self._circuit_on)
            self.engine.board_amps = {uid: board.own_ma / 1000 for uid, board in self.scene.boards.items()}
            self.engine.set_usb_power(usb)
            power = self.engine.board_power
            planned = None if self.engine.live else self.engine.planned_power(
                {uid for uid, board in self.scene.boards.items() if board.usb_enabled})
            self._update_uart_links()  # boards on USB share the computer's ground
            self.engine.start({uid for uid in self.engine.unos if (uno := self._programs.get(uid)) is not None
                               and uno.active and not uno.paused})
        for uid, program in self._programs.items():
            board = self.scene.boards[uid]
            state = power.get(uid, BoardPower())
            board.set_usb_connected(uid in usb)
            expected = planned.get(uid, state) if planned is not None else state
            label = expected.describe(board.board_key)
            if not program.active and board.usb_enabled and (expected.source == "USB" or not (expected.source
                                                                                             or expected.issue)):
                label = "USB connects on Play."
            elif planned is not None and expected.ready and not expected.excess:
                label += " on Play"
            board.power_note = label
            session = program.esp
            if session is None:
                continue
            if program.active and state.ready and uid not in self.engine.esp_held:
                if program.paused:
                    session.pause()
                elif session.state == "empty" and program.image is not None:
                    session.load(board.esp, program.image, program.build.storage if program.build else None,
                                 "\n".join(program.running_source.all().values()))
                else:
                    session.play()
            elif session.can_control:
                session.stop()
            elif session.state in ("preparing", "starting"):
                session.close()
                self._reset_esp_circuit(uid)
        self._chips.check()
        self._update_controls()

    def _update_controls(self) -> None:
        sessions = [program.esp for program in self._programs.values() if program.esp is not None]
        if self._programs:
            executing = self.engine.running or any(
                program.esp and program.esp.state == "running" and self.engine.powered(uid)
                for uid, program in self._programs.items())
            active = self._circuit_on
            paused = active and all(not program.active or program.paused for program in self._programs.values())
            can_play = any(not program.active or program.paused for program in self._programs.values())
            # The circuit keeps running around a board that has burned out or lost its supply.
            running = executing or (active and not paused)
        else:
            running = executing = self._bench_state == "running"
            active = self._bench_state != "stopped"
            paused = self._bench_state == "paused"
            can_play = bool(self.scene.part_items) and not running
        self.engine_thread.circuit_active = active and not paused
        preparing = any(session.state in ("preparing", "starting") or session._command for session in sessions)
        busy = self._compiling or preparing
        self._project_btn.setEnabled(not busy)
        self._cloud_btn.setEnabled(not busy)
        self._play_btn.setEnabled(can_play and self._project_open and not busy)
        self._pause_btn.setEnabled(active and not paused and not preparing)
        self._stop_btn.setEnabled(active or busy)
        self._reset_btn.setEnabled(not busy and (active or any(uno.machine for uno in self.engine.unos.values())
                                                 or any(session.can_control for session in sessions)))
        self._show_builds()
        for uid, program in self._programs.items():
            program.sketch.compile_button.setEnabled(not busy)
            program.serial.set_send_enabled(self.engine.powered(uid) and not self.scene.boards[uid].chip and
                                            (program.esp.can_send if program.esp else self.engine.runs(uid)))
        if running:
            if not self._frame_timer.isActive():
                self._frame_timer.start()
        else:
            self._frame_timer.stop()
        error = any(session.state == "error" for session in sessions)
        self._set_status("uploading" if self._chips.current else "compiling" if self._compiling else "starting" if preparing
                         else "running" if executing or (running and (self.engine.damaged_boards or self.engine.browned_out
                                                                      or self.engine.esp_held))
                         else "waiting for power" if running else "paused" if paused
                         else "simulation error" if error else "stopped")
        if self._status_text == "waiting for power":
            self._status_chip.setToolTip("\n".join(
                f"{board.title}: {board.power_note}" for uid, board in self.scene.boards.items()
                if uid in self._programs and self._programs[uid].active and not self.engine.powered(uid)))
        self._refresh_damage_status()
        self.diagnostics.refresh()
        self._update_circuit_editing(editable=self._project_open and not busy and (paused or not active))
        self._update_window_title()

    def _circuit_lost(self, reason) -> None:
        """The circuit's own process ended or hung. The circuit is off already, so the rest of the window follows."""
        note_crash(reason or "The circuit's process ended or hung.")
        self._stop_simulation()
        self._lost_notice = QMessageBox(QMessageBox.Icon.Warning, "Simulation stopped", "The simulation stopped by itself. "
                                        "Your circuit and your sketches are unchanged. Press Play to start it again.",
                                        QMessageBox.StandardButton.Ok, self)
        self._lost_notice.open()

    def _esp_message(self, uid, message):
        self._reset_esp_circuit(uid)
        if (program := self._programs.get(uid)) is not None:
            program.serial.append_bytes(f"\n[Simulator] {message}\n".encode("utf-8"))
            program.sketch._append(f"\n{message}\n")
        self._status_chip.setToolTip(message)

    def _esp_failed(self, uid, message):
        if (program := self._programs.get(uid)) is not None:
            program.active = False
            self._queue_power_sync()
        self._esp_message(uid, message)

    def _esp_gpio_sample(self, uid, state):
        program = self._programs.get(uid)
        if program is None or not self.engine.powered(uid):
            return
        with self.engine_thread.lock:
            if self.engine.sample_esp(uid, state, program.esp.pixels, partial(self.bridge.drive.emit, uid)):
                program.esp.pixels = {}

    def _drive_esp(self, uid, drive) -> None:
        if (program := self._programs.get(uid)) is not None and program.esp is not None and self.engine.powered(uid):
            program.esp.drive_gpio(*drive)

    def _reset_esp_circuit(self, uid):
        if uid in self.engine.esp_boards:
            with self.engine_thread.lock:
                self.engine.reset_esp_circuit(uid, preserve_parts=True)

    def _project_action_busy(self) -> bool:
        return self._compiling or any(program.esp and (program.esp.state in ("preparing", "starting")
                                                      or program.esp._command) for program in self._programs.values())

    def _brand_clicked(self, clicks: int) -> None:
        if clicks == 1:
            show_about(self, self.drawn_by)
        elif clicks == 5:
            self._ticket_window = show_tickets(self, self._ticket_window)

    def _show_place(self, _payload=None) -> None:
        """The Cloud button tells whether the open project is linked to a copy there, and the Project button whether it is saved."""
        folder = self._saved_folder
        linked = folder is not None and read_project_link(folder.root) is not None
        self._cloud_btn.setIcon(dock_icon("cloud_linked" if linked else "cloud"))
        self._cloud_btn.setToolTip(
            "Upload, push or pull a project" if not self._project_open else
            "This project is linked to its copy in your Cloud. Click to push or pull it." if linked else
            "This project is only on this computer. Click to upload it to your Cloud.")
        saved = ("" if not self._project_open else
                 f"\nThis project could not be saved. {self.autosave.problem}" if self.autosave.problem else
                 "\nThis project is not saved yet. Ctrl+S saves it on this computer." if folder is None else
                 f"\nThis project saves itself every {AUTOSAVE_SECONDS} seconds"
                 + (f", last at {time.strftime('%H:%M:%S', self.autosave.at)}." if self.autosave.at is not None else "."))
        self._project_btn.setToolTip(f"Choose where to open a project (Ctrl+O){saved}")
        self._update_window_title()

    def show_cloud(self) -> None:
        """The open project's Cloud. Without a project, or for another one, the project window lists them all."""
        if self._project_picker is not None or self._project_action_busy():
            return
        if not self._project_open:
            self.show_project_picker(cloud=True)
            return
        dialog = self._project_picker = CloudDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.finished.connect(lambda _: setattr(self, "_project_picker", None))

        def show_all():
            dialog.reject()
            if self._project_picker is None:
                self.show_project_picker(cloud=True)

        dialog.panel.show_all.connect(show_all)
        dialog.open()

    def show_project_picker(self, *, native=False, cloud=False) -> None:
        if self._project_picker is not None or self._project_action_busy():
            return
        dialog = ProjectPicker(self, save=self._choose_save_project if self._save_schematic_action.isEnabled() else None)
        self._project_picker = dialog
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        def choose():
            if dialog.project is not None:
                self._replace_project(dialog.project)

        dialog.accepted.connect(choose)
        dialog.finished.connect(lambda _: setattr(self, "_project_picker", None))
        if cloud:
            dialog._tabs.setCurrentWidget(dialog._cloud_panel)
        if native and dialog.open_with_native_picker():
            if dialog.result() != dialog.DialogCode.Accepted:
                dialog.reject()
            return
        dialog.open()

    @classmethod
    def open_project_window(cls, project) -> None:
        from main.qt.responsive import ScreenWatcher

        window = cls(project=project)
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        cls._project_windows.add(window)
        window.destroyed.connect(lambda: cls._project_windows.discard(window))
        window._screen_watcher = ScreenWatcher(window)
        QTimer.singleShot(0, window, window.show)

    def _show_project_file(self, path: str) -> None:
        for uid, program in self._programs.items():
            files = program.sketch.files
            for folder in filter(None, (files.folder, files.origin)):
                if folder.root in Path(path).parents and files.show_file(Path(path).relative_to(folder.root).as_posix()):
                    self._show_sketch(uid)
                    return

    def _open_resources(self) -> None:
        if self._resources is None:
            from gui.resources import Resources
            self._resources = Resources(lambda: self._compiling)
        self._resources.open()

    def _open_secret_keys(self, sketch_dir: Path | None) -> None:
        from main.qt.secret_keys_window import SecretKeysWindow

        files = self.sketch_panel.files
        if files.folder is None and files.origin is not None:  # keys go into the copy, never into the original
            if not self._choose_save_project():
                return
            sketch_dir = files.sketch_dir_path
        window = getattr(self, "_secret_keys_window", None)
        if window is None:
            backend = SimpleNamespace(sketch_dir_path=sketch_dir, cloud_sketch_service=cloud_service())
            window = self._secret_keys_window = SecretKeysWindow(backend, parent=self)
        else:
            window._backend.sketch_dir_path = sketch_dir
            window.show_scope(window._scope)
        window.show()
        window.raise_()
        window.activateWindow()

    def _choose_save_project(self) -> bool:
        """Save. A project without a folder first gets a name and a place."""
        if not self._save_schematic_action.isEnabled():
            return False
        if self._saved_folder is None:
            ghost = self._folder
            chosen = SaveProject.ask(self, "" if self._project_label == GHOST else self._project_label,
                                     moves_assistant=ghost is not None)
            if chosen is None:
                return False
            try:
                if ghost is None:
                    self._folder = ProjectFolder.create(Path(chosen[0]), chosen[1])
                else:
                    self.assistant.leave(wait=True)
                    self._folder = ghost.publish(Path(chosen[0]), chosen[1], [folder for program in self._programs.values()
                                                 for folder in (program.sketch.files.folder, program.replaced) if folder]
                                                 + self._folders_of_deleted())
                    ghost.remove()
            except (OSError, ValueError, RuntimeError) as exc:
                self.assistant.follow()
                QMessageBox.warning(self, "Save Project", str(exc))
                return False
            self._project_label = self._folder.root.name
            self._show_place()
        return self._save_project()

    @property
    def _saved_folder(self) -> ProjectFolder | None:
        """Where the person saved the project, if they did."""
        return None if isinstance(self._folder, GhostFolder) else self._folder

    def _keep_in_ghost_folder(self) -> bool:
        """Give an unsaved project files that an assistant can work in. It stays unsaved."""
        self._folder = GhostFolder.make()
        return self._save_project()

    def _drop_ghost_folder(self) -> None:
        """The person leaves the unsaved project that an assistant worked in."""
        if isinstance(self._folder, GhostFolder):
            self.assistant.leave(wait=True)
            self._folder.remove()
            self._folder = None

    def set_board_sketch(self, uid, source: BoardSketch) -> None:
        """Let a board run another sketch. What it runs now goes on until the next Play or upload."""
        program = self._programs[uid]
        program.build = None
        program.compiled = ""
        program.sketch.set_sketch(source.sketch, source.folder, source.origin, source.unstarted)
        self._show_builds()
        if uid == self._sketch_board:
            self._select_board(self._active_board)
        self._sync_links()
        self._web_timer.start()
        self._update_window_title()

    def rename_board_sketch(self, uid, name) -> str:
        """Rename a board's sketch folder and its main file. Returns why that did not work, or nothing."""
        program = self._programs[uid]
        files = program.sketch.files
        self._drop_links()
        try:
            files.folder.write(files.sketch())
            files.folder.rename_folder(name)
        except (OSError, ValueError, RuntimeError) as exc:
            return str(exc)
        finally:
            self._sync_links()
        self._settle(program, files.folder)
        self._save_project()
        return ""

    @staticmethod
    def _settle(program, folder) -> None:
        """The sketch is in its folder now, which names its main file."""
        program.sketch.files.move_to(folder)
        program.sketch.show_name()
        # The code is the same under its new name, so what is built and running still counts.
        rename = lambda source: source and replace(source, name=folder.entry, title=folder.title)
        program.running_source = rename(program.running_source)
        if program.build is not None:
            program.build = replace(program.build, source=rename(program.build.source))

    def put_circuit_beside_sketch(self) -> None:
        """The cloud keeps one sketch with the circuit beside it, so another computer gets both."""
        folder = self.sketch_panel.files.folder
        if folder is None:
            return
        data = self._snapshot()
        try:
            schematic.save(folder.circuit, schematic.link(data, self._sketch_board))
        except (OSError, ValueError) as exc:
            self._set_status("Circuit not uploaded", tooltip=str(exc))

    def rename_project(self, name) -> dict:
        if self._project_action_busy() or not self._choose_save_project():
            return {"success": False, "error": "Save the project before renaming it."}
        if any(part.slot.image is not None for part in self.engine.parts.values() if isinstance(part, CardSlot)):
            return {"success": False, "error": "Stop the simulation before renaming the project: it uses an SD card in there."}
        folders = [files.folder for files in self._sketch_files()] + self._folders_of_deleted()
        self._dropped_sketches = {uid: row for uid, row in self._dropped_sketches.items() if row[1] is None}
        self._drop_links()  # an open connection keeps a folder from being renamed on Windows
        self.assistant.leave(wait=True)  # and so does an assistant that works in it
        self.autosave.finish()
        try:
            self._folder.rename(name, folders)
        except (OSError, ValueError) as exc:
            self.assistant.follow()
            return {"success": False, "error": str(exc)}
        finally:
            self._sync_links()
        self._project_label = name
        self._save_project()
        return {"success": True, "path": str(self._folder.root), "renamed": True}

    def _folders_of_deleted(self) -> list:
        """The sketch folders of deleted boards. Undo may need them, wherever the project goes."""
        rows = *(row[1].folder for row in self._retired_sketches.values()), *(row[0] for row in self._dropped_sketches.values())
        return list({id(folder): folder for folder in rows if folder and self._folder.root in folder.root.parents}.values())

    def _sketch_files(self) -> list:
        return [program.sketch.files for program in self._programs.values()]

    def _snapshot(self) -> dict:
        programs = self._programs.items()
        with self.engine_thread.lock:
            return schematic.snapshot(self.scene, {uid: program.sketch.current_sketch() for uid, program in programs},
                                      {uid: program.image for uid, program in programs
                                       if program.sketch.attiny and not program.inherited})

    def _circuit_snapshot(self) -> dict:
        """Everything the .mcusim holds. Sketches with a folder are in their own files."""
        data = self._snapshot()
        if self._saved_folder is None:
            return data
        return schematic.in_folders(data, {uid: program.sketch.files.folder.root.name for uid, program
                                           in self._programs.items() if program.sketch.files.folder is not None})

    def _unsaved(self) -> bool:
        if isinstance(self._folder, GhostFolder):
            return self._circuit_snapshot() != self._saved_schematic or self._folder.has_notes()
        return self._project_open and (self._circuit_snapshot() != self._saved_schematic or any(
            files.folder is not None and files.folder.unsaved(files.sketch()) for files in self._sketch_files()))

    def _sync_links(self) -> None:
        """Let MCU Flasher find this window by the project, each of its sketches, and the sketches they came from."""
        roots = {folder.root for files in self._sketch_files() for folder in (files.folder, files.origin) if folder}
        if self._folder is not None:
            roots.add(self._folder.root)
        for root in self._links.keys() - roots:
            link = self._links.pop(root)
            link.close()
            link.deleteLater()
        for root in roots - self._links.keys():
            self._links[root] = listen_for_flasher(self, root)
        self._follow_timer.start() if roots else self._follow_timer.stop()

    def _drop_links(self) -> None:
        for link in self._links.values():
            link.close()
            link.deleteLater()
        self._links = {}
        self._follow_timer.stop()

    def _look_at_folder(self) -> None:
        """Once a second, off the window's thread: a network folder can take long to answer."""
        project = self._folder
        places = [*filter(None, (project, *(folder for files in self._sketch_files()
                                            for folder in (files.folder, files.origin))))]
        if self._following or self.isMinimized() or not places:
            return
        self._following = True

        def look():
            changed = False
            try:
                changed = any(place.changed() for place in places)
            finally:
                try:
                    self._folder_looked.emit(project, changed)
                except RuntimeError:
                    pass  # the window closed meanwhile

        QThreadPool.globalInstance().start(look)

    def _folder_was_looked_at(self, project, changed: bool) -> None:
        self._following = False
        if not changed or project is not self._folder or QApplication.activeModalWidget() is not None:
            return
        self.sketch_panel.editor.sync()
        # A question waits until the person comes back to this window.
        if self.isActiveWindow() or not self._unsaved():
            self._check_folder()

    def _ask_version(self, title, text, question="Which version do you want to keep?", *,
                     keep="Keep mine", take="Use the other one") -> bool:
        """Whether the person takes the version from outside this window."""
        box = QMessageBox(QMessageBox.Icon.Question, title, text, parent=self)
        box.setInformativeText(question)
        mine = box.addButton(keep, QMessageBox.ButtonRole.RejectRole)
        other = box.addButton(take, QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(mine)
        box.setEscapeButton(mine)
        box.exec()
        chosen = box.clickedButton()
        box.deleteLater()
        return chosen is other

    def _take_circuit(self) -> None:
        """Open the circuit that replaced this one on the disk, for example from a file sync."""
        self._folder.follow()
        if self._unsaved() and not self._ask_version(
                "Circuit changed", f"{self._folder.circuit.name} was replaced outside the Simulator, and this project "
                "has changes that are not saved."):
            self._folder.mark()
            return
        try:
            project = open_project(self._folder.circuit)
        except (OSError, ValueError, RecursionError) as exc:
            self._folder.mark()
            self._set_status("Circuit not read", tooltip=str(exc))
            return
        self._replace_project(project)

    def _save_sketches(self, uids) -> None:
        """Save the code that is about to run, as MCU Flasher does before a build."""
        for uid in uids:
            files = self._programs[uid].sketch.files
            if files.folder is None or not files.folder.root.is_dir():
                continue
            try:
                files.folder.write(files.sketch())
            except (OSError, ValueError, RuntimeError) as exc:
                self._set_status("Sketch not saved", tooltip=str(exc))
                continue
            files.mark_tabs()

    def _check_folder(self) -> None:
        """Take what MCU Flasher or another editor saved in the open folders."""
        if self._checking_folder:
            return
        self._show_place()  # MCU Flasher may have uploaded it
        self._checking_folder = True  # a question below brings this window back to the front
        try:
            if self._folder is not None and self._folder.changed():
                self._take_circuit()
            self.sketch_panel.editor.sync()
            for uid in tuple(self._programs):
                self._check_sketch(uid)
        except (OSError, ValueError) as exc:
            self._set_status("Sketch folder not read", tooltip=str(exc))
        finally:
            self._checking_folder = False

    def _check_sketch(self, uid) -> None:
        files = self._programs[uid].sketch.files
        if files.folder is not None and files.folder.changed():
            mine, theirs, both = files.folder.merge(files.sketch())
            if both and self._ask_version("Sketch changed", f"{' and '.join(both)} also changed outside the Simulator, "
                                          "and has changes here that are not saved."):
                mine = theirs
            files.update_files(mine)
        origin = files.origin
        if origin is None or not origin.root.is_dir():
            return
        if origin.changed():
            origin.read()
        newer, copy = origin.sketch(), files.sketch()
        if newer.digest() == origin.seen:
            return
        untouched = copy.digest() == origin.seen
        origin.seen = newer.digest()
        if newer.digest() != copy.digest() and (untouched or self._ask_version(
                "The original sketch changed", f"{origin.root.name} has changed in MCU Flasher since this project "
                "copied it, and the copy has changes of its own.", keep="Keep the copy", take="Use the newer code")):
            files.update_files(Sketch(newer.text, copy.name, newer.files, copy.title))
            self._programs[uid].sketch._append(f"\nTook the newer code of {origin.root}.\n")

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow() and hasattr(self, "_folder"):
            QTimer.singleShot(0, self, self._check_folder)

    def _reset_history(self) -> None:
        self._history_timer.stop()
        self._history.clear()
        self._redo.clear()
        self._history.append(schematic.circuit_snapshot(self.scene))
        self.diagnostics.checker.changed()

    def _queue_edit(self) -> None:
        if self.scene.editable:
            self._history_timer.start(0)

    def _record_edit(self) -> None:
        self._history_timer.stop()
        with self.engine_thread.lock:
            state = schematic.circuit_snapshot(self.scene)
        if state != self._history[-1]:
            self.diagnostics.checker.changed()
            self._history.append(state)
            self._redo.clear()
            retained = {board["id"] for frame in self._history for board in frame.get("boards", ())}
            if any("board" in frame for frame in self._history):
                retained.add(MCU)
            self._retired_sketches = {uid: sketch for uid, sketch in self._retired_sketches.items() if uid in retained}
            # An assistant makes many small changes in a row, and drawing a large schematic after each one takes most of the time.
            if self.assistant.busy_lately:
                self._schematic_timer.start()
            else:
                self._refresh_schematic()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize and watched is self._canvas_tabs and event.size().width() != event.oldSize().width():
            self._fit_views()
        return super().eventFilter(watched, event)

    def _fit_views(self) -> None:
        """On a narrow map Print shows only its icon, and then the tabs only their names, so that every view stays in reach."""
        tabs, bar, room = self._canvas_tabs, self._canvas_tabs.tabBar(), self._canvas_tabs.width() - 16
        for narrow in (0, 1, 2):
            if tabs.property("narrow") != narrow:
                tabs.setProperty("narrow", narrow)
                self._print_btn.setText("" if narrow else "Print")
                tabs.setIconSize(QSize(0, 0) if narrow == 2 else QSize(16, 16))
                for widget in (self._print_btn, bar):
                    widget.style().unpolish(widget)
                    widget.style().polish(widget)
            if sum(bar.tabSizeHint(index).width() for index in range(tabs.count())) + self._print_btn.sizeHint().width() <= room:
                break

    def _canvas_tab_changed(self, _index: int) -> None:
        page = self._canvas_tabs.currentWidget()
        self._build_card.lie_on(self._schematic_canvas.viewport if page is self._schematic_tab else
                                self._parts_table.table if page is self._parts_table else
                                self.diagnostics if page is self.diagnostics else self.view)
        if page is not self.view:
            self.scene.cancel_placement()
            self.scene._cancel_wire()
            self._refresh_schematic()

    def _count_problems(self, errors: int, warnings: int) -> None:
        """Say beside the tab Diagnostics how much is wrong, in red when something would burn."""
        bar, index = self._canvas_tabs.tabBar(), self._canvas_tabs.indexOf(self.diagnostics)
        color = theme.danger_color() if errors else theme.warn_color()
        shown = f"{errors + warnings}", color
        if self._problems.property("shown") == shown:
            return
        self._problems.setProperty("shown", shown)
        self._problems.setText(shown[0])
        self._problems.setStyleSheet(f"background: {color}; color: {theme.map_color().name()}; border-radius: 8px; "
                                     "font-size: 10px; font-weight: 600; padding: 0 5px;")
        self._problems.setFixedHeight(16)
        self._problems.setMinimumWidth(16)
        some = errors + warnings > 0
        bar.setTabButton(index, QTabBar.ButtonPosition.RightSide, self._problems if some else None)
        self._problems.setVisible(some)
        self._fit_views()
        self._canvas_tabs.setTabToolTip(index, f"{errors} error{'' if errors == 1 else 's'} and {warnings} warning{'' if warnings == 1 else 's'}"
                                        if some else "No problems found")

    def show_on_circuit(self, uid, ends=()) -> None:
        """Open the circuit at a board, a part or a wire, and select it."""
        wire = self.scene.wire_between(*ends) if ends else None
        item = self.scene.wire_items.get(wire) or self.scene.boards.get(uid) or self.scene.part_items.get(uid)
        if item is None:
            return
        self._canvas_tabs.setCurrentWidget(self.view)
        self.scene.clearSelection()
        item.setSelected(True)
        self.view.centerOn(item.sceneBoundingRect().center())

    def _refresh_schematic(self) -> None:
        """Draw the circuit again on the tab that shows it another way: the schematic, or the components table."""
        self._print_btn.setEnabled(self._project_open and bool(self.scene.boards or self.scene.part_items))
        if self._canvas_tabs.currentWidget() is self._parts_table:
            self._parts_table.show_circuit(self.scene)
        elif self._canvas_tabs.currentWidget() is self._schematic_tab:
            self._schematic_canvas.viewport.can_rewire = self.scene.editable
            nets, colors = self.scene.nets(), theme.Theme.active_theme
            shown = colors, drawn_from(self.scene, nets)
            if shown == self._schematic_shown:  # a large drawing takes seconds
                return
            diagram = CircuitSchematic(self.scene, nets, self.scene.schematic_layout)
            self._schematic_canvas.set_scene(diagram, colors)
            self._auto_arrange_btn.setEnabled(diagram.arranged)
            self._schematic_shown = shown

    def _schematic_arranged(self, diagram=None) -> None:
        """Keep the hand-made arrangement with the circuit, so it is saved and can be undone."""
        self.scene.schematic_layout = (diagram or self._schematic_canvas.viewport.scene).layout()
        self._schematic_shown = None  # the drawing on the screen is not the one from before any more
        self._auto_arrange_btn.setEnabled(True)
        self._history_timer.start(0)

    def _auto_arrange(self) -> None:
        self.scene.schematic_layout = None
        self._history_timer.start(0)
        self._refresh_schematic()
        self._schematic_canvas.viewport.fit()

    def _rewire_schematic(self, source, target) -> None:
        """Move every circuit wire on one schematic pin to another pin."""
        editor = self._schematic_canvas.viewport
        if not self.scene.editable:
            editor.message.emit("Pause or stop the simulation to rewire.")
            return
        # The arrangement on screen becomes the starting point, so the other wires stay where they are.
        self.scene.schematic_layout = editor.scene.layout()
        if self.scene.rewire(source, target):
            self._history_timer.start(0)
            self._refresh_schematic()
        elif self.scene.plugged(source):
            editor.message.emit("This pin is joined without a wire. Move its part on the Circuit tab.")
        else:
            editor.message.emit("Those two pins are already joined by this wire.")

    def _print(self) -> None:
        """Choose what goes into a PDF of this circuit, and its folder."""
        if not self._print_btn.isEnabled():
            return
        project = "MyCircuit" if self._project_label == GHOST else self._project_label

        def write(chosen, folder) -> Path:
            path = free_name(folder, project)
            with self.engine_thread.lock:
                save_pdf(path, project, self.scene, self.view.drawn_rect(), chosen)
            return path

        dialog = PrintDialog(self, write, exports_folder())
        dialog.exec()
        dialog.deleteLater()

    def _keep_run_values(self) -> None:
        """What the run changed by itself, such as the charge of a battery, is no edit. So Undo leaves it as it is now."""
        if self._history_timer.isActive():
            self._record_edit()
        with self.engine_thread.lock:
            now = {uid: item.part.serialize() for uid, item in self.scene.part_items.items()}
        changed = {}
        for row in self._history[-1]["parts"]:
            if (part := now.get(row["id"])) is not None and part["kind"] == row["kind"] and part["props"] != row["props"]:
                changed[row["id"], row["kind"]] = {name: value for name, value in part["props"].items() if row["props"].get(name) != value}
        for state in (*self._history, *self._redo) if changed else ():
            for row in state["parts"]:
                row["props"] |= changed.get((row["id"], row["kind"]), {})

    def _restore_edit(self, state) -> bool:
        on = self.engine.live
        if on:  # paused, so whatever is the same in both circuits stays as it is
            with self.engine_thread.lock:
                for row in state["parts"]:
                    if (part := self.engine.part(row["id"])) is not None and part.KIND == row["kind"]:
                        if values := {name: value for name, value in row["props"].items() if part.props.get(name) != value}:
                            self.engine.change_part(row["id"], values)
        try:
            self._removed_parts |= self.engine.parts if on else {}
            scene = schematic.restore_circuit(state, kept=self._removed_parts)
        except ValueError as exc:
            QMessageBox.warning(self, "Circuit history", str(exc))
            return False
        center = self.view.mapToScene(self.view.viewport().rect().center())
        scene._board_counter = max(scene._board_counter, self.scene._board_counter)
        self._install_scene(scene)
        parts = [item.part for item in scene.part_items.values()]
        with self.engine_thread.lock:
            if on:
                self.engine.change_circuit(parts, scene.engine_wires(), self._board_keys())
            else:
                self.engine.replace_circuit(parts, scene.engine_wires(), keep_firmware=True, board_keys=self._board_keys())
            self._update_uart_links()
        self._sync_programs()
        if on:
            self._sync_board_power()
        self.view.centerOn(center)
        self._sync_parts_panel()
        scene.update_power_flows()
        self._refresh_live()
        self._refresh_schematic()
        self.diagnostics.checker.changed()
        return True

    def _undo_edit(self) -> None:
        if not self.scene.editable:
            return
        self.scene.cancel_placement()
        self.scene._cancel_wire()
        if self._history_timer.isActive():
            self._record_edit()
        if len(self._history) > 1 and self._restore_edit(self._history[-2]):
            self._redo.append(self._history.pop())

    def _redo_edit(self) -> None:
        if not self.scene.editable:
            return
        self.scene.cancel_placement()
        self.scene._cancel_wire()
        if self._history_timer.isActive():
            self._record_edit()
        if self._redo and self._restore_edit(self._redo[-1]):
            self._history.append(self._redo.pop())

    def _copy_parts(self) -> None:
        selected = [item for item in self.scene.selectedItems() if isinstance(item, PartItem)]
        if selected:
            with self.engine_thread.lock:
                self._clipboard = [(item.part.serialize(), item.pos(), int(item.rotation()), item.mirrored)
                                   for item in selected]
            self._paste_offset = 0

    def _copied(self) -> None:
        """Something was copied, here or in another program. A picture then goes before the parts that were copied earlier."""
        copied = QApplication.clipboard().mimeData()
        if copied is not None and copied.hasImage():
            self._clipboard = []

    def _picture_text(self, image) -> str:
        return picture_text(image, [item.part.props["picture"] for item in self.scene.part_items.values() if isinstance(item, ImageItem)])

    def _paste_picture(self) -> None:
        """Put the copied picture into the chosen empty image, or on the map where the pointer is."""
        if (image := copied_picture()) is None:
            return
        chosen = [item for item in self.scene.selectedItems() if isinstance(item, ImageItem) and not item.part.props["picture"]]
        if chosen:
            self._set_properties(chosen[0].part.id, {"picture": self._picture_text(image)})
            return
        area = self.view.viewport()
        spot = area.mapFromGlobal(QCursor.pos())
        middle = self.view.mapToScene(spot if area.rect().contains(spot) else area.rect().center())
        wide = min(360, max(20, image.width()))
        self._add_part("image", middle - QPointF(wide, wide * image.height() / image.width()) / 2,
                       props={"picture": self._picture_text(image), "width": wide})
        self._history_timer.start(0)

    def _paste_parts(self) -> None:
        if not self.scene.editable:
            return
        if not self._clipboard:
            self._paste_picture()
            return
        self.scene.cancel_placement()
        self.scene._cancel_wire()
        self.scene.clearSelection()
        self._paste_offset += 3 * PITCH
        offset = QPointF(self._paste_offset, self._paste_offset)
        bounds = QRect()
        for data, position, rotation, mirrored in self._clipboard:
            kind = data["kind"]
            pid = self._new_part_id(kind)
            part = create_part(kind, pid, data["props"])
            with self.engine_thread.lock:  # shortcut: a paused circuit is worked out once for each part. Hand them over together if large ones get slow.
                self.engine.add_part(part)
            self.scene.add_part(part, position + offset, rotation, mirrored)
            item = self.scene.part_items[pid]
            item.setSelected(True)
            bounds = bounds.united(item.sceneBoundingRect().toAlignedRect())
        self.view.ensureVisible(bounds.toRectF(), 24, 24)
        self._sync_parts_panel()

    def _save_project(self) -> bool:
        self.sketch_panel.editor.sync()
        self._part_card.commit()
        self.autosave.finish()
        self._check_folder()
        try:
            self._save_code()
            data = self._circuit_snapshot()
            schematic.save(self._folder.circuit, data)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Save Project", str(exc))
            return False
        finally:
            self._sync_links()
        self._folder.mark()
        board_sketches.drop_replaced(self)
        if self._saved_folder is not None:
            board_sketches.remember_project(self._folder, self._sketch_files())
            self._saved_schematic = data
        self.autosave.saved()
        self._update_window_title()
        self.assistant.follow()
        return True

    def _save_code(self, *, quiet=False) -> None:
        """Save each board's sketch in its folder. ``quiet`` is for a save that nobody asked for: it leaves alone what another
        app changed, which the person is asked about, and a new board whose language nobody has chosen yet."""
        settled = False
        for program in self._programs.values():
            files = program.sketch.files
            if files.folder is None:
                if quiet and program.sketch.unstarted:
                    continue
                self._settle(program, self._folder.add(files.sketch(), files.origin))
                settled = True
            elif not quiet:
                files.folder.write(files.sketch())
            elif files.folder.unsaved(files.sketch()) and not files.folder.changed():
                files.folder.write(files.sketch())
            else:
                continue
            files.mark_tabs()
        settled = settled or bool(self._kept_sketches) or any(place is None for _, place in self._dropped_sketches.values())
        board_sketches.settle_left(self)
        if quiet and settled:
            self._sync_links()
            board_sketches.drop_replaced(self)
            board_sketches.remember_project(self._folder, self._sketch_files())

    def _confirm_project_change(self) -> bool:
        self.sketch_panel.editor.sync()
        self._part_card.commit()
        self.autosave.finish()
        if not self._unsaved():
            return True
        buttons = QMessageBox.StandardButton
        choice = QMessageBox.question(self, "Save project changes?", "Save your circuit and sketch before leaving?",
                                      buttons.Save | buttons.Discard | buttons.Cancel, buttons.Cancel)
        if choice == buttons.Discard:
            return True
        return choice == buttons.Save and self._choose_save_project()

    def _start_ghost(self) -> None:
        if self._confirm_project_change():
            self._new_project()

    def _new_project(self) -> None:
        self._replace_project(new_project())

    def _open_project(self, path: Path) -> None:
        try:
            project = open_project(path)
        except (OSError, ValueError, RecursionError) as exc:
            QMessageBox.warning(self, "Open Project", str(exc))
            return
        before = self._saved_schematic
        if self._confirm_project_change() and not self._saved_open_project(project, before):
            self._replace_project(project)

    def _saved_open_project(self, project, before) -> bool:
        return (self._saved_schematic is not before and project.folder is not None and self._folder is not None
                and self._folder.root == project.folder.root)

    def _install_scene(self, scene: CircuitScene) -> None:
        self.trigger_keys.let_go()
        old_scene = self.scene
        old_scene.release_board_reset()
        old_scene.release_board_buttons(all=True)
        old_scene.finish_supply_drag()
        old_scene.cancel_placement()
        old_scene._cancel_wire()
        self.scene = scene
        scene.setParent(self)
        scene.set_charge_flow(self._charge_flow_check.isChecked())
        self.view.setScene(scene)
        old_scene.deleteLater()
        self._connect_scene()

    def _replace_project(self, project: Project) -> None:
        scene = project.scene
        self._cancel_builds()
        self._bench_state = "stopped"
        self.engine_thread.circuit_active = False
        self._frame_timer.stop()
        for uid in tuple(self._programs):
            self._close_program(uid)
        for left in (self._retired_sketches, self._kept_sketches, self._dropped_sketches):
            left.clear()
        self._active_board = None
        self._install_scene(scene)
        self.autosave.forget()
        self._drop_ghost_folder()
        self._folder = project.folder
        self._project_open = True
        self._project_label = project.label
        self._show_place()
        self._splitter.setEnabled(True)
        self._save_schematic_action.setEnabled(True)
        with self.engine_thread.lock:
            self.engine.set_live(False)
            self.engine.set_usb_power(())
            self.engine.replace_circuit([item.part for item in scene.part_items.values()], scene.engine_wires(),
                                        board_keys=self._board_keys())
            self._update_uart_links()
        self._firmware_name = self._firmware_format = None
        self.bridge.take_serial()
        self._perf.update(cycles=0, t=time.monotonic(), mhz=0.0)
        self._sync_programs(project.sketches)
        for uid, program in self._programs.items():
            if program.sketch.attiny:
                program.image = scene.chip_programs.get(uid, b"")
                program.inherited = program.image is None
        self._open_page(self._sketch_pages if scene.boards else self.palette)
        if project.active_file:
            self._show_project_file(project.active_file)
        self._canvas_tabs.setCurrentWidget(self.view)
        self.view.frame_board()
        self._sync_parts_panel()
        self.scene.update_power_flows()
        self._refresh_live()
        self._saved_schematic = self._circuit_snapshot()
        self._reset_history()
        if self._folder is not None:
            self._folder.mark()
            board_sketches.remember_project(self._folder, self._sketch_files())
        self.assistant.follow()
        self._update_controls()
        if project.note:
            QTimer.singleShot(0, self, lambda: QMessageBox.information(self, "Open Project", project.note))

    def _board_keys(self):
        return {uid: item.board_key for uid, item in self.scene.boards.items()}

    @property
    def _compiling(self) -> bool:
        return bool(self._building or self._build_queue or self._chips.current)

    @staticmethod
    def _current_build(program):
        build = program.build
        return build if build is not None and build.source == program.sketch.current_code() else None

    def _request_run(self, targets, *, upload=False):
        """Build what changed, then start the targets, or only load the new code when ``upload`` is set."""
        if not self._project_open or self._compiling:
            return
        self.sketch_panel.editor.sync()
        self._check_folder()
        self._run_targets = tuple(uid for uid in targets if uid in self._programs)
        self._save_sketches(self._run_targets)
        self._uploading = upload
        self._failed_builds = []
        self._build_notice.hide()
        for uid in self._run_targets:
            program = self._programs[uid]
            if not upload:
                program.sketch.refresh_key_digest()
                if program.sketch.attiny and not program.inherited:
                    continue  # the chip runs what is in its memory, until somebody uploads
            if upload or (program.running_source != program.sketch.current_code()
                          and self._current_build(program) is None):
                self._build_queue.append(uid)
                program.compiled = "queued"
        # Boards build side by side, with one processor core left for the window.
        cores = max(1, (os.cpu_count() or 2) - 1)
        self._builds_at_once = max(1, min(len(self._build_queue), 4, cores // 3))
        self._build_jobs = max(2, cores // self._builds_at_once)
        self._next_build()

    def _next_build(self):
        if self._starting_builds:
            return
        self._starting_builds = True  # A stored build finishes inside compile_sketch().
        try:
            while self._build_queue and len(self._building) < self._builds_at_once:
                uid = self._build_queue.popleft()
                self._building.add(uid)
                self._programs[uid].compiled = "building"
                self._programs[uid].sketch.compile_sketch(self._build_jobs)
        finally:
            self._starting_builds = False
        if self._compiling:
            self._update_controls()
        else:
            self._finish_run()

    def _finish_run(self):
        targets, self._run_targets = self._run_targets, ()
        if not self._failed_builds and not self._uploading:
            self._bench_state = "stopped"  # from here on the boards keep the circuit on
        if self._failed_builds:
            self._chips.waiting.clear()
            self._update_controls()
            if not self.assistant.working:  # it reads the console itself
                names = Counter(board.name for board in self.scene.boards.values())
                self._build_notice.show_failed([(uid, self._build_name(uid, names)) for uid in self._failed_builds
                                                if uid in self.scene.boards])
            return
        for uid in targets:
            program = self._programs[uid]
            if program.sketch.attiny and not self._uploading and not program.inherited:
                continue
            program.sketch.refresh_key_digest()
            if ((self._uploading or program.running_source != program.sketch.current_code())
                    and self._current_build(program) is None):
                program.sketch._append("\nThe sketch or its Secret Keys changed during compilation. Run again.\n")
                program.compiled = ""
                if not self.assistant.working:
                    self._open_build_console(uid)
                self._update_controls()
                return
        if self._uploading:
            for uid in targets:
                if self._programs[uid].sketch.attiny:
                    self._chips.waiting.append(uid)
                else:
                    self._upload(uid)
            self._chips.begin()
            return
        for uid in targets:
            program = self._programs[uid]
            build = self._current_build(program)
            if program.sketch.attiny and not program.inherited:
                with self.engine_thread.lock:
                    if self.engine.unos[uid].flash.rstrip(b"\xff") != (program.image or b""):
                        self.engine.set_flash(uid, program.image or b"")
                program.active, program.paused = True, False
            elif build is not None and build.path != program.image:
                self._load_firmware(str(build.path), uid=uid, build=build)
            elif program.image is not None:
                session = program.esp
                if session and session.state in ("error", "stopped") and not session.can_control:
                    session.close()
                program.active = True
                program.paused = False
        self._sync_board_power()
        self._chips.begin(started=True)

    def _upload(self, uid):
        """Load a finished build the way a USB upload does. Only this board restarts."""
        program = self._programs[uid]
        live = [other for other in self._programs.values() if other.active]
        paused = bool(live) and all(other.paused for other in live)
        if not self._load_firmware(str(program.build.path), uid=uid, build=program.build,
                                   active=bool(live), paused=paused):
            return
        name = self.scene.boards[uid].title
        if not live or paused:
            outcome = "Press Play to run it."
        elif uid in self.engine.damaged_boards:
            outcome = "The board has burned out. Press Reset to repair it and run the new code."
        elif not self.engine.powered(uid):
            outcome = "The board has no power yet."
        else:
            outcome = "The board restarted on the new code."
        program.sketch._append(f"\nUploaded to {name}. {outcome}\n")

    def _compile_changed(self, uid, busy):
        if uid not in self._building:
            return
        if busy:
            self._update_controls()
            return
        self._building.discard(uid)
        program = self._programs[uid]
        program.compiled = "done" if self._current_build(program) is not None else "failed"
        if program.compiled == "failed":
            self._failed_builds.append(uid)
            for waiting in self._build_queue:
                self._programs[waiting].compiled = ""
            self._build_queue.clear()
        self._next_build()

    def _start_compiled_firmware(self, uid, path):
        if uid in self._building:
            program = self._programs[uid]
            program.build = program.sketch.keep_build(path)
            program.sketch._append("\nCompilation succeeded.\n")

    def _load_firmware(self, path: str, *, uid=None, build=None, active=True, paused=False) -> bool:
        uid = uid or self._active_board
        program = self._programs.get(uid)
        if program is None:
            return False
        image = Path(path)
        program.serial.clear()
        if program.esp:
            program.esp.close()
            self._reset_esp_circuit(uid)
        else:
            try:
                with self.engine_thread.lock:
                    self.engine.stop()
                    info = self.engine.load_firmware(
                        image, start=False, board_id=uid,
                        keep_clock=any(other.active for other in self._programs.values()))
            except (FirmwareError, OSError) as exc:
                program.sketch._append(f"\nCould not start the simulation. {exc}\n")
                self._set_status("firmware error", tooltip=str(exc))
                return False
            self._firmware_name = image.name
            self._firmware_format = info["format"]
            self.bridge.drop_serial(uid)
            self._perf.update(cycles=self.engine.cpu_cycles(), t=time.monotonic(), mhz=0.0)
        if program.sketch.attiny:
            image, program.inherited = self.engine.unos[uid].flash.rstrip(b"\xff"), False
        program.image = image
        program.running_source = build.source if build else program.sketch.current_code()
        program.active = active
        program.paused = paused
        if build is not None and not program.sketch.attiny:  # an upload blinks both lights, as long as it takes at 115200 baud
            seconds = min(2.0, max(.5, image.stat().st_size / 11520))
            for light in (program.tx_light, program.rx_light):
                light.note(time.monotonic(), seconds)
        self._sync_board_power()
        return True

    def _toggle_run(self) -> None:
        if self._pause_btn.isEnabled():
            self._pause()
        elif self._play_btn.isEnabled():
            self._play()

    def _play(self) -> None:
        if self._play_btn.isEnabled():
            self.trigger_keys.play()
            if self._programs:
                self._request_run(self.scene.boards)
            else:
                self._bench_state = "running"
                self._sync_board_power()

    def _pause(self) -> None:
        if self._bench_state == "running":
            self._bench_state = "paused"
        for program in self._programs.values():
            program.paused = program.active
        self._sync_board_power()

    def _cancel_builds(self):
        for uid in self._building.union(self._build_queue) & self._programs.keys():
            self._programs[uid].compiled = "stopped"
        self._chips.cancel()
        self._build_notice.hide()
        self._build_queue.clear()
        self._run_targets = ()
        building, self._building = self._building, set()
        for uid in building & self._programs.keys():
            self._programs[uid].sketch.cancel()
            self._programs[uid].sketch._append("\nCompilation stopped.\n")

    def _stop_simulation(self) -> None:
        self._cancel_builds()
        self._bench_state = "stopped"
        for program in self._programs.values():
            program.active = program.paused = False
        for part in self.engine.parts.values():
            if getattr(part, "held", False):
                self.engine.hold(part.id, False)
        self.scene.release_board_buttons(all=True)
        self.trigger_keys.let_go()
        with self.engine_thread.lock:
            self.engine_thread.circuit_active = False
            self.engine.stop()
            self.engine.set_live(False)
            self.engine.reset()
        self._perf.update(cycles=0, t=time.monotonic(), mhz=0.0)
        self._sync_board_power()
        self._refresh_live()

    def _reset(self) -> None:
        if self._compiling:
            return
        with self.engine_thread.lock:
            self.engine.reset()
            self.bridge.take_serial()  # what is still on its way belongs to the time before
        self._build_notice.hide()
        for uid, program in self._programs.items():
            program.serial.clear()
            program.sketch.console.clear()
            if program.compiled != "done":  # a finished build is still the one that runs
                program.compiled = ""
            if program.esp:
                program.esp.take_serial()
                if program.esp.can_control and self.engine.powered(uid):
                    program.esp.reset()
        self._perf.update(cycles=0, t=time.monotonic(), mhz=0.0)
        self._sync_board_power()
        self._refresh_live()

    def _speed_changed(self, index: int) -> None:
        if 0 <= index < len(SPEEDS):
            self.engine_thread.speed = SPEEDS[index][1]

    def _set_charge_flow(self, enabled: bool) -> None:
        theme.saved_settings().setValue("charge_flow", enabled)
        self.scene.set_charge_flow(enabled)
        if enabled:
            self._refresh_live()

    def _use_graphics_card(self) -> None:
        """Let the graphics card draw the map. Where there is none, or it fails, the processor does that by itself."""
        if QApplication.platformName() == "offscreen":
            return  # a selftest has no screen that a card could draw on
        settings = theme.saved_settings()
        # What the last start left: "starting" means that it ended before the card had drawn anything, maybe because of the card.
        state = str(settings.value("graphics_card", ""))
        if state.startswith("rests until "):
            if QDate.currentDate().toString(Qt.DateFormat.ISODate) < state.removeprefix("rests until "):
                self.drawn_by = "The processor draws the map, because the app could not start with the graphics card."
                return
            state = ""
        if state == "starting again":
            settings.setValue("graphics_card", "rests until " + QDate.currentDate().addDays(CARD_RESTS).toString(Qt.DateFormat.ISODate))
            return self._use_graphics_card()
        settings.setValue("graphics_card", "starting again" if state == "starting" else "starting")
        settings.sync()
        try:
            find_card()
        except RuntimeError as error:
            return self._card_fails(str(error))
        surface = MapSurface(self.view)
        surface.works.connect(self._card_works)
        surface.fails.connect(self._card_fails, Qt.ConnectionType.QueuedConnection)  # not while it draws
        self.view.use_graphics_card(surface)

    def _card_works(self, name: str) -> None:
        theme.saved_settings().setValue("graphics_card", "on")
        self.drawn_by = f"The map is drawn by {name}."

    def _card_fails(self, why: str) -> None:
        theme.saved_settings().setValue("graphics_card", "on")  # the next start looks again, maybe with another card
        self.view.use_graphics_card(None)
        self.drawn_by = f"The processor draws the map. {why}"

    def _theme_chosen(self, mode: str) -> None:
        app = QApplication.instance()
        if app is not None:
            if not theme.remember_theme(theme.apply_application_theme(app, mode)):
                self._set_status("Theme save failed", "The simulator could not write your theme preference.")
        for program in self._programs.values():
            program.sketch.refresh_theme()
            if program.web is not None:
                program.web.apply_theme()
        self.palette.refresh()
        self._schematic_canvas.viewport.set_colors(drawing_theme(mode))
        self._refresh_schematic()
        self.diagnostics.refresh()
        from main.qt.glass import invalidate_scene
        invalidate_scene(self)
        if self._resources is not None:
            self._resources._apply_current_theme()
        self._apply_icons()
        self._drawing.dress()
        self._show_place()
        self._show_builds()
        self.assistant.apply_theme(theme.Theme.active_theme)
        self.pins_panel.update()
        self.scene.update()
        self.view.redraw()
        self.update()

    def _new_part_id(self, kind: str) -> str:
        base = kind[:3]
        n = len(self.engine.parts)
        while True:
            pid = f"{base}{n:03d}"
            if pid not in self.engine.parts and pid not in self.scene.part_items and pid not in self.scene.boards:
                return pid
            n += 1

    def _show_empty_map(self, *_) -> None:
        """The words on an empty map make room for what a person is about to place or draw there."""
        self._no_circuit.setVisible(not (self.scene.boards or self.scene.part_items or self.scene.placing or self.view.drawing))

    def _pick_part(self, kind: str) -> None:
        if self.scene.editable:
            self._canvas_tabs.setCurrentWidget(self.view)
            self._drawing.end()
            if kind == "drawing":
                self._drawing.begin()
                return
            self.scene.begin_placement(kind)
            self.view.setFocus()

    def _place_part(self, kind: str, position: QPointF, rotation: int, mirrored: bool) -> None:
        """A person put it on the map. The words of a note come next, and an image takes the picture that was copied last."""
        props = {"picture": self._picture_text(image)} if kind == "image" and (image := copied_picture()) is not None else None
        if (uid := self._add_part(kind, position, rotation, mirrored, props)) in self.engine.parts and self.engine.parts[uid].ONLY_WORDS:
            QTimer.singleShot(0, self._part_card.write)

    def _add_part(self, kind: str, position: QPointF | None = None,
                  rotation: int = 0, mirrored: bool = False, props: dict | None = None) -> str | None:
        if not self.scene.editable:
            return None
        if kind.startswith("board:"):
            uid = self.scene.add_board(kind.removeprefix("board:"), position)
            if uid is not None:
                self._sync_programs()
                if self._circuit_on:
                    self._sync_board_power()
                self._select_board(uid, edit=True)
                self.view.ensureVisible(self.scene.boards[uid].sceneBoundingRect(), 24, 24)
            return uid
        pid = self._new_part_id(kind)
        part = create_part(kind, pid, props)
        if part is None:
            return None
        with self.engine_thread.lock:
            self.engine.add_part(part)
        self.scene.add_part(part, position, rotation, mirrored)
        item = self.scene.part_items[pid]
        if position is None:
            self.view.ensureVisible(item.sceneBoundingRect(), 24, 24)
        else:
            self.scene.clearSelection()
            item.setSelected(True)
        self._sync_parts_panel()
        self._refresh_live()
        return pid

    def _add_wire(self, a_item: str, a_pad: str, b_item: str, b_pad: str) -> None:
        self.scene.wire((a_item, a_pad), (b_item, b_pad))

    def _push_wires(self) -> None:
        self.scene.update_power_flows()
        with self.engine_thread.lock:
            keys = self._board_keys()
            wires, live = self.scene.engine_wires(), self.engine.live
            if keys != self.engine.board_keys:
                self.engine.configure_boards(keys)
            if not live or wires != self.engine.wires:  # a part that only moved leaves a paused circuit alone
                self.engine.set_wires(wires)
            self._update_uart_links()
            self.scene.refresh_wires(self.engine.hub)
        if live:
            self._refresh_live()
        self._sync_inspector()
        if not self._programs and not keys:
            self._update_controls()
        self._queue_edit()

    def _ask_delete_part(self, part_id: str) -> None:
        """Somebody deletes a part on the map. A board takes a sketch with it, so that needs a word first."""
        if part_id not in self.scene.boards or self.scene.editable and board_sketches.may_delete_board(self, part_id):
            self._delete_part(part_id)

    def _delete_part(self, part_id: str) -> None:
        if not self.scene.editable:
            return
        if part_id in self.scene.boards:
            self.scene.remove_board(part_id)
            self._sync_programs()
            if self._circuit_on:
                self._sync_board_power()
            return
        with self.engine_thread.lock:
            if self.engine.live:
                self._removed_parts[part_id] = self.engine.parts[part_id]
            self.engine.remove_part(part_id)
        self.scene.remove_part(part_id)
        self._sync_parts_panel()

    def _edit_properties(self, part_id: str, focus_property=None) -> None:
        part = self.engine.part(part_id)
        if part is None or not self._can_edit_properties(part):
            return
        if part.KIND == "drawing":
            self._drawing.begin(part_id)
            return
        if part.ONLY_WORDS and self._part_card.part is part:
            self._part_card.show()
            if self._part_card.write():
                return
        dlg = PropertyDialog(part, self, focus_property=focus_property)
        if not dlg.exec() or self.engine.part(part_id) is not part:
            return
        self._set_properties(part_id, dlg.values, focus_property)

    def _set_properties(self, part_id: str, values: dict, focus_property=None) -> None:
        part = self.engine.part(part_id)
        if part is None or not self._can_edit_properties(part, values):
            return
        with self.engine_thread.lock:
            self.engine.change_part(part_id, values)
            if hasattr(item := self.scene.part_items[part_id], "show_setting"):
                item.show_setting(focus_property, linger=focus_property is not None)
        self._history_timer.start(0)
        self.view.redraw()
        self._refresh_live()

    def _can_edit_properties(self, part, names=()) -> bool:
        """Whether these properties of the part can change now, or all of them."""
        return self.scene.editable or (self._controls_live() and (
            isinstance(part, (ResistorPart, MultimeterPart, *SUPPLIES, *WIRELESS))
            or bool(part.LIVE) and set(names or part.prop_defs()) <= set(part.LIVE)))

    def _controls_live(self) -> bool:
        """Knobs and values stay usable while a running circuit waits for an upload."""
        return not self._compiling or any(program.active for program in self._programs.values())

    def _update_circuit_editing(self, editable) -> None:
        if editable and not self.scene.editable and self._history:
            self._keep_run_values()
        if not (editable and self.engine.live):
            self._removed_parts.clear()
        self.scene.set_editable(editable)
        if not editable:
            self._drawing.end()
        self._schematic_canvas.viewport.can_rewire = editable
        self._inspector_page.set_editable(self._controls_live())
        self.palette.update_availability(self._can_place_component)
        self._update_palette_hint()

    def _can_place_component(self, kind):
        return self.scene.editable and (not kind.startswith("board:")
                                        or self.scene.can_add_board(kind.removeprefix("board:")))

    def _update_palette_hint(self, label: str = "") -> None:
        if not self.scene.editable:
            hint = "Pause or stop the simulation to edit the circuit."
        elif label:
            hint = f"Click the canvas to place {label}."
            hint += " Esc cancels." if isinstance(self.scene._placement, BoardItem) else " R rotates, M mirrors, Esc cancels."
        else:
            hint = ("Click or drag from a terminal to wire it. Drag over empty space or Ctrl+click to select several "
                    "parts. Hold the middle or right button to move around, scroll to zoom.")
        self.palette.hint.setText(hint)

    def _interact(self, part_id: str, pressed: bool, key: str = "") -> None:
        self.engine.press(part_id, pressed, key)

    def _hold_button(self, part_id: str, key: str = "") -> None:
        if (part := self.engine.part(part_id)) is not None:
            self.engine.hold(part_id, key not in part.held if key else not part.held, key)

    def _prop_changed(self, part_id: str, prop: str, value) -> None:
        self.engine.set_slider(part_id, prop, value)

    def _set_supply_control(self, part_id, prop, value):
        with self.engine_thread.lock:
            part = self.engine.part(part_id)
            if part is None or not self._controls_live() or prop not in part.LIVE and not isinstance(part, (*SUPPLIES, MultimeterPart)):
                return
            self.engine.change_part(part_id, {prop: value}, control=True)
            self.engine.measure()
            self.scene.part_items[part_id].refresh()
        self._history_timer.start(160)

    def _uart_rate(self, uid, uart=0) -> float | None:
        program = self._programs.get(uid)
        return None if program is None else program.esp.rates.get(uart) if program.esp else program.baud

    def _send_serial(self, uid, data: bytes, uart: int = 0, sent: float | None = None) -> None:
        """Bring bytes to a board's RX pin that were sent at the baud rate ``sent``."""
        if not self.engine.powered(uid):
            return
        program = self._programs.get(uid)
        if program is not None:
            program.rx_light.note(time.monotonic())
        if program is not None and program.esp:
            program.esp.send(data, uart, sent)
        elif self.engine.runs(uid):
            data = received(data, sent, self._uart_rate(uid, uart))
            self.engine.post(lambda payload=data: self.engine.feed_serial(payload, uid))

    def _esp_uarts_changed(self, uid) -> None:
        if (program := self._programs.get(uid)) is not None:
            program.serial.set_baud(program.esp.rates.get(0))
            self._update_uart_links()

    def _update_uart_links(self) -> None:
        """Find which UART's TX is wired to which UART's RX, and say in the Serial page what is wrong with a line."""
        hub, ports, notes = self.engine.hub, {}, defaultdict(list)
        net_of = lambda uid, pin: hub.term_net.get((MCU, board_pin(uid, pin)))
        for uid, board in self.scene.boards.items():
            session = self._programs[uid].esp if uid in self._programs else None
            usual = board.esp.uart_pins if board.esp else board.avr.UART_PINS
            for uart, pins in ((session.uarts if session else None) or ({0: usual} if usual else {})).items():
                ports[uid, uart] = pins
        talkers = {port: net for port, (tx, _) in ports.items() if (net := net_of(port[0], tx)) is not None}
        self._tx_pins = {port: (MCU, board_pin(port[0], ports[port][0])) for port in talkers}
        listeners = {port: net_of(port[0], rx) for port, (_, rx) in ports.items() if rx is not None}
        plain = {}  # wires that reach other pins of an Uno or ATtiny, where its sketch may use SoftwareSerial
        for uid, uno in self.engine.unos.items():
            for pin in uno.chip.PINS:
                if pin not in (uno.chip.UART_PINS or ()) and (net := net_of(uid, pin)) is not None:
                    plain.setdefault(net, (uid, []))[1].append(board_pin(uid, pin))

        def grounded(sender, reader):
            on_usb = self.scene.boards[sender].usb_enabled and self.scene.boards[reader].usb_enabled
            if hub.ground_of(sender) == hub.ground_of(reader) or on_usb:  # USB joins their grounds on Play
                return True
            notes[reader].append(f"No common ground with {self._short_title(sender)}. Wire the GND pins together.")

        self._uart_links, self._soft_lines, reads = {}, {}, {}
        for (uid, uart), net in talkers.items():
            rivals = [port for port, other in talkers.items() if other == net and port != (uid, uart)]
            for rival, _ in rivals:
                notes[uid].append(f"TX is wired to TX of {self._short_title(rival)}. Wire each TX to the other RX.")
            if net in plain and not rivals and grounded(uid, plain[net][0]):
                self._soft_lines[uid, uart] = board_pin(uid, ports[uid, uart][0])
            for (peer, peer_uart), heard in listeners.items():
                if heard != net or rivals:
                    continue
                title, sent, read = self._short_title(uid), self._uart_rate(uid, uart), self._uart_rate(peer, peer_uart)
                if not grounded(uid, peer):
                    continue
                self._uart_links.setdefault((uid, uart), []).append((peer, peer_uart))
                if sent and read and abs(sent / read - 1) > .045:
                    sent, read = (rate_name(rate, MONITOR_BAUD_RATES) for rate in (sent, read))
                    notes[peer].append(f"{title} sends at {sent} baud and this board reads at {read}. "
                                       "Use the same rate in both sketches.")
        for (uid, uart), net in listeners.items():
            if net in plain and net not in talkers.values() and (rate := self._uart_rate(uid, uart)):
                sender, pins = plain[net]
                if grounded(sender, uid):
                    reads[board_pin(uid, ports[uid, uart][1])] = (uid, uart), rate, tuple(pins)
        with self.engine_thread.lock:
            self.engine.set_serial_lines({key: plain[talkers[port]][0] for port, key in self._soft_lines.items()}, reads)
        for uid, program in self._programs.items():
            program.serial.set_link_note("\n".join(dict.fromkeys(notes[uid])))

    def _receive_serial(self, uid, data, uart: int = 0, sent: float | None = None) -> None:
        if (program := self._programs.get(uid)) is not None:
            program.tx_light.note(time.monotonic())  # on every UART, so a link between two boards shows too
            if data and (pin := self._tx_pins.get((uid, uart))) is not None:  # a start bit, the lowest bit first, a stop bit
                self.engine.hub.sent[pin] = "0" + f"{data[-1]:08b}"[::-1] + "1"
            if uart == 0:  # the UART behind the board's USB plug
                program.serial.append_bytes(received(data, sent, program.serial.rate))
            if program.esp.can_send and self.engine.powered(uid) if program.esp else self.engine.runs(uid):
                for peer, peer_uart in self._uart_links.get((uid, uart), ()):
                    self._send_serial(peer, data, peer_uart, sent)
                if sent and (key := self._soft_lines.get((uid, uart))) is not None:
                    self.engine.post(lambda: self.engine.send_line(key, bytes(data), sent))

    def _on_watchdog_reset(self, _uid: str, reason: str) -> None:
        self._set_status("watchdog reset" if reason == "watchdog" else "sketch restarted", reason)

    # ── live refresh ─────────────────────────────────────────────────────────
    def _sync_parts_panel(self) -> None:
        self._sync_inspector()
        self._refresh_live()

    def _sync_inspector(self) -> None:
        """Give each part a card under the boards it is wired to, and under its own heading when there is none."""
        with self.engine_thread.lock:
            parts = {pid: self.engine.parts[pid] for pid in self.engine.part_order
                     if pid in self.engine.parts and not self.engine.parts[pid].ONLY_WORDS}
            self._part_boards = boards_by_part(self.engine.hub, parts,
                                               {uid: self.scene.wired_to(uid) for uid in self.scene.boards})
        if self._programs:
            wired = [part for uid, part in parts.items() if self._active_board in self._part_boards[uid]]
            radio = [part for part in parts.values() if isinstance(part, WIRELESS)]
            loose = [part for uid, part in parts.items() if not self._part_boards[uid] and part not in radio]
            groups = (("Wired to this board", wired), ("Reached by radio", radio), ("Not wired to a board", loose))
        else:
            groups = (("Components", list(parts.values())),)
        self._board_panel.setVisible(bool(self._programs))
        empty = not (self.scene.boards or self.scene.part_items)
        self._no_circuit.setText("Nothing is here yet. Choose a board or a component on the Components page on the right, or ask the AI for a circuit."
                                 if self._project_open else "No project open")
        self._show_empty_map()
        self._no_drawing.setVisible(empty)
        self._no_values.setVisible(not (parts or self._programs))
        self._inspector_page.sync([group for group in groups if group[1]])
        self._selection_changed()

    def _set_status(self, text: str, tooltip: str = "") -> None:
        self._status_text = text
        if self._status_chip.text() != text:
            self._status_chip.setText(text)
        self._status_chip.setToolTip(tooltip)

    def _refresh_damage_status(self) -> None:
        """Say in the toolbar that something burned out, since the broken part itself carries no label."""
        if self._status_text != "running":
            return
        broken = [(self.scene.boards.get(uid) or self.scene.part_items.get(uid))
                  for uid, alert in tuple(self.engine.stress_alerts.items()) if alert[2]]
        names = [item.title if isinstance(item, BoardItem) else item.caption() for item in broken if item is not None]
        weak = [self.scene.boards[uid].title for uid in self.engine.undervolt if uid in self.scene.boards]
        text = f"running · {len(names)} burned out" if names else "running · undervolt" if weak else "running"
        if self._status_chip.text() != text:
            self._status_chip.setText(text)
            self._status_chip.setToolTip(
                f"{', '.join(names)}. Press Reset to repair." if names else
                f"USB power is overloaded on {', '.join(weak)}. Use an external supply." if weak else "")
            if weak and not names:  # the warning comes and goes with the servos, so keep its room in the toolbar
                self._status_chip.setMinimumWidth(self._status_chip.sizeHint().width())

    def _report_brownout(self, uid) -> None:
        program = self._programs.get(uid)
        if program is not None and program.esp is not None and program.active:
            # What an ESP32 prints on its UART as its supply gives way.
            program.serial.append_bytes(b"\r\nBrownout detector was triggered\r\n\r\n")

    def _update_window_title(self) -> None:
        program = self._programs.get(self._active_board)
        name = program.image.name if program and isinstance(program.image, Path) else ""
        if self._project_open:
            name = f"{self._project_label} ({name})" if name else self._project_label
            if self.autosave.problem:
                name += " (not saved)"
        title = f"MCU Simulator — {name}" if name else "MCU Simulator"
        if title != self._last_title:
            self._last_title = title
            self.setWindowTitle(title)

    def _refresh_frame(self) -> None:
        for uid, program in self._programs.items():
            if program.esp and self.engine.powered(uid):
                program.esp.poll_gpio()
        if self.isMinimized() or not self.view.isVisible():
            return
        # A circuit that lags behind the clock catches up first, but drawing always gets a fifth of the time.
        if self.engine_thread.behind > .01 and time.monotonic() - self._last_frame < 5 * self.view.frame_seconds:
            return
        lock = self.engine_thread.lock
        # A busy CPU slice may skip this frame without blocking the canvas event loop.
        if lock.acquire(timeout=0.002):
            self._last_frame = time.monotonic()
            try:
                self.engine.look()
                self._refresh_canvas(self.engine.cpu_cycles())
            finally:
                lock.release()

    def _refresh_canvas(self, cycles: int) -> None:
        elapsed = self.engine.circuit_seconds if self._bench_state != "stopped" else cycles / self.engine.freq
        self.scene.refresh_wires(self.engine.hub, elapsed)
        now = time.monotonic()
        for uid, board in self.scene.boards.items():
            uno, program = self.engine.unos.get(uid), self._programs.get(uid)
            state = self.engine.board_power.get(uid, BoardPower())
            fed = state.ready or state.brownout
            tx, rx = ((program.tx_light.level_at(now), program.rx_light.level_at(now)) if fed and program else (0.0, 0.0))
            rail = self.engine.hub.mcu.get(board_pin(uid, UNO_VCC), {})
            rgb = program.esp.rgb.get(board.esp.rgb_pin) if fed and program and program.esp else 0
            if rgb is None:  # until the sketch lights it, the RGB LED is the data lamp of a board without another
                rgb = DATA_RGB if max(tx, rx) and not board.lamps.keys() & {"tx", "data"} else 0
            lamps = program.esp.lamps() if fed and program and program.esp else {}
            board.set_lamps(on=rail.get("strength", 1.0) if fed else 0.0, tx=tx, rx=rx, data=max(tx, rx), rgb=rgb,
                            l=uno.light.brightness_at(uno.machine.cpu.cycles) if uno and uno.machine else lamps.get("l", 0.0), flash=lamps.get("flash", 0.0),
                            **{f"led{number}": level if fed else 0.0 for number, level in enumerate(self.engine.board_lights(uid))})
        self.scene.refresh_animation(None if self.engine.away else cycles)

    def _refresh_live(self) -> None:
        for uid, program in self._programs.items():
            if program.esp:
                program.esp.poll()
                for uart, sent, data in program.esp.take_serial():
                    self._receive_serial(uid, data, uart, sent)
        for uid, data in self.bridge.take_serial().items():
            self._receive_serial(uid, data, sent=self._uart_rate(uid))
        for (uid, uart), data in self.bridge.take_lines().items():
            self._send_serial(uid, data, uart)

        lock = self.engine_thread.lock
        if not lock.acquire(timeout=0.002):
            return
        try:
            self.engine.look()
            cycles = self.engine.cpu_cycles()
            self.engine.measure()
            names = Counter(board.name for board in self.scene.boards.values())
            self.engine.air.sync(self.engine.parts.values(), {uid: self._build_name(uid, names)
                                                              for uid, board in self.scene.boards.items() if board.esp})
            uno_cycles = max((uno.machine.cpu.cycles for uno in self.engine.unos.values() if uno.machine), default=0)
            alerts = self.engine.alerts
            self.scene.refresh_stress(self.engine.map_alerts, self.engine.stress_exposure)
            self._refresh_damage_status()
            if not self._frame_timer.isActive():
                self._refresh_canvas(cycles)
            self.scene.refresh_parts()
            if self._chip_page.isVisibleTo(self) and self._active_board in self._programs:
                self._chip_page.refresh(self, self._active_board)
            elif self.pins_panel.isVisibleTo(self):
                self._refresh_pins(self._programs.get(self._active_board))
            elif self._inspector_page.isVisibleTo(self):
                self._refresh_board_panel()
                self._inspector_page.refresh()
            if self._part_card.isVisible():
                self._part_card.refresh(self._can_edit_properties(self._part_card.part), self._controls_live())
        finally:
            lock.release()
        self.diagnostics.watch(alerts, references(self.scene) if alerts else {})

        for uid, program in self._programs.items():
            if program.web is not None:
                program.web.refresh(program.web.isVisibleTo(self) and self.isVisible(), self.engine.air.status.get(uid))

        self.pc_camera.sync([uid for uid, program in self._programs.items() if program.esp and program.esp.state == "running"
                             and (status := self.engine.air.status.get(uid)) and status.camera])
        now = time.monotonic()
        elapsed = now - self._perf["t"]
        if elapsed >= 0.75:
            mhz = (uno_cycles - self._perf["cycles"]) / elapsed / 1e6
            self._perf.update(cycles=uno_cycles, t=now, mhz=mhz)
            if self.engine.running and self._firmware_name and self._status_chip.text() == "running":
                self._status_chip.setToolTip(
                    f"Effective CPU rate: {mhz:.1f} MHz (target 16 MHz)")

    def _pin_infos(self, uid):
        """What tells the state of a running board's pin, or None with the reason."""
        program, board, hub = self._programs[uid], self.scene.boards[uid], self.engine.hub
        infos = None
        if self.engine.powered(uid):
            if board.esp is None:
                machine = self.engine.unos[uid].machine
                infos = machine.pin_info if machine is not None else None
            elif program.esp and program.esp.gpio_ready:
                infos = lambda pin: hub.mcu[board_pin(uid, pin)]
        return infos, ("" if infos else "Press Play to see live values" if not program.active
                       else "This chip is empty" if board.chip and self.engine.powered(uid)
                       else "Starting" if self.engine.powered(uid) else "This board has no power")

    def _refresh_pins(self, program) -> None:
        uid, hub = self._active_board, self.engine.hub
        board = self.scene.boards.get(uid)
        if program is None or board is None:
            return
        key = uid, hub, hub.wire_style_revision, tuple(
            part.resistance for part in self.engine.parts.values() if part.KIND == "resistor")
        if key != self._pin_wiring_key:
            self._pin_wiring_key = key
            self._pin_wiring = pin_connections(hub, uid, board.esp.gpio_pins if board.esp else board.avr.PINS,
                                               self._short_title)
        infos, hint = self._pin_infos(uid)
        self.pins_panel.refresh(self._pin_wiring, infos, hub, board_id=uid, hint=hint,
                                run=program.running_source if program.active else None)

    def _short_title(self, uid) -> str:
        if (item := self.scene.part_items.get(uid)) is not None:
            return item.caption()
        return self.scene.boards[uid].reference if uid in self.scene.boards else uid

    def _refresh_board_panel(self) -> None:
        uid = self._active_board
        if uid in self._programs and uid in self.scene.boards:
            board = self.scene.boards[uid]
            self._board_panel.show_keys(board, self.trigger_keys.fields)
            self._board_panel.show_camera(self.pc_camera if board.esp and board.esp.camera else None, uid)
            self._board_panel.refresh(board.title, self._board_reading(uid) | {"own_ma": board.own_ma})

    def _board_reading(self, uid) -> dict:
        program, board = self._programs[uid], self.scene.boards[uid]
        alert = self.engine.alerts.get(uid)
        session = program.esp
        if uid in self.engine.damaged_boards:
            status = "Burned out. Press Reset to repair it."
        elif alert is not None:
            status = f"{alert[0]}. {alert[1]}"
        elif not program.active:
            status = "Stopped"
        elif not self.engine.powered(uid):
            status = "Waiting for power"
        elif program.paused:
            status = "Paused"
        else:
            status = "Starting" if session and session.state in ("preparing", "starting") else "Running"
        source = program.running_source
        if board.chip:
            sketch = holds(self, uid)
        elif source is None:
            sketch = "Nothing uploaded yet"
        else:
            changed = source != program.sketch.current_code()
            sketch = source.name + (" (the editor has changes that are not uploaded)" if changed else "")
        links = [self.scene.boards[other].title for other in self.scene.wired_to(uid) if other in self.scene.boards]
        return {
            "Status": status,
            "Power": self.engine.usb_reading(uid) or board.power_note,
            **(dict(zip(("Receives", "Delivers"), (reading.text() for reading in self.engine.measure().board(uid)))) if program.active else {}),
            "Sketch": sketch,
            "Speed": (f"{self._perf['mhz']:.1f} MHz of 16 MHz" if session is None and status == "Running" else ""),
            "Wired to": ", ".join(links),
            **self._radio_reading(uid),
        }

    def _locked(self, function):
        """The same function for another thread than the engine's."""
        def call(*arguments):
            with nullcontext() if self.engine.away else self.engine_thread.lock:  # its own process takes one question after the other
                return function(*arguments)
        return call

    def _camera_pins(self, uid):
        """Where a board has its camera, for the radio as the board starts."""
        board = self.scene.boards.get(uid)
        return board.esp.camera if board is not None and board.esp else None

    def _radio_reading(self, uid) -> dict:
        """What the board does by radio, once its sketch uses it."""
        if (status := self.engine.air.status.get(uid)) is None:
            return {}
        joined = f"{status.network} · {status.address or 'waiting for an address'}" if status.network else ""
        own = f"Own network {status.access_point}" if status.access_point else ""
        return {"WiFi": "\n".join(filter(None, (joined, own))), "Bluetooth": "On" if status.bluetooth else "",
                "page": status.page}

    # ── painting ─────────────────────────────────────────────────────────────
    def _glass_panes(self) -> list:
        from main.qt.glass import pane_radius
        radius = pane_radius(self.height())
        panes = []
        widgets = (self._toolbar, self._canvas_tabs, self._drawer)
        for widget in widgets:
            if widget is None or not widget.isVisible():
                continue
            top_left = widget.mapTo(self, QPoint(0, 0))
            panes.append((QRect(top_left, widget.size()), radius))
        return panes

    def paintEvent(self, event) -> None:
        from main.qt.glass import paint_scene
        paint_scene(self, self._glass_panes())
        self.finish_frame()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not hasattr(self, "_root_layout"):
            return
        from main.qt.glass import pane_gutters
        side, edge, handle = pane_gutters(self.width(), self.height())
        self._root_layout.setContentsMargins(side, edge, side, side)
        self._root_layout.setSpacing(edge * 2)
        self._splitter.setHandleWidth(handle)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.trigger_keys.watch()

    def closeEvent(self, event) -> None:
        if not self._confirm_project_change():
            event.ignore()
            return
        self.autosave.forget()
        self._drop_links()
        self._ui_timer.stop()
        self._frame_timer.stop()
        self._history_timer.stop()
        self._cancel_builds()
        self._drop_ghost_folder()
        self.assistant.shut_down()
        if self._resources is not None:
            self._resources.shut_down()
        if self._ticket_window is not None:
            self._ticket_window.close()
        if self._monaco is not None:
            self._monaco.retire()
        for uid in tuple(self._programs):
            self._close_program(uid)
        self.engine_thread.stop()
        self.engine.close()
        self.engine.air.close()
        self.pc_camera.close()
        self._power_timer.stop()
        self.diagnostics.checker.close()
        settings = theme.saved_settings()
        if str(settings.value("graphics_card")).startswith("starting"):  # it never had to draw, so nothing went wrong
            settings.setValue("graphics_card", "on")
        super().closeEvent(event)
