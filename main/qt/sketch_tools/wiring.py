"""The workspace's source-driven native Schematic page."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path
import re
from threading import Thread
from uuid import uuid4

from PySide6.QtCore import QIODevice, QSaveFile, QSignalBlocker, QStandardPaths, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHeaderView, QHBoxLayout, QLabel, QScrollArea, QSizePolicy,
    QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from main.core.theme import Theme
from main.qt.combo_popup import install_combo_popup
from main.qt.icons import ActionButton, IconLabel
from main.qt.theme import tips_only_when_cut

from .boards import logical_pin_label, reference_header
from .parts import ground_sockets, sketch_diagram
from .wiring_canvas import WiringCanvas, diagram_png
from .wiring_dialogs import GroundSocketsDialog, open_wiring_notice
from .wiring_scene import WiringScene
from .wiring_theme import drawing_theme


_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_DRAWING_MINIMUM = 229
_PATH_ROLE = Qt.ItemDataRole.UserRole + 1


def _snapshots_directory():
    pictures = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
    return (Path(pictures) if pictures else Path.home() / "Pictures") / "MCU Flasher Snapshots"


class WiringPane(QWidget):
    source_line_selected = Signal(object, int)
    _export_finished = Signal(object, object, bytes)

    def __init__(self, parent):
        super().__init__(parent)
        self.active = False
        self.board = None
        self._variant_by_target = {}
        self._ground_selection = {}
        self._source_path = None
        self._references = ()
        self._issues = ()
        self._has_wiring_comment = False
        self._drawing_data = None
        self._scenes = ()
        self._export = None
        self._closed = False
        self._header_mode = None
        self._export_finished.connect(self._finish_export, Qt.ConnectionType.QueuedConnection)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(6)
        self._header = QGridLayout()
        self._header.setSpacing(2)
        self._header.setColumnStretch(0, 1)
        actions = QHBoxLayout()
        actions.setSpacing(2)
        self.save_button = ActionButton("Save diagram", self, icon_name="save")
        self.save_button.setAccessibleName("Save diagram")
        self.save_button.setToolTip("Save a PNG to MCU Flasher Snapshots in Pictures.")
        self.save_button.setProperty("wiringAction", True)
        self.save_button.setFixedHeight(28)
        self.save_button.clicked.connect(self._save_snapshot)
        self.save_button.setEnabled(False)
        actions.addWidget(self.save_button)

        self.ground_button = ActionButton("Ground sockets", self, icon_name="pin")
        self.ground_button.setAccessibleName("Ground sockets")
        self.ground_button.setToolTip("Choose a board ground socket for each connected device.")
        self.ground_button.setProperty("wiringAction", True)
        self.ground_button.setFixedHeight(28)
        self.ground_button.clicked.connect(self._choose_ground_sockets)
        self.ground_button.setEnabled(False)
        actions.addWidget(self.ground_button)

        self.pin_count = QComboBox(self)
        self.pin_count.setObjectName("schematic-pin-count")
        self.pin_count.setAccessibleName("Schematic board pin count")
        self.pin_count.setToolTip("Choose the pin count printed on your board's pinout. This changes the drawing.")
        self.pin_count.setPlaceholderText("Pin count")
        self.pin_count.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.pin_count.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.pin_count.setFixedHeight(28)
        self.pin_count.currentIndexChanged.connect(self._choose_variant)
        install_combo_popup(self.pin_count)
        self.pin_count.hide()
        actions.addWidget(self.pin_count)
        actions.addStretch(1)
        self._header.addLayout(actions, 0, 0)

        self._help_actions = QWidget(self)
        utilities = QHBoxLayout(self._help_actions)
        utilities.setContentsMargins(0, 0, 0, 0)
        utilities.setSpacing(2)
        self.warning_button = ActionButton("", self._help_actions, icon_name="warning")
        self.warning_button.setObjectName("wiring-warning-button")
        self.warning_button.setAccessibleName("Important wiring notice")
        self.warning_button.setToolTip("Important wiring notice")
        self.warning_button.clicked.connect(lambda: open_wiring_notice(self))
        self.help_button = ActionButton("", self._help_actions, icon_name="info")
        self.help_button.setAccessibleName("Schematic guide")
        self.help_button.setToolTip("Schematic guide and pin comments")
        for button in (self.warning_button, self.help_button):
            button.setProperty("wiringHelp", True)
            utilities.addWidget(button)
        self._header.addWidget(self._help_actions, 0, 1, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(self._header)
        self.caption = QLabel("Sketch wiring", self)
        self.caption.setTextFormat(Qt.TextFormat.PlainText)
        self.caption.setObjectName("viewer-status")
        self.caption.setMinimumHeight(26)
        self.caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        caption_row = QHBoxLayout()
        caption_row.addWidget(self.caption, 1)
        self.beta_tag = QLabel("Beta", self)
        self.beta_tag.setObjectName("wiring-beta")
        caption_row.addWidget(self.beta_tag)
        layout.addLayout(caption_row)

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("wiring-scroll")
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        details = QWidget(self.scroll)
        details.setObjectName("wiring-details")
        body = QVBoxLayout(details)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(6)
        self.scroll.setWidget(details)
        layout.addWidget(self.scroll, 1)

        self.drawing = QStackedWidget(details)
        self.drawing.setMinimumHeight(_DRAWING_MINIMUM)
        self.placeholder = QLabel("Select a board and add a wiring comment to draw a schematic.", self.drawing)
        self.placeholder.setTextFormat(Qt.TextFormat.PlainText)
        self.placeholder.setObjectName("viewer-empty")
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setWordWrap(True)
        self.placeholder.setMargin(8)
        self.drawing.addWidget(self.placeholder)
        self.canvas = WiringCanvas(self.drawing)
        self.canvas.viewport.resized.connect(self._follow_pane)
        self.drawing.addWidget(self.canvas)
        body.addWidget(self.drawing, 4)

        body.addWidget(IconLabel("Pin references", details, icon_name="file"))
        self.references = QTreeWidget(details)
        tips_only_when_cut(self.references)
        self.references.setAccessibleName("Sketch pin references")
        self.references.setHeaderLabels(["Reference", "Line"])
        self.references.setUniformRowHeights(True)
        self.references.setRootIsDecorated(False)
        self.references.setMinimumHeight(76)
        self.references.setMaximumHeight(145)
        self.references.header().setStretchLastSection(False)
        self.references.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.references.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.references.itemActivated.connect(self._go_to_line)
        body.addWidget(self.references, 1)
        self._fit_header()

    @property
    def has_sketch_board(self):
        return self.board is not None

    @property
    def can_open(self):
        return self.has_sketch_board and self._has_wiring_comment

    def _go_to_line(self, item, _column):
        line = item.data(0, Qt.ItemDataRole.UserRole)
        if line is not None:
            self.source_line_selected.emit(item.data(0, _PATH_ROLE), line)

    def first_issue(self):
        return self._issues[0] if self._issues else None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_header()

    def _fit_header(self):
        width = self.width()
        has_counts = bool(self.board and self.board.pin_counts)
        narrow = width < 162 and has_counts
        compact = width < (340 if has_counts else 244)
        full = width >= (428 if has_counts else 330)
        size = 24 if width < 176 else 28
        mode = narrow, compact, full, size
        if mode == self._header_mode:
            return
        self._header_mode = mode
        for button, label, short in (
            (self.save_button, "Save diagram", "Save PNG"),
            (self.ground_button, "Ground sockets", "Grounds"),
        ):
            button.setMinimumWidth(24 if compact else 0)
            button.setMaximumWidth(24 if compact else 16777215)
            button.setText("" if compact else label if full else short)
            button.setAccessibleName(label)
        self.pin_count.setFixedWidth(50 if narrow else 84)
        self.pin_count.setPlaceholderText("Pins" if narrow else "Pin count")
        for index in range(self.pin_count.count()):
            count = self.pin_count.itemData(index)
            self.pin_count.setItemText(index, str(count) if narrow else f"{count} pins")
        self.warning_button.setFixedSize(size, 28)
        self.help_button.setFixedSize(size, 28)
        row, column = (1, 0) if narrow else (0, 1)
        if self._header.itemAtPosition(row, column) is None:
            self._header.removeWidget(self._help_actions)
            self._header.addWidget(self._help_actions, row, column, Qt.AlignmentFlag.AlignRight)

    def set_board(self, board):
        if board and board.pin_counts:
            board = replace(board, pin_count=self._variant_by_target.get(board.pin_counts, board.pin_count))
        if board == self.board:
            return
        self.board = board
        counts = board.pin_counts if board else ()
        with QSignalBlocker(self.pin_count):
            self.pin_count.clear()
            for count in counts:
                self.pin_count.addItem(str(count) if self.width() < 162 else f"{count} pins", count)
            self.pin_count.setCurrentIndex(self.pin_count.findData(board.pin_count) if counts else -1)
        self.pin_count.setVisible(bool(counts))
        self._fit_header()
        self._refresh_if_active()

    def _choose_variant(self, index):
        if index < 0 or self.board is None:
            return
        count = self.pin_count.itemData(index)
        self._variant_by_target[self.board.pin_counts] = count
        self.board = replace(self.board, pin_count=count)
        self._refresh_if_active()

    def set_source(self, path, references, issues=()):
        if (path, references, issues) == (self._source_path, self._references, self._issues):
            return
        if path != self._source_path:
            self._ground_selection.clear()
        self._source_path, self._references, self._issues = path, references, issues
        self._has_wiring_comment = any(ref.operation == "Pin comment" for ref in references)
        self._refresh_if_active()

    def _refresh_if_active(self):
        if self.active:
            if self.can_open:
                self._refresh_diagram()
            else:
                self.set_active(False)

    def _refresh_diagram(self):
        profile = self.board.pinout
        items = []
        rows = [(f"Wiring comment · {issue.message}", issue.path, issue.line) for issue in self._issues[:50]]
        for ref in self._references[:500]:
            header = reference_header(ref, profile)
            name = header.label if header else logical_pin_label(ref, self.board)
            rows.append((f"{name} · {ref.detail}", ref.path, ref.line))
        for text, path, line in rows:
            item = QTreeWidgetItem([text, str(line)])
            item.setToolTip(0, f"{text}\n{path.name}" if path else text)
            item.setData(0, Qt.ItemDataRole.UserRole, line)
            item.setData(0, _PATH_ROLE, path)
            items.append(item)
        if not items or len(self._references) > 500:
            text = ("No pin references yet" if not items
                    else f"{len(self._references) - 500} more references in this sketch")
            item = QTreeWidgetItem([text, ""])
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            items.append(item)
        self.references.clear()
        self.references.addTopLevelItems(items)

        self._drawing_data = sketch_diagram(self._references, self.board, self._ground_selection.get(self._ground_key()))
        self._scenes = WiringScene(self._drawing_data), WiringScene(self._drawing_data, both_sides=True)
        self.canvas.set_scene(self._best_scene(), Theme.active_theme)
        self.drawing.setCurrentWidget(self.canvas)
        self.save_button.setEnabled(self._export is None)
        self.ground_button.setEnabled(bool(self._drawing_data["grounds"]))
        board = self._drawing_data["parts"][0]
        name = self.board.label
        count = board.get("headerCount")
        layout = "Logical GPIO" if board["logical"] else "Sketch wiring"
        caption = " · ".join(filter(None, (name, f"{count} pins" if count else "", layout)))
        detail = [caption]
        if profile:
            detail.extend((profile.name, profile.source_url))
        elif board["type"] == "esp32-board":
            detail.append("The pads show the sketch's GPIO connections. Check your board's pinout for physical positions.")
        detail.extend(self._drawing_data["warnings"])
        self._save_message(caption, "\n".join(detail))

    def _best_scene(self):
        """One column of parts suits a narrow pane, parts on both sides a wide one."""
        return max(self._scenes, key=self.canvas.viewport.fit_scale)

    def _follow_pane(self):
        if self._scenes and (scene := self._best_scene()) is not self.canvas.viewport.scene:
            self.canvas.set_scene(scene, Theme.active_theme)

    def set_active(self, active):
        active = active and self.can_open
        if self.active == active:
            return
        self.active = active
        if active:
            self._refresh_diagram()
        else:
            self._drawing_data = None
            self._scenes = ()
            self.canvas.set_scene(None, Theme.active_theme)
            self.references.clear()
            self.drawing.setCurrentWidget(self.placeholder)
            self.save_button.setEnabled(False)
            self.ground_button.setEnabled(False)

    def _save_snapshot(self):
        scene = self.canvas.viewport.scene
        if scene is None or self._source_path is None or self._export is not None:
            return
        stem = re.sub(r"[^\w.-]+", "-", self._source_path.name).strip(".-_")[:48] or "sketch"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = _snapshots_directory() / f"{stem}-wiring-{stamp}-{uuid4().hex[:12]}.png"
        ticket = self._export = (self._source_path, path)
        colors = self.canvas.viewport.colors
        font = QFont(self.canvas.viewport.font())
        self.save_button.setEnabled(False)
        self._save_message("Saving diagram…")

        def render():
            try:
                data = diagram_png(scene, colors, font)
            except (MemoryError, OSError, RuntimeError, ValueError):
                data = b""
            try:
                if isValid(self):
                    self._export_finished.emit(ticket, path, data)
            except RuntimeError:
                pass  # The workspace closed during export.

        Thread(target=render, name="Schematic PNG", daemon=True).start()

    def _finish_export(self, ticket, path, data):
        if self._closed or ticket != self._export:
            return
        self._export = None
        self.save_button.setEnabled(self.canvas.viewport.scene is not None)
        if ticket[0] == self._source_path:
            self._write_diagram(path, data)

    def _write_diagram(self, path, data):
        if not data.startswith(_PNG_SIGNATURE):
            self._save_message("The diagram image could not be generated")
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self._save_message(str(error))
            return
        output = QSaveFile(str(path))
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            self._save_message(output.errorString())
        elif output.write(data) != len(data):
            output.cancelWriting()
            self._save_message(output.errorString())
        elif output.commit():
            self._save_message(f"Saved {path.name}", str(path))
        else:
            self._save_message(output.errorString())

    def _save_message(self, text, tooltip=None):
        self.caption.setText(text)
        self.caption.setToolTip(tooltip or "")

    def _ground_key(self):
        board_key = (self.board.target or self.board.identity, self.board.pin_count) if self.board else None
        return self._source_path, board_key

    def _choose_ground_sockets(self):
        grounds = self._drawing_data["grounds"] if self._drawing_data else ()
        if not grounds:
            return
        assigned = {sink.split(":", 1)[0]: ground["source"].split(":", 1)[1]
                    for ground in grounds for sink in ground["sinks"]}
        devices = []
        for part in self._drawing_data["parts"]:
            part_id = part["id"]
            if part_id in assigned:
                name = " · ".join(value for value in (part["label"], part.get("caption")) if value)
                devices.append((part_id, name, assigned[part_id]))
        key = self._ground_key()
        dialog = GroundSocketsDialog(self, devices, ground_sockets(self.board))

        def apply():
            if key == self._ground_key():
                self._ground_selection[key] = dialog.assignments()
                self._refresh_if_active()

        dialog.accepted.connect(apply)
        dialog.open()

    def apply_theme(self):
        self.canvas.viewport.set_colors(drawing_theme(Theme.active_theme))

    def shutdown(self):
        self._closed = True
        self.set_active(False)
