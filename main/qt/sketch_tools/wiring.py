"""The workspace's source-driven Schematic page."""
from __future__ import annotations

from base64 import b64decode
from concurrent.futures.thread import ThreadPoolExecutor
from datetime import datetime
from functools import lru_cache
import json
from pathlib import Path
import re
from uuid import uuid4

from shiboken6 import isValid

from PySide6.QtCore import (
    QBuffer, QIODevice, QPointF, QRectF, QSaveFile, QSignalBlocker, QStandardPaths, Qt, QTimer, Signal,
)
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QStandardItem
from PySide6.QtWebEngineCore import QWebEngineLoadingInfo
from PySide6.QtWidgets import (
    QComboBox, QCompleter, QFrame, QHeaderView, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QStackedWidget,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from main.qt.combo_popup import install_combo_popup
from main.qt.icons import ActionButton, IconLabel
from main.core.theme import Theme

from src.modules.sketch_tool_assets import ASSET_ROOT

from .boards import HeaderPin, choices_from_catalog, logical_pin_label, merge_catalog_sources, reference_header
from .browser import BrowserSurface
from .parts import UNO_R3, WOKWI_BOARDS, ground_sockets, sketch_diagram
from .public_catalog import read_public_catalog
from .wiring_dialogs import GroundSocketsDialog, open_schematic_guide, open_wiring_notice
from .wiring_theme import drawing_theme


_HERE = ASSET_ROOT
_TEMPLATE = _HERE / "wiring.html"
_BUNDLE = _HERE / "vendor" / "wokwi-elements-1.9.2.min.js"
_ROUTES = _HERE / "wiring_routes.js"
_BOARDS = _HERE / "wiring_boards.js"
_EXPORT = _HERE / "wiring_export.js"
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_SNAPSHOTS_NAME = "MCU Flasher Snapshots"
_DRAWING_MINIMUM = 188
_UNO_DRAWING_MINIMUM = 334
_BOARD_SEARCH_ROLE = Qt.ItemDataRole.UserRole + 1
_PATH_ROLE = _BOARD_SEARCH_ROLE + 1


@lru_cache(maxsize=2)
def _renderer(needs_wokwi):
    template = _TEMPLATE.read_text(encoding="utf-8")
    return (template.replace("/* WOKWI_ELEMENTS */", _BUNDLE.read_text(encoding="utf-8") if needs_wokwi else "", 1)
            .replace("/* WIRING_ROUTES */", _ROUTES.read_text(encoding="utf-8"), 1)
            .replace("/* WIRING_BOARDS */", _BOARDS.read_text(encoding="utf-8"), 1)
            .replace("/* WIRING_EXPORT */", _EXPORT.read_text(encoding="utf-8"), 1))


def _catalog_choices(rows):
    return choices_from_catalog(merge_catalog_sources(rows, read_public_catalog()))


def _search_key(text):
    return "".join(char for char in text.casefold() if char.isalnum())


def _board_key(board):
    return (board.target or board.identity) if board else None


def _snapshots_directory():
    pictures = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
    return (Path(pictures) if pictures else Path.home() / "Pictures") / _SNAPSHOTS_NAME


class _BoardCompleter(QCompleter):
    def splitPath(self, path):
        return [_search_key(path)]

    def pathFromIndex(self, index):
        return index.data(Qt.ItemDataRole.DisplayRole) or ""


class _SourcePinMap(QWidget):
    """Board header labels with source matches, or logical terminals for any catalog target."""

    def __init__(self, parent):
        super().__init__(parent)
        self.pins = []
        self.pinout = None
        self.used_labels = set()
        self.board_label = "Sketch GPIO"
        self.setAccessibleName("Board pin map")

    def set_pins(self, references, board):
        self.pinout = board.pinout if board else None
        self.board_label = board.label if board else "Sketch GPIO"
        matches = [reference_header(ref, self.pinout) for ref in references]
        self.pins = list(dict.fromkeys(match.label if match else logical_pin_label(ref, board)
                                        for ref, match in zip(references, matches)))
        self.used_labels = {match.label for match in matches if match is not None}
        self.setAccessibleDescription(", ".join(self.pins[:30]))
        self.update()

    def drawing_height(self):
        if self.pinout:
            rows = max(len(self.pinout.left), len(self.pinout.right))
            return max(_DRAWING_MINIMUM, 52 + rows * self._pitch())
        return max(_DRAWING_MINIMUM, 52 + min(64, (len(self.pins) + 1) // 2) * self._pitch())

    def _pitch(self):
        return max(19, self.fontMetrics().height() + 4)

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            colors = drawing_theme(Theme.active_theme)
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(self.rect()).adjusted(0, 0, -1, -1), 8, 8)
            painter.setClipPath(clip)
            painter.fillRect(self.rect(), QColor(colors["paper"]))
            painter.setPen(QPen(QColor(colors["edge"]), 1))
            dots = QPolygonF([QPointF(x, y) for x in range(7, self.width(), 16) for y in range(7, self.height(), 16)])
            painter.drawPoints(dots)
            pitch = self._pitch()
            omitted = 0
            if self.pinout:
                left, right = self.pinout.left, self.pinout.right
                headings = (self.pinout.left_name, self.pinout.right_name)
                center = self.pinout.center
            else:
                rows = max(1, (self.height() - 52) // pitch)
                visible = self.pins[:rows * 2]
                count = (len(visible) + 1) // 2
                left = tuple(HeaderPin(pin) for pin in visible[:count])
                right = tuple(HeaderPin(pin) for pin in visible[count:])
                headings = ("", "")
                center = self.board_label
                omitted = len(self.pins) - len(visible)

            count = max(1, len(left), len(right))
            center_x = self.width() / 2
            height = max(82, count * pitch + 22)
            top = max(27, (self.height() - height) / 2 + 2)
            width = min(120, self.width() * .43)
            body = QRectF(center_x - width / 2, top, width, height)
            ink = QColor(colors["ink"])
            edge = QColor(colors["edge"])
            accent = QColor(colors["accent"])
            outline = QLinearGradient(body.topLeft(), body.bottomRight())
            outline.setColorAt(0, QColor(colors["body"]))
            outline.setColorAt(1, QColor(colors["shade"]))
            painter.setPen(QPen(edge, 1.2))
            painter.setBrush(outline)
            painter.drawRoundedRect(body, 10, 10)
            painter.setBrush(QColor(colors["surface"]))
            painter.drawRoundedRect(QRectF(center_x - 11, top - 4, 22, 12), 3, 3)
            for x in (body.left() + 9, body.right() - 9):
                for y in (body.top() + 9, body.bottom() - 9):
                    painter.drawEllipse(QPointF(x, y), 2.7, 2.7)
            controller = QRectF(center_x - 20, body.center().y() - 22, 40, 22)
            painter.setPen(QPen(accent, 1))
            painter.drawRoundedRect(controller, 3, 3)
            for x in range(-12, 13, 6):
                for y, step in ((controller.top(), -4), (controller.bottom(), 4)):
                    painter.drawLine(QPointF(center_x + x, y), QPointF(center_x + x, y + step))
            painter.setPen(ink)
            title = self.fontMetrics().elidedText(center, Qt.TextElideMode.ElideRight, int(width - 16))
            painter.drawText(QRectF(body.left() + 4, body.center().y() + 6, width - 8, pitch),
                             Qt.AlignmentFlag.AlignCenter, title)
            if self.pinout is None:
                painter.setPen(ink)
                painter.drawText(QRectF(0, 6, self.width(), pitch), Qt.AlignmentFlag.AlignCenter, "Logical pin map")
            for side, pins in enumerate((left, right)):
                forward = bool(side)
                start = body.right() if forward else body.left()
                end = start + 13 if forward else start - 13
                x = end + 5 if forward else 3
                label_width = max(1, self.width() - x - 3 if forward else end - 8)
                align = (Qt.AlignmentFlag.AlignLeft if forward else Qt.AlignmentFlag.AlignRight) | Qt.AlignmentFlag.AlignVCenter
                painter.setPen(ink)
                if headings[side]:
                    head_width = self.width() / 2 - 12
                    head_x = self.width() / 2 + 9 if forward else 3
                    painter.drawText(QRectF(head_x, body.top() - pitch - 3, head_width, pitch), align, headings[side])
                for row, pin in enumerate(pins):
                    y = body.top() + 10 + (row + .5) * pitch
                    used = pin.label in self.used_labels
                    painter.setPen(QPen(accent if used else edge, 2 if used else 1))
                    painter.setBrush(accent if used else QColor(colors["surface"]))
                    painter.drawLine(QPointF(start, y), QPointF(end, y))
                    painter.drawEllipse(QPointF(end, y), 3.8 if used else 2.1, 3.8 if used else 2.1)
                    painter.setPen(ink if used or not self.pinout else QColor(colors["muted"]))
                    text = self.fontMetrics().elidedText(pin.label, Qt.TextElideMode.ElideRight, int(label_width))
                    painter.drawText(QRectF(x, y - pitch / 2, label_width, pitch), align, text)
            if omitted:
                painter.setPen(ink)
                extra = f"{omitted} more pins in sketch references"
                painter.drawText(QRectF(0, self.height() - pitch, self.width(), pitch),
                                 Qt.AlignmentFlag.AlignCenter, extra)


class WiringPane(QWidget):
    source_line_selected = Signal(object, int)

    def __init__(self, parent, catalog_snapshot):
        super().__init__(parent)
        self.active = False
        self.surface = None
        self._rendered = None
        self._drawing_data = None
        self._diagram_dirty = True
        self._pending_saves = 0
        self._ground_selection = {}
        self._source_path = None
        self._references = ()
        self._issues = ()
        self._manual = None
        self._sketch_board = None
        self.board = None
        self._catalog_snapshot = catalog_snapshot
        self._catalog_revision = -1
        self._choices = ()
        self._board_executor = None
        self._board_work = None
        self._board_timer = QTimer(self)
        self._board_timer.setInterval(40)
        self._board_timer.timeout.connect(self.refresh_catalog)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(6)
        header = QHBoxLayout()
        header.setSpacing(3)
        self.save_button = ActionButton("Save diagram", self, icon_name="save")
        self.save_button.setAccessibleName("Save diagram")
        self.save_button.setToolTip("Save a PNG to MCU Flasher Snapshots in Pictures.")
        self.save_button.setFixedHeight(28)
        self.save_button.clicked.connect(self._save_snapshot)
        self.save_button.setEnabled(False)
        header.addWidget(self.save_button)
        self.beta_tag = QLabel("Beta", self)
        self.beta_tag.setObjectName("wiring-beta")
        header.addStretch()
        self.warning_button = ActionButton("", self, icon_name="warning")
        self.warning_button.setObjectName("wiring-warning-button")
        self.warning_button.setAccessibleName("Important wiring notice")
        self.warning_button.setToolTip("Important wiring notice")
        self.warning_button.clicked.connect(lambda: open_wiring_notice(self))
        self.help_button = ActionButton("", self, icon_name="info")
        self.help_button.setAccessibleName("Schematic guide")
        self.help_button.setToolTip("Schematic guide and pin comments")
        self.help_button.clicked.connect(lambda: open_schematic_guide(self))
        for button in (self.warning_button, self.help_button):
            button.setProperty("wiringHelp", True)
            button.setFixedSize(28, 28)
            header.addWidget(button)
        layout.addLayout(header)

        board_row = QHBoxLayout()
        self._board_caption = QLabel("Board", self)
        self.board_picker = QComboBox(self)
        self.board_picker.setEditable(True)
        self.board_picker.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.board_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.board_picker.setMinimumContentsLength(5)
        self.board_picker.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.board_picker.setMaxVisibleItems(12)
        self.board_picker.setAccessibleName("Wiring board")
        completer = _BoardCompleter(self.board_picker.model(), self.board_picker)
        completer.setCompletionRole(_BOARD_SEARCH_ROLE)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.board_picker.setCompleter(completer)
        install_combo_popup(self.board_picker)
        self.board_picker.currentIndexChanged.connect(self._choose_board)
        self.board_picker.lineEdit().returnPressed.connect(self._commit_picker_search)
        self.board_picker.lineEdit().editingFinished.connect(self._restore_picker_text)
        self._board_caption.setBuddy(self.board_picker)
        board_row.addWidget(self._board_caption)
        board_row.addWidget(self.board_picker, 1)
        layout.addLayout(board_row)
        self._fill_board_picker()

        self.ground_button = ActionButton("Ground sockets", self, icon_name="pin")
        self.ground_button.setToolTip("Choose a board ground socket for each connected device.")
        self.ground_button.clicked.connect(self._choose_ground_sockets)
        layout.addWidget(self.ground_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.ground_button.hide()

        self.caption = QLabel("Sketch wiring", self)
        self.caption.setTextFormat(Qt.TextFormat.PlainText)
        self.caption.setObjectName("viewer-status")
        self.caption.setMinimumHeight(26)
        self.caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        caption_row = QHBoxLayout()
        caption_row.addWidget(self.caption, 1)
        caption_row.addWidget(self.beta_tag)
        layout.addLayout(caption_row)

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("wiring-scroll")
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.viewport().setAutoFillBackground(False)
        details = QWidget()
        details.setObjectName("wiring-details")
        body = QVBoxLayout(details)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(6)
        self.scroll.setWidget(details)
        layout.addWidget(self.scroll, 1)

        self.drawing = QStackedWidget(details)
        self.drawing.setMinimumHeight(_DRAWING_MINIMUM)
        self.placeholder = QLabel("Configure GPIO pins in the sketch to draw its wiring", self.drawing)
        self.placeholder.setTextFormat(Qt.TextFormat.PlainText)
        self.placeholder.setObjectName("viewer-empty")
        self.placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setWordWrap(True)
        self.placeholder.setMargin(16)
        self.drawing.addWidget(self.placeholder)
        self.pin_map = _SourcePinMap(self.drawing)
        self.drawing.addWidget(self.pin_map)
        body.addWidget(self.drawing, 4)

        body.addWidget(IconLabel("Pin references", details, icon_name="file"))
        self.references = QTreeWidget(details)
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

    def _go_to_line(self, item, _column):
        line = item.data(0, Qt.ItemDataRole.UserRole)
        if line is not None:
            self.source_line_selected.emit(item.data(0, _PATH_ROLE), line)

    def first_issue(self):
        return self._issues[0] if self._issues else None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = event.size().width()
        compact = width < 196
        self.save_button.setMinimumWidth(28 if compact else 0)
        self.save_button.setMaximumWidth(28 if compact else 16777215)
        self.save_button.setText("" if compact else "Save PNG" if width < 250 else "Save diagram")
        self.save_button.setAccessibleName("Save diagram")
        self.ground_button.setText("Grounds" if compact else "Ground sockets")
        self.ground_button.setAccessibleName("Ground sockets")
        self._board_caption.setVisible(width >= 152)

    def _fill_board_picker(self):
        current = self._manual
        choices = list(self._choices)
        if current is not None:
            replacement = next((choice for choice in choices if choice.identity == current.identity), None)
            if replacement is None and current.reference_only:
                replacement = next((choice for choice in choices if choice.target == current.target), None)
            if replacement is None:
                choices.append(current)
            else:
                current = replacement
        self._manual = current
        first = QStandardItem("Follow sketch board")
        first.setData("followsketchboard", _BOARD_SEARCH_ROLE)
        items = [first]
        selected = 0
        for choice in choices:
            title = choice.label
            profile = choice.pinout
            if profile and profile.numbering == "esp":
                title += f" ({len(profile.left) + len(profile.right)}-pin)"
            item = QStandardItem(title)
            item.setData(choice, Qt.ItemDataRole.UserRole)
            origin = "\nPublic catalog" if choice.public else ""
            source = f"Pinout reference\n{profile.source_url}" if choice.reference_only else choice.target_text
            item.setToolTip(f"{title}\n{source}{origin}")
            search_terms = (title, choice.target_text, choice.board_id)
            item.setData(" ".join(map(_search_key, search_terms)), _BOARD_SEARCH_ROLE)
            if choice == current:
                selected = len(items)
            items.append(item)
        with QSignalBlocker(self.board_picker):
            self.board_picker.clear()
            self.board_picker.model().invisibleRootItem().appendRows(items)
            self.board_picker.setCurrentIndex(selected)
        count = len(self._choices)
        self.board_picker.setToolTip(
            f"{count} targets. Type a board name or ID to search. This selection applies to the diagram."
        )

    def _choose_board(self, index):
        if index < 0:
            return
        self._manual = self.board_picker.itemData(index)
        self.board_picker.lineEdit().setCursorPosition(0)
        self._refresh_board_view()
        self.scroll.verticalScrollBar().setValue(0)

    def _restore_picker_text(self):
        index = self.board_picker.currentIndex()
        if index >= 0 and not self.board_picker.completer().popup().isVisible():
            self.board_picker.setEditText(self.board_picker.itemText(index))

    def _commit_picker_search(self):
        current = self.board_picker.currentIndex()
        query = self.board_picker.currentText().strip()
        if not query or (current >= 0 and query == self.board_picker.itemText(current)):
            return
        completer = self.board_picker.completer()
        completer.setCompletionPrefix(query)
        if completer.completionCount() == 1:
            match = completer.completionModel().index(0, 0).data(Qt.ItemDataRole.DisplayRole)
            row = self.board_picker.findText(match)
            if row >= 0:
                self.board_picker.setCurrentIndex(row)
                completer.popup().hide()

    def refresh_catalog(self):
        if not self.active:
            return
        if self._board_work is not None:
            revision, work = self._board_work
            if not work.done():
                if not self._board_timer.isActive():
                    self._board_timer.start()
                return
            self._board_work = None
            self._board_timer.stop()
            try:
                self._choices = work.result()
            except Exception:
                self.board_picker.setToolTip("The board catalog could not be read.")
                return
            self._catalog_revision = revision
            previous = self._manual
            self._fill_board_picker()
            if self._manual != previous:
                self._refresh_board_view()
        revision, rows = self._catalog_snapshot()
        if revision != self._catalog_revision:
            if self._board_executor is None:
                self._board_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="schematic-boards")
            self._board_work = revision, self._board_executor.submit(_catalog_choices, rows)
            self._board_timer.start()

    @property
    def has_sketch_board(self) -> bool:
        return self._sketch_board is not None

    def set_board(self, board):
        if board == self._sketch_board:
            return
        self._sketch_board = board
        if board is None:
            self.set_active(False)
            self._retire_surface()
            self._refresh_board_view()
        elif (self._manual or board) != self.board:
            self._invalidate_diagram()

    def set_source(self, path, references, issues=()):
        if (path, references, issues) == (self._source_path, self._references, self._issues):
            return
        if path != self._source_path:
            self._ground_selection.clear()
            self._retire_surface()
        self._source_path = path
        self._references = references
        self._issues = issues
        self._invalidate_diagram()

    def _invalidate_diagram(self):
        self._diagram_dirty = True
        if self.active:
            self._refresh_board_view()

    def _refresh_board_view(self):
        self._diagram_dirty = False
        if not self.has_sketch_board:
            self.board = None
            self._drawing_data = None
            self.save_button.setEnabled(False)
            self.ground_button.hide()
            self.references.clear()
            self.pin_map.set_pins((), None)
            self.caption.setText("No board selected")
            self.caption.setToolTip("")
            self.placeholder.setText("Select a board in Controls to draw its wiring")
            self.drawing.setMinimumHeight(_DRAWING_MINIMUM)
            self.drawing.setCurrentWidget(self.placeholder)
            return
        self.board = self._manual or self._sketch_board
        self.pin_map.set_pins(self._references, self.board)
        configured = any(ref.configured for ref in self._references)
        self.save_button.setEnabled(configured)
        try:
            self._drawing_data = sketch_diagram(
                self._references, self.board, self._ground_selection.get(self._ground_key())) if configured else None
        except (OSError, ValueError, KeyError, TypeError):
            self._drawing_data = None
        self.ground_button.setVisible(bool(self._drawing_data and self._drawing_data["grounds"]))
        references = self._references
        items = []
        self.references.clear()
        for issue in self._issues[:50]:
            item = QTreeWidgetItem([f"Wiring comment · {issue.message}", str(issue.line)])
            item.setToolTip(0, f"{issue.path.name}\n{issue.message}")
            item.setData(0, Qt.ItemDataRole.UserRole, issue.line)
            item.setData(0, _PATH_ROLE, issue.path)
            items.append(item)
        for ref in references[:500]:
            header = reference_header(ref, self.pin_map.pinout)
            name = header.label if header else logical_pin_label(ref, self.board)
            display = f"{name}  ·  {ref.detail}"
            item = QTreeWidgetItem([display, str(ref.line)])
            item.setToolTip(0, f"{display}\n{ref.path.name}" if ref.path else display)
            item.setData(0, Qt.ItemDataRole.UserRole, ref.line)
            item.setData(0, _PATH_ROLE, ref.path)
            items.append(item)
        if not items:
            item = QTreeWidgetItem(["No literal GPIO references found", ""])
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            items.append(item)
        elif len(references) > 500:
            item = QTreeWidgetItem([f"{len(references) - 500} more references in this snapshot", ""])
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            items.append(item)
        self.references.addTopLevelItems(items)
        if self._drawing_data is not None:
            self.drawing.setMinimumHeight(
                _UNO_DRAWING_MINIMUM if self.board.target == UNO_R3 else _DRAWING_MINIMUM
            )
            layout = "Logical GPIO layout" if self.board.generic_esp32 else "Sketch wiring"
            self.caption.setText(f"{self.board.label} · {layout}")
            warnings = self._drawing_data["warnings"]
            summary = "\n".join(warnings) if warnings else "Signals and ground connections from the sketch."
            if self.board.generic_esp32:
                summary += "\nChoose the exact board model for its documented header positions."
            self.caption.setToolTip(summary)
            self._render_if_needed()
            return
        self._retire_surface()
        self.drawing.setMinimumHeight(self.pin_map.drawing_height())
        self.caption.setText(self.board.label)
        kind = "Documented header labels" if self.board.pinout else "Source pins arranged logically"
        source = f"\n{self.board.pinout.source_url}" if self.board.pinout else ""
        self.caption.setToolTip(f"{self.board.label}\n{self.board.target_text}\n{kind}{source}")
        self.drawing.setCurrentWidget(self.pin_map)

    def set_active(self, active):
        self.active = active and self.has_sketch_board
        if self.active:
            if self._diagram_dirty:
                self._refresh_board_view()
            self.refresh_catalog()
            self._render_if_needed()
        else:
            self._board_timer.stop()
            if not self._pending_saves:
                self._retire_surface()

    def _save_snapshot(self):
        if not self.save_button.isEnabled() or self._source_path is None:
            return
        stem = re.sub(r"[^\w.-]+", "-", self._source_path.name).strip(".-_")[:48] or "sketch"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        name = f"{stem}-wiring-{stamp}-{uuid4().hex[:12]}.png"
        self._save_diagram(_snapshots_directory() / name)

    def _save_diagram(self, path):
        if not self.save_button.isEnabled():
            return
        if path.suffix.casefold() != ".png":
            self._save_message("Choose a .png file")
            return
        current = self.drawing.currentWidget()
        if current is self.pin_map:
            buffer = QBuffer()
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            data = bytes(buffer.data()) if self.pin_map.grab().save(buffer, "PNG") else b""
            self._write_diagram(path, data)
            return
        surface = self.surface
        if surface is None or current is not surface:
            self._save_message("The drawing is unavailable")
            return
        revision, project = surface.revision, self._source_path
        self._pending_saves += 1

        def completed(result):
            if not isValid(self) or surface is not self.surface:
                return
            self._pending_saves -= 1
            try:
                if project != self._source_path:
                    return
                if surface.revision != revision or self.drawing.currentWidget() is not surface:
                    self._save_message("The drawing changed before it could be saved")
                    return
                prefix = "data:image/png;base64,"
                try:
                    data = b64decode(result[len(prefix):], validate=True) if isinstance(result, str) and result.startswith(prefix) else b""
                except ValueError:
                    data = b""
                self._write_diagram(path, data)
            finally:
                if not self.active and not self._pending_saves:
                    self._retire_surface()

        surface.browser_page.runJavaScript("window.exportWiringPng?.() ?? ''", completed)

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
            return
        if output.write(data) != len(data):
            output.cancelWriting()
            self._save_message(output.errorString())
        elif output.commit():
            self._save_message(f"Saved {path.name}", str(path))
        else:
            self._save_message(output.errorString())

    def _save_message(self, text, tooltip=None):
        self.caption.setText(text)
        self.caption.setToolTip(tooltip or text)

    def _ground_key(self):
        return self._source_path, _board_key(self.board)

    def _choose_ground_sockets(self):
        grounds = self._drawing_data["grounds"] if self._drawing_data else ()
        if not grounds:
            return
        assigned = {sink.split(":", 1)[0]: ground["source"].split(":", 1)[1]
                    for ground in grounds for sink in ground["sinks"]}
        devices = []
        for part in self._drawing_data["parts"]:
            part_id = part["id"]
            if part_id not in assigned:
                continue
            name = " · ".join(value for value in (part["label"], part.get("caption")) if value)
            devices.append((part_id, name, assigned[part_id]))
        key = self._ground_key()
        dialog = GroundSocketsDialog(self, devices, ground_sockets(self.board))

        def apply():
            if key == self._ground_key():
                self._ground_selection[key] = dialog.assignments()
                self._refresh_board_view()

        dialog.accepted.connect(apply)
        dialog.open()

    def apply_theme(self):
        self.pin_map.update()
        if self.surface is not None:
            self.surface.apply_theme(Theme.active_theme)
        self._render_if_needed()

    def _render_if_needed(self):
        if not self.active or self._drawing_data is None:
            return
        rendered = (self._drawing_data, Theme.active_theme)
        if rendered == self._rendered:
            if self.surface is not None:
                self.drawing.setCurrentWidget(self.surface)
            return
        try:
            template = _renderer(self.board.target in WOKWI_BOARDS)
        except OSError:
            self.placeholder.setText("The offline schematic renderer is unavailable")
            self.drawing.setCurrentWidget(self.placeholder)
            self.save_button.setEnabled(False)
            return
        data = json.dumps({"diagram": self._drawing_data, "theme": drawing_theme(Theme.active_theme)}).replace("<", "\\u003c")
        if self.surface is None:
            self.surface = BrowserSurface(self.drawing)
            self.surface.browser_page.loadingChanged.connect(self._loaded)
            self.drawing.addWidget(self.surface)
        self.drawing.setCurrentWidget(self.surface)
        self.surface.render_diagram(template.replace("/* DIAGRAM_DATA */", data, 1))
        self._rendered = rendered

    def _loaded(self, info):
        status = QWebEngineLoadingInfo.LoadStatus
        if (self.surface is not None and info.url() == self.surface.document.url
                and info.status() == status.LoadFailedStatus and self._drawing_data is not None):
            self.placeholder.setText("Could not open the circuit drawing")
            self.drawing.setCurrentWidget(self.placeholder)
            self.save_button.setEnabled(False)

    def _retire_surface(self):
        self._rendered = None
        self._pending_saves = 0
        if self.surface is not None:
            surface, self.surface = self.surface, None
            self.drawing.removeWidget(surface)
            surface.hide()
            surface.retire()

    def close_browser(self):
        self.active = False
        self._board_timer.stop()
        if self._board_executor is not None:
            self._board_executor.shutdown(wait=False, cancel_futures=True)
        self._retire_surface()
