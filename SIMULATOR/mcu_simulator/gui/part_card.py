"""The card on the map that shows the chosen part: what it does now, and its values to change."""

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QPushButton, QToolButton, QVBoxLayout, QWidget

from gui import theme
from gui.build_status import _Sheet, _ink
from gui.panels import NoteField, PartsPanel, property_editor, property_value
from main.qt.icons import icon
from sim.parts.base import choice_text
from sim.parts.wireless import WIRELESS

# The Inspector's card has a control for these already.
HAVE_CONTROLS = {"pressed", "percent", "lux", "temperature", "humidity", "distance", "mode",
                 "bend", "force", "ppm", "tilt", "celsius", "moisture", "show_control"}
WIDTH, SHARE, EDGE = (280, 380), .3, 8  # it takes this share of the map, within these limits


class PartCard(_Sheet, QWidget):
    """Floats in the upper right corner of the map while one part is chosen, so a click never changes the pages
    on the right. When the part itself is in that corner, the card takes the left one."""

    edited = Signal(str, str, object)  # part, property, value

    def __init__(self, view):
        super().__init__(view)
        self.setObjectName("sim-part-card")
        self.setAccessibleName("Selected part")
        self._lay_sheet()
        self._view, self.part, self._editors = view, None, {}
        self.panel = PartsPanel(self)
        page = QVBoxLayout(self)
        page.setContentsMargins(0, 0, 0, 0)
        page.addWidget(self.panel)
        self.close_button = QToolButton(self)
        self.close_button.setObjectName("sim-build-close")
        self.close_button.setFixedSize(20, 20)
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_button.setToolTip("Close until the next part is chosen")
        self.close_button.setAccessibleName("Close the card of the selected part")
        self.close_button.clicked.connect(self.hide)
        view.viewport().installEventFilter(self)
        self.panel.scroll.widget().installEventFilter(self)
        self.hide()

    def show_part(self, part, editable=True, live=False) -> None:
        """Show one part, or nothing."""
        if part is self.part:
            return
        self.commit()
        self.part, self._editors = part, {}
        self.panel.sync([("", [part])] if part is not None else ())
        self.setVisible(part is not None)
        if part is None:
            return
        form = QFormLayout()
        form.setContentsMargins(0, 2, 0, 0)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        for name, info in part.prop_defs().items() if not isinstance(part, WIRELESS) else ():
            if name in HAVE_CONTROLS or info.ptype == "data":
                continue
            editor = property_editor(info, part.props.get(name, info.default), part)
            editor.setAccessibleName(info.label)
            editor.setMinimumWidth(90)  # a long choice or path is cut in its field, not at the edge of the card
            self._editors[name] = info, editor
            change = lambda *_, name=name, editor=editor: self._changed(name, editor)
            if isinstance(editor, QComboBox):
                editor.activated.connect(change)
            elif isinstance(editor, (NoteField, QLineEdit)):
                editor.editingFinished.connect(change)
            else:
                editor.setKeyboardTracking(False)  # a number counts when it is complete
                editor.valueChanged.connect(change)
            label = QLabel(info.label)
            label.setWordWrap(True)
            form.addRow(label, editor)
        card = self.panel.cards[part.id]
        card.layout().insertLayout(0, form)
        # Qt shows new widgets later, and leaves them out of the size until then. The card would be too low for its rows.
        for index in range(form.count()):
            form.itemAt(index).widget().show()
        for widget in (card, *card.findChildren(QWidget)):
            widget.ensurePolished()
        for button in card.findChildren(QPushButton):
            if button.property("circuitEdit") and self._editors:
                button.hide()  # the rows above do the same without a dialog
        self.refresh(editable, live)
        self._place()

    def commit(self) -> None:
        """Hand on the last words of a note, which may still wait for a pause."""
        for name, (_, editor) in self._editors.items():
            if isinstance(editor, NoteField):
                self._changed(name, editor)

    def write(self) -> bool:
        """Put the cursor into the words of a note, all of them chosen, so that typing replaces them."""
        field = next((editor for _, editor in self._editors.values() if isinstance(editor, NoteField)), None)
        if field is None or self.isHidden() or not field.isEnabled():
            return False
        field.setFocus(Qt.FocusReason.OtherFocusReason)
        field.selectAll()
        return True

    def _changed(self, name, editor) -> None:
        info, shown = self._editors.get(name, (None, None))
        if shown is not editor:
            return  # the field of a part that was chosen before
        if (value := property_value(info, editor)) != self.part.props.get(name, info.default):
            self.edited.emit(self.part.id, name, value)

    def refresh(self, editable, live=False) -> None:
        """Bring the readings up to date, and the values that changed somewhere else, such as on the part's own dial."""
        if self.part is None or self.isHidden():
            return
        for name, (info, editor) in self._editors.items():
            changeable = editable or live and name in self.part.LIVE
            editor.setEnabled(changeable)
            whole = editor.text() or str(self.part.usual_folder()) if info.ptype == "folder" else ""
            editor.setToolTip(whole if changeable else "Pause or stop the simulation to change this")
            value = self.part.props.get(name, info.default)
            if property_value(info, editor) != value and not editor.hasFocus() and not getattr(editor, "waits", False):
                editor.blockSignals(True)
                if isinstance(editor, QComboBox):
                    editor.setCurrentText(choice_text(value))
                elif isinstance(editor, (NoteField, QLineEdit)):
                    editor.setText(str(value))
                else:
                    editor.setValue(value)
                editor.blockSignals(False)
        self.panel.refresh()
        self._fit()

    def _fit(self) -> None:
        if self.size() != self._room() or self._sheet.mode != theme.Theme.active_theme:
            self._place()

    def _room(self) -> QSize:
        area = self._view.viewport().size() - QSize(2 * EDGE, 2 * EDGE)
        width = round(min(max(WIDTH[0], area.width() * SHARE), WIDTH[1], area.width()))
        return self.panel.content_size(width).boundedTo(area)

    def _place(self) -> None:
        if self.part is None:
            return
        room, area = self._room(), self._view.viewport().geometry()
        # Only a map that is too low for the card needs a bar. Without this it flashes when a row grows by a pixel.
        self.panel.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if room.height() >= area.height() - 2 * EDGE
                                                     else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.resize(room)
        right = area.right() - self.width() - EDGE + 1
        self.move(right, area.top() + EDGE)
        item = self._view.scene().part_items.get(self.part.id)
        if item is not None and self._view.mapFromScene(item.mapToScene(QRectF(0, 0, *self.part.SIZE))).boundingRect(
                ).translated(area.topLeft()).intersects(self.geometry()):
            self.move(area.left() + EDGE, area.top() + EDGE)
        self.close_button.move(self.width() - 28, 8)
        self.close_button.setIcon(icon("close", _ink(theme.muted_color()), size=12))
        self.close_button.raise_()
        self._refresh_sheet()
        self.raise_()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize and watched is self._view.viewport():
            self._place()
        elif event.type() == QEvent.Type.LayoutRequest and self.part is not None:
            self._fit()  # a row came, went or grew. The readings come round only when the window has time for them
        return False
