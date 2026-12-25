"""Print: the circuit, the schematic and the list of components as one PDF, in the Exports folder or one that the person chooses."""

from datetime import date
from pathlib import Path

from PySide6.QtCore import QMarginsF, QIODevice, QRectF, QSaveFile, QUrl, Qt
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QFontMetricsF, QImage, QPageLayout, QPageSize, QPainter, QPainterPath,
                           QPdfWriter, QPen)
from PySide6.QtWidgets import QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QRadioButton, QVBoxLayout

from gui import look, theme
from gui.component_library import _artwork
from gui.parts_table import parts_rows, totals
from gui.schematic_view import CircuitSchematic
from main.core.project_scaffold import sanitized_project_name
from main.qt.glass import GlassDialog

CIRCUIT, SCHEMATIC, PARTS = "Circuit", "Schematic", "Components"
WIDTH = {QPageLayout.Orientation.Landscape: 1000, QPageLayout.Orientation.Portrait: 700}  # page widths in drawing units
HEADER, FOOTER, ROW, HEAD = 46, 30, 40, 30


def exports_folder() -> Path:
    """Beside Boards and Libs, in the folder that the person chose for MCU Flasher's downloads."""
    from src.modules.bootstrap_board_coverage import board_download_dir

    return board_download_dir() / "Exports"


def free_name(folder: Path, project: str) -> Path:
    """A file that does not exist yet, so that no earlier export is ever lost."""
    name = sanitized_project_name(project, fallback="MyCircuit")
    path, number = folder / f"{name}.pdf", 1
    while path.exists():
        path, number = folder / f"{name} ({number}).pdf", number + 1
    return path


class _Page:
    """Pages of one PDF, each with the same header and footer."""

    def __init__(self, writer, painter, project: str, count: int):
        self.writer, self.painter, self.project, self.count = writer, painter, project, count
        self.number, self.ink = 0, look.PAPER
        self.logo = theme.sim_icon().pixmap(256, 256)

    def font(self, size, weight=QFont.Weight.Normal) -> QFont:
        font = QFont("Montserrat")
        font.setStyleHint(QFont.StyleHint.SansSerif)
        font.setPixelSize(size)
        font.setWeight(weight)
        return font

    def text(self, box, text, size, color, align=Qt.AlignmentFlag.AlignLeft, weight=QFont.Weight.Normal) -> None:
        self.painter.setFont(self.font(size, weight))
        self.painter.setPen(QColor(self.ink[color]))
        text = QFontMetricsF(self.painter.font()).elidedText(text, Qt.TextElideMode.ElideRight, box.width())
        self.painter.drawText(box, align | Qt.AlignmentFlag.AlignVCenter, text)

    def begin(self, title: str, orientation) -> QRectF:
        """Start a page and return the room between its header and footer."""
        painter = self.painter
        if self.number:
            self.writer.setPageOrientation(orientation)  # Qt notes the size of a page as it begins
            self.writer.newPage()
        self.number += 1
        # Not painter.viewport(), which stays as large as the first page.
        paper, width = self.writer.pageLayout().paintRectPixels(self.writer.resolution()), WIDTH[orientation]
        painter.resetTransform()
        scale = paper.width() / width
        painter.scale(scale, scale)
        height = paper.height() / scale
        painter.drawPixmap(QRectF(0, 0, 32, 32), self.logo, QRectF(self.logo.rect()))
        half = width / 2
        self.text(QRectF(40, 0, half - 40, 18), "MCU Simulator", 14, "CYAN", weight=QFont.Weight.Bold)
        self.text(QRectF(40, 17, half - 40, 15), "by Naph", 9, "TEXT_DIM")
        right = Qt.AlignmentFlag.AlignRight
        self.text(QRectF(half, 0, half, 18), self.project, 13, "TEXT_BRIGHT", right, QFont.Weight.DemiBold)
        self.text(QRectF(half, 17, half, 15), title, 10, "TEXT_DIM", right)
        self.text(QRectF(0, height - 16, half, 16), date.today().strftime("%d %B %Y"), 9, "TEXT_DIM")
        self.text(QRectF(half, height - 16, half, 16), f"Page {self.number} of {self.count}", 9, "TEXT_DIM", right)
        painter.setPen(QPen(QColor(self.ink["CYAN"]), 1.4))
        painter.drawLine(0, HEADER - 8, width, HEADER - 8)
        painter.setPen(QPen(QColor(self.ink["BORDER"]), .8))
        painter.drawLine(0, round(height - 22), width, round(height - 22))
        return QRectF(0, HEADER, width, height - HEADER - FOOTER)

    def picture(self, title: str, bounds: QRectF, paint) -> None:
        """A drawing in the middle of a page of its own, as large as fits."""
        room = self.begin(title, way(bounds))
        painter = self.painter
        scale = min(room.width() / bounds.width(), room.height() / bounds.height(), 2.0)
        painter.save()
        painter.translate(room.center())
        painter.scale(scale, scale)
        painter.translate(-bounds.center())
        paint(painter)
        painter.restore()

    def table(self, rows) -> None:
        columns = (("", 78), ("Name", 172), ("Quantity", 70), ("Component", 220), ("Value", 160))
        for part in pages_of(rows):
            room = self.begin(f"{PARTS} · {totals(rows)}", QPageLayout.Orientation.Portrait)
            painter = self.painter
            box = QRectF(room.left(), room.top(), room.width(), HEAD + ROW * len(part))
            outline = QPainterPath()
            outline.addRoundedRect(box, 10, 10)
            painter.save()
            painter.setClipPath(outline)
            painter.fillRect(QRectF(box.left(), box.top(), box.width(), HEAD), QColor(self.ink["CYAN"]))
            x = box.left()
            for name, width in columns:
                painter.setFont(self.font(11, QFont.Weight.DemiBold))
                painter.setPen(Qt.GlobalColor.white)
                painter.drawText(QRectF(x + 12, box.top(), width - 16, HEAD), Qt.AlignmentFlag.AlignVCenter, name)
                x += width
            for index, row in enumerate(part):
                line = QRectF(box.left(), box.top() + HEAD + index * ROW, box.width(), ROW)
                painter.fillRect(line, QColor(self.ink["BG_DARKEST"] if index % 2 else "#ffffff"))
                art = _artwork(row.kind, "light")[1]
                size = art.size().scaled(62, ROW - 6, Qt.AspectRatioMode.KeepAspectRatio)
                place = QRectF(0, 0, size.width(), size.height())
                place.moveCenter(QRectF(line.left(), line.top(), columns[0][1], ROW).center())
                painter.drawPixmap(place, art, QRectF(art.rect()))
                x = line.left() + columns[0][1]
                for (_, width), text, weight in zip(columns[1:], (
                        ", ".join(row.names) or "—", str(row.quantity), row.component, row.value or "—"),
                        (QFont.Weight.DemiBold, *[QFont.Weight.Normal] * 3)):
                    self.text(QRectF(x + 12, line.top(), width - 16, ROW), text, 11, "TEXT_BRIGHT", weight=weight)
                    x += width
            painter.restore()
            painter.setPen(QPen(QColor(self.ink["BORDER"]), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(outline)


def way(bounds: QRectF):
    return (QPageLayout.Orientation.Landscape if bounds.width() > bounds.height()
            else QPageLayout.Orientation.Portrait)


def pages_of(rows) -> list:
    """The rows of each page. An A4 page has room for the same number on every system."""
    tall = WIDTH[QPageLayout.Orientation.Portrait] * (297 - 24) / (210 - 24)
    fit = int((tall - HEADER - FOOTER - HEAD) // ROW)
    return [rows[start:start + fit] for start in range(0, max(1, len(rows)), fit)]


def _photo(scene, area: QRectF) -> QImage:
    """The map as an image. A PDF has no glow that fades out, so a lit LED would become a solid disc."""
    size = area.size() * min(4.0, 5000 / max(area.width(), area.height()))
    image = QImage(size.toSize(), QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    with theme.on_paper(), QPainter(image) as painter:
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        scene.render(painter, QRectF(image.rect()), area)
    return image


def save_pdf(path: Path, project: str, scene, area: QRectF, chosen) -> None:
    """Write the chosen pieces of a circuit. ``area`` is the part of the map that has anything on it."""
    rows = parts_rows(scene)
    diagram = CircuitSchematic(scene, scene.nets(), scene.schematic_layout) if SCHEMATIC in chosen else None
    count = (CIRCUIT in chosen) + (SCHEMATIC in chosen) + (len(pages_of(rows)) if PARTS in chosen else 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    output = QSaveFile(str(path))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(output.errorString())
    writer = QPdfWriter(output)
    writer.setTitle(f"{project} — MCU Simulator")
    writer.setCreator("MCU Simulator by Naph")
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(12, 12, 12, 12), QPageLayout.Unit.Millimeter)
    area = area.adjusted(-16, -16, 16, 16)
    writer.setPageOrientation(way(area) if CIRCUIT in chosen else way(diagram.bounds) if diagram
                              else QPageLayout.Orientation.Portrait)
    selected = scene.selectedItems()
    with QPainter(writer) as painter:
        if not painter.isActive():
            raise OSError("Could not draw the PDF.")
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        pages = _Page(writer, painter, project, count)
        if CIRCUIT in chosen:
            for item in selected:  # the outline of a selected part is not part of the circuit
                item.setSelected(False)
            try:
                picture = _photo(scene, area)
            finally:
                for item in selected:
                    item.setSelected(True)
            pages.picture(CIRCUIT, area, lambda canvas: canvas.drawImage(area, picture))
        if diagram is not None:
            painter.setFont(pages.font(12))
            pages.picture(SCHEMATIC, diagram.bounds,
                          lambda canvas: diagram.paint(canvas, look.PAPER_DRAWING, diagram.bounds))
        if PARTS in chosen:
            pages.table(rows)
    del writer
    if not output.commit():
        raise OSError(output.errorString())


class PrintDialog(GlassDialog):
    """Asks what goes into the PDF and which folder it goes to, saves it, and says where it is."""

    def __init__(self, parent, write, folder: Path):
        super().__init__(parent)
        self._write, self._default, self.saved = write, folder, None
        self.setWindowTitle("Print")
        self.setModal(True)
        page = QVBoxLayout(self)
        page.setContentsMargins(22, 18, 22, 18)
        page.setSpacing(12)
        title = QLabel("What should the PDF show?", self)
        title.setProperty("role", "title")
        page.addWidget(title)
        self.boxes = {}
        for name, text in ((CIRCUIT, "Circuit"), (SCHEMATIC, "Schematic"), (PARTS, "Components table")):
            box = self.boxes[name] = QCheckBox(text, self)
            box.setChecked(True)
            box.toggled.connect(self._refresh)
            page.addWidget(box)
        title = QLabel("Where should it be saved?", self)
        title.setProperty("role", "title")
        page.addWidget(title)
        self.use_default = QRadioButton("Default folder", self)
        self.use_other = QRadioButton("Another folder", self)
        self.use_default.setChecked(True)
        page.addWidget(self.use_default)
        page.addWidget(self.use_other)
        place = QHBoxLayout()
        self.place = QLineEdit(self)
        self.place.setReadOnly(True)
        self.place.setAccessibleName("Folder of the PDF")
        self.browse = QPushButton("Browse…", self)
        self.browse.setAutoDefault(False)
        self.browse.clicked.connect(self._browse)
        place.addWidget(self.place, 1)
        place.addWidget(self.browse)
        page.addLayout(place)
        self._other = theme.saved_settings().value("pdf_folder", "", str)
        self.use_other.toggled.connect(self._folder_changed)
        self.note = QLabel(self)
        self.note.setWordWrap(True)
        self.note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.note.setMinimumWidth(420)
        page.addWidget(self.note)
        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("Close", self)
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        self.open_button = QPushButton("Open PDF", self)
        self.open_button.setAutoDefault(False)
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.saved))))
        self.save_button = QPushButton("Save PDF", self)
        self.save_button.setProperty("role", "primary")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self._save)
        for button in (close, self.open_button, self.save_button):
            row.addWidget(button)
        page.addLayout(row)
        self._folder_changed()

    def folder(self) -> Path | None:
        """Where the PDF goes, or None while no other folder is chosen."""
        if self.use_default.isChecked():
            return self._default
        return Path(self._other) if self._other else None

    def _folder_changed(self) -> None:
        if self.use_other.isChecked() and not self._other:
            self._browse()
        folder = self.folder()
        self.place.setText(str(folder or ""))
        self.place.setToolTip(str(folder or ""))
        self.browse.setEnabled(self.use_other.isChecked())
        self._refresh()

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Save the PDF in", self._other or str(Path.home()))
        if chosen:
            self._other = chosen
            theme.saved_settings().setValue("pdf_folder", chosen)
            self.place.setText(chosen)
        self._refresh()

    def _refresh(self) -> None:
        self.save_button.setEnabled(self.folder() is not None and any(box.isChecked() for box in self.boxes.values()))

    def _save(self) -> None:
        try:
            self.saved = self._write({name for name, box in self.boxes.items() if box.isChecked()}, self.folder())
        except OSError as exc:
            self.note.setText(f"The PDF could not be saved: {exc}")
            return
        self.note.setText(f"Saved to {self.saved}")
        self.open_button.setEnabled(True)
        self.open_button.setFocus()
