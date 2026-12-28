"""Secret Keys window: named values a sketch uses without writing them into its files.

Every opening asks for the account's Secret Keys password: made once per account (6 to 18
characters), the same on every computer the account signs in on, and checked against this computer's
copy, so it opens offline too. The compact password form expands into the keys once unlocked. The
account's own password also opens it (online) and then offers a new Secret Keys password. Keys show as
Type | Variable | Key rows, each key masked until its eye shows it; the entry row under the table lines up with those columns. Local and computer-wide keys are small
local files, read and written here directly; every Cloud request runs on a worker thread and answers
through a queued signal. Values never reach a log or notification.

Cloud Keys are a wallet: builds never read them. "Add from Cloud" on Local and Global Keys opens a window
of them; the ticked ones are copied there, with their types. It shows only while the account's Cloud Keys are
open here. An account that does not answer never locks Local and Global Keys: only the Cloud tab waits for it.
"""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QEvent, QMargins, QObject, QPoint, QRect, QSize, Qt, Signal, Slot,
                            QVariantAnimation)
from PySide6.QtGui import QGuiApplication, QPalette
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QSizePolicy, QStackedWidget, QStyle,
                               QStyleOptionComboBox, QStylePainter, QTableWidget, QTableWidgetItem, QToolButton,
                               QVBoxLayout, QWidget)

from main.core import secret_keys
from main.qt.cloud_sketch_panel import add_password_toggle, hide_password
from main.qt.glass import GlassDialog
from main.qt.icons import icon
from main.qt.motion import motion_enabled
from main.qt.responsive import fit_dialog, work_area
from src.modules.ui_metrics import fit_rect, preferred_size

SCOPES = (("local", "Local Keys"), ("global", "Global Keys"), ("cloud", "Cloud Keys"))
_USAGE = ("Use a key by its name. C++: <code>WiFi.begin(WIFI_SSID, WIFI_PASSWORD);</code> with no #include. "
          "MicroPython: <code>from secret_keys import WIFI_SSID</code>. Values never enter the sketch's files: "
          "each build gets only the keys its sketch names, so the firmware holds those values.")
_HINTS = {
    "local": "Only this sketch can use these keys. They are encrypted in its hidden build folder and work "
             "only on this computer.",
    "global": "Every sketch on this computer can use these keys, e.g. your Wi-Fi name and password.",
    "cloud": "Your MCU Flasher account keeps these keys like a wallet, on every computer you sign in on. "
             "Builds don't use them directly: add one to Local Keys or Global Keys with Add from Cloud. "
             "Signing out removes them from this computer only.",
}
_SIGN_IN = ("Sign in to use Cloud Keys",
            "Cloud Keys belong to your MCU Flasher account. Sign in to see them, add keys "
            "and use them on every computer you sign in on.", "Sign in")
_UNREACHABLE = "Cloud Keys could not reach your account"
_MASK = "•" * 8  # Every hidden key looks alike, whatever its length.
_GAP = 8
_TYPE_WIDTH = 210
# The password asks in a small window; the keys open at the full size (or the size it was left at).
_GATE_SIZE, _GATE_MINIMUM = (440, 330), (380, 280)
_KEYS_SIZE, _KEYS_MINIMUM = (760, 600), (480, 440)
_GROW_MS = 240
_LENGTH = f"{secret_keys.MIN_PASSWORD} to {secret_keys.MAX_PASSWORD} characters"
_GATE = {  # mode: title, text, password fields, button
    "checking": ("Opening Secret Keys…", "", 0, ""),
    "retry": ("Secret Keys could not reach your account", "", 0, "Try again"),
    "enter": ("Enter your Secret Keys password",
              "Forgot it? Enter your MCU Flasher account password instead (this needs the internet).", 1, "Unlock"),
    "create": ("Create your Secret Keys password",
               f"Secret Keys will ask for it every time it opens, on every computer you sign in on. "
               f"Use {_LENGTH}.", 2, "Create password"),
    "change": ("Change your Secret Keys password?",
               f"You opened Secret Keys with your account password. Choose a new Secret Keys password "
               f"({_LENGTH}), or keep the one you have.", 2, "Change password"),
}


class _Relay(QObject):
    finished = Signal(object, object, object, object, object)  # opening, done, failed, result, error


class _KeyCell(QWidget):
    """A key's value, masked until its eye shows it."""

    def __init__(self, value, parent=None):
        super().__init__(parent)
        self._value = value
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 0, 2, 0)  # The text starts where the other cells' text does.
        row.setSpacing(4)
        self.text = QLabel(self)
        self.text.setTextFormat(Qt.TextFormat.PlainText)  # A value is never markup.
        row.addWidget(self.text, 1)
        self.eye = QToolButton(self)
        self.eye.setObjectName("secret-keys-eye")
        self.eye.setCheckable(True)
        self.eye.setAutoRaise(True)
        self.eye.setStyleSheet("QToolButton { border: none; background: transparent; padding: 2px; }")
        self.eye.setEnabled(value is not None)
        self.eye.toggled.connect(self._show)
        row.addWidget(self.eye)
        self._show(False)

    def _show(self, shown: bool) -> None:
        if self._value is None:
            self.text.setText("Saved on another computer: enter it again")
        else:
            self.text.setText(self._value.replace("\n", " ↵ ") if shown else _MASK)
        self.eye.setIcon(icon("eye-off" if shown else "eye", size=16))
        label = "Hide key" if shown else "Show key"
        self.eye.setToolTip(label)
        self.eye.setAccessibleName(label)


class _TypeBox(QComboBox):
    """Lists each type by name under its language's heading. Closed, it names the language too:
    int, float and bool are both Arduino C++ and MicroPython types."""

    def shown_text(self) -> str:
        return secret_keys.type_label(self.currentData()) if self.currentData() else self.currentText()

    def paintEvent(self, event):  # QComboBox's own painting, with the shown text.
        painter = QStylePainter(self)
        painter.setPen(self.palette().color(QPalette.ColorRole.Text))
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        option.currentText = self.shown_text()
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)


class CloudKeyPicker(GlassDialog):
    """Add from Cloud: the account's Cloud Keys by name and type (never their values) in a window of its
    own. Add key or Enter accepts the ticked keys; chosen() names them."""

    def __init__(self, rows, where: str, parent=None):
        super().__init__(parent)
        self.setObjectName("secret-keys-cloud-picker")
        self.setWindowTitle("Add from Cloud")
        self.setModal(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        title = QLabel("Add from Cloud", self)
        title.setProperty("role", "title")
        layout.addWidget(title)
        self.about = QLabel(f"Tick the Cloud Keys to add to {where}. They are copied with their types, and builds "
                            f"use them from {where}.", self)
        self.about.setWordWrap(True)
        layout.addWidget(self.about)
        self.find_edit = QLineEdit(self)
        self.find_edit.setPlaceholderText("Find a key")
        self.find_edit.setAccessibleName("Find a Cloud Key")
        self.find_edit.setClearButtonEnabled(True)
        self.find_edit.textChanged.connect(self._filter)
        self.find_edit.returnPressed.connect(self._tick_match)  # Then the same Enter reaches Add key.
        self.find_edit.setVisible(len(rows) > 6)  # A short list needs no search.
        layout.addWidget(self.find_edit)
        self.table = QTableWidget(len(rows), 2, self)
        self.table.setObjectName("secret-keys-cloud-table")
        self.table.setAccessibleName("Cloud Keys")
        self.table.setHorizontalHeaderLabels(["Variable", "Type"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        for row, (name, type_, _value) in enumerate(rows):
            item = QTableWidgetItem(name)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(row, 0, item)
            self.table.setItem(row, 1, QTableWidgetItem(secret_keys.type_label(type_)))
        self._beside = False  # A press beside the box, which the box itself has not answered.
        self.table.itemChanged.connect(self._ticked)
        self.table.cellPressed.connect(self._press)
        self.table.cellClicked.connect(self._click)
        layout.addWidget(self.table, 1)
        self.empty = QLabel("Your Cloud Keys have no keys yet. Add them on the Cloud Keys tab.", self)
        self.empty.setWordWrap(True)
        self.empty.setVisible(not rows)
        self.table.setVisible(bool(rows))
        layout.addWidget(self.empty)
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel = QPushButton("Cancel", self)
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.add_button = QPushButton("Add key", self)
        self.add_button.setProperty("role", "primary")
        self.add_button.setDefault(True)
        self.add_button.setEnabled(False)
        self.add_button.clicked.connect(self.accept)
        actions.addWidget(self.add_button)
        layout.addLayout(actions)
        fit_dialog(self, (460, 420), (340, 280))
        if parent is not None:  # Over the Secret Keys window, not the middle of the screen.
            frame = self.frameGeometry()
            frame.moveCenter(parent.frameGeometry().center())
            self.move(*fit_rect(frame.x(), frame.y(), frame.width(), frame.height(), work_area(parent))[:2])
        if rows:
            self.table.selectRow(0)
            self.table.setFocus()

    def chosen(self) -> list[str]:
        items = (self.table.item(row, 0) for row in range(self.table.rowCount()))
        return [item.text() for item in items if item.checkState() == Qt.CheckState.Checked]

    def _ticked(self, *_args) -> None:
        self._beside = False
        count = len(self.chosen())
        self.add_button.setEnabled(count > 0)
        self.add_button.setText(f"Add {count} keys" if count > 1 else "Add key")

    def _press(self, *_args) -> None:
        self._beside = True

    def _click(self, row: int, _column: int) -> None:
        self.table.setCurrentCell(row, 0)  # Space ticks the current row's box.
        if self._beside:
            self._toggle(row)

    def _toggle(self, row: int) -> None:
        item = self.table.item(row, 0)
        ticked = item.checkState() == Qt.CheckState.Checked
        item.setCheckState(Qt.CheckState.Unchecked if ticked else Qt.CheckState.Checked)

    def _filter(self, text: str) -> None:
        text = text.strip().casefold()
        first = -1
        for row in range(self.table.rowCount()):
            shown = not text or text in self.table.item(row, 0).text().casefold()
            self.table.setRowHidden(row, not shown)
            if shown and first < 0:
                first = row
        if first >= 0 and self.table.isRowHidden(self.table.currentRow()):
            self.table.selectRow(first)

    def _tick_match(self) -> None:
        row = self.table.currentRow()
        if not self.chosen() and row >= 0 and not self.table.isRowHidden(row):
            self._toggle(row)


class SecretKeysWindow(GlassDialog):
    """One window per main window: shown again rather than opened twice, and locked at every close."""

    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self._backend = backend
        self._scope = "local"
        self._busy = False
        self._unlocked = False
        self._open_check = ""  # The password check that opened it; "" when it opened with no account.
        self._cloud_problem = ""  # Why the account did not answer at this opening; Local and Global still open.
        self._opening = 0  # Work started before a close answers an opening that is over.
        self._rows: list[tuple[str, str, str | None]] = []
        self._editing = ""  # The key picked from the table: saving it again replaces it without asking.
        self._gate_mode = ""
        self._keys_size = _KEYS_SIZE  # The size the keys were last left at, kept for the next opening.
        self._grow = None
        self._wayland = QGuiApplication.platformName().startswith("wayland")
        self._page_progress = 0.0
        self._remapping = False
        self.cloud_picker = None
        self._relay = _Relay(self)
        self._relay.finished.connect(self._finish)
        self.setObjectName("secret-keys-window")
        self.setWindowTitle("Secret Keys")
        self.setModal(False)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.pages = QStackedWidget(self)
        if self._wayland:
            self.pages.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        outer.addWidget(self.pages)
        self.gate = self._build_gate()
        self.pages.addWidget(self.gate)
        self.keys_page = QWidget(self)
        self.pages.addWidget(self.keys_page)
        layout = QVBoxLayout(self.keys_page)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        title = QLabel("Secret Keys", self.keys_page)
        title.setProperty("role", "title")
        layout.addWidget(title)
        usage = QLabel(_USAGE, self.keys_page)
        usage.setWordWrap(True)
        usage.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(usage)

        scopes = QHBoxLayout()
        scopes.setSpacing(6)
        self._scope_group = QButtonGroup(self)
        self._scope_group.setExclusive(True)
        self.scope_buttons = {}
        for scope, label in SCOPES:
            button = QPushButton(label, self.keys_page)
            button.setCheckable(True)
            button.setAccessibleName(f"{label} keys")
            button.clicked.connect(lambda _checked=False, scope=scope: self.show_scope(scope))
            self._scope_group.addButton(button)
            self.scope_buttons[scope] = button
            scopes.addWidget(button)
        scopes.addStretch(1)
        layout.addLayout(scopes)
        self.hint = QLabel("", self.keys_page)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)

        # Each sketch's own choice for a name that both Local and Global Keys have.
        self.priority_row = QWidget(self.keys_page)
        priority = QHBoxLayout(self.priority_row)
        priority.setContentsMargins(0, 0, 0, 0)
        priority.setSpacing(6)
        priority.addWidget(QLabel("If both have the same name, this sketch uses:", self.priority_row))
        self._priority_group = QButtonGroup(self)
        self.priority_buttons = {}
        for scope, label in (("local", "Local"), ("global", "Global")):
            button = QPushButton(label, self.priority_row)
            button.setCheckable(True)
            button.setAccessibleName(f"Use the {label} key when both have the same name")
            button.clicked.connect(lambda _checked=False, scope=scope: self._prefer(scope))
            self._priority_group.addButton(button)
            self.priority_buttons[scope] = button
            priority.addWidget(button)
        priority.addStretch(1)
        layout.addWidget(self.priority_row)

        # Signed out, Cloud Keys shows no names at all: only a way to sign in.
        self.sign_in_panel = QWidget(self.keys_page)
        self.sign_in_panel.setObjectName("secret-keys-sign-in")
        panel = QVBoxLayout(self.sign_in_panel)
        panel.setContentsMargins(0, 12, 0, 12)
        panel.setSpacing(8)
        self.sign_in_heading = heading = QLabel(_SIGN_IN[0], self.sign_in_panel)
        heading.setProperty("role", "title")
        heading.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        panel.addWidget(heading)
        self.sign_in_about = about = QLabel(_SIGN_IN[1], self.sign_in_panel)
        about.setWordWrap(True)
        about.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        panel.addWidget(about)
        row = QHBoxLayout()
        row.addStretch(1)
        self.sign_in_button = QPushButton(_SIGN_IN[2], self.sign_in_panel)
        self.sign_in_button.setProperty("role", "primary")
        self.sign_in_button.setAccessibleName("Sign in to use Cloud Keys")
        self.sign_in_button.clicked.connect(self._sign_in)
        row.addWidget(self.sign_in_button)
        row.addStretch(1)
        panel.addLayout(row)
        panel.addStretch(1)
        self.sign_in_panel.hide()
        layout.addWidget(self.sign_in_panel, 1)

        self.table = QTableWidget(0, 3, self.keys_page)
        self.table.setObjectName("secret-keys-table")
        self.table.setAccessibleName("Saved keys")
        self.table.setHorizontalHeaderLabels(["Type", "Variable", "Key"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)  # Sized with the entry row: _fit_columns.
        self.table.viewport().installEventFilter(self)
        self.table.currentCellChanged.connect(lambda row, *_args: self._pick(row))
        layout.addWidget(self.table, 1)

        # The entry row: each field under its column, the type list under Type.
        self.editor_row = QWidget(self.keys_page)
        editor = QHBoxLayout(self.editor_row)
        editor.setContentsMargins(0, 0, 0, 0)
        editor.setSpacing(_GAP)
        self.type_box = _TypeBox(self.editor_row)
        self.type_box.setAccessibleName("Key type")
        for group, types in secret_keys.TYPES:
            if self.type_box.count():
                self.type_box.insertSeparator(self.type_box.count())
            self.type_box.addItem(group)
            self.type_box.model().item(self.type_box.count() - 1).setEnabled(False)  # A heading, not a type.
            for type_ in types:
                self.type_box.addItem(type_.removeprefix("py:"), type_)  # Its heading names the language.
        self._default_type()
        editor.addWidget(self.type_box)
        self.name_edit = QLineEdit(self.editor_row)
        self.name_edit.setPlaceholderText("Variable, e.g. WIFI_SSID")
        self.name_edit.setAccessibleName("Key name")
        self.name_edit.setMaxLength(64)
        self.name_edit.textEdited.connect(self._upper_name)
        editor.addWidget(self.name_edit)
        self.value_edit = QLineEdit(self.editor_row)
        self.value_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.value_edit.setPlaceholderText("Key")
        self.value_edit.setAccessibleName("Key value")
        self.value_edit.setMaxLength(secret_keys.MAX_VALUE)
        add_password_toggle(self.value_edit)
        self.value_edit.returnPressed.connect(self._save)
        editor.addWidget(self.value_edit)
        editor.addStretch(1)
        layout.addWidget(self.editor_row)

        self.status = QLabel("", self.keys_page)
        self.status.setWordWrap(True)
        self.status.setObjectName("secret-keys-status")
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.delete_button = QPushButton("Delete", self.keys_page)
        self.delete_button.clicked.connect(self._delete)
        actions.addWidget(self.delete_button)
        # Local and Global Keys only, and only while the account's Cloud Keys are open here.
        self.cloud_add_button = QPushButton("Add from Cloud", self.keys_page)
        self.cloud_add_button.setObjectName("secret-keys-add-from-cloud")
        self.cloud_add_button.setAccessibleName("Add a key from Cloud Keys")
        self.cloud_add_button.clicked.connect(self._pick_cloud_key)
        self.cloud_add_button.hide()
        actions.addWidget(self.cloud_add_button)
        actions.addStretch(1)
        close = QPushButton("Close", self.keys_page)
        close.clicked.connect(self.close)
        actions.addWidget(close)
        self.save_button = QPushButton("Save key", self.keys_page)
        self.save_button.setProperty("role", "primary")
        self.save_button.clicked.connect(self._save)
        actions.addWidget(self.save_button)
        layout.addLayout(actions)
        fit_dialog(self, _GATE_SIZE, _GATE_MINIMUM)
        self.scope_buttons["local"].setChecked(True)

    def _build_gate(self) -> QWidget:
        gate = QWidget(self)
        gate.setObjectName("secret-keys-gate")
        column = QVBoxLayout(gate)
        column.setContentsMargins(32, 24, 32, 24)
        column.setSpacing(10)
        column.addStretch(1)
        self.gate_title = QLabel("", gate)
        self.gate_title.setProperty("role", "title")
        self.gate_title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self.gate_title)
        self.gate_text = QLabel("", gate)
        self.gate_text.setWordWrap(True)
        self.gate_text.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self.gate_text)
        self.password_edit = self._password_field("Secret Keys password", gate)
        self.confirm_edit = self._password_field("Repeat the new password", gate)
        for field in (self.password_edit, self.confirm_edit):
            column.addWidget(field, 0, Qt.AlignmentFlag.AlignHCenter)
        self.gate_status = QLabel("", gate)
        self.gate_status.setWordWrap(True)
        self.gate_status.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(self.gate_status)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.gate_skip = QPushButton("Not now", gate)
        self.gate_skip.clicked.connect(self._enter_keys)
        buttons.addWidget(self.gate_skip)
        self.gate_button = QPushButton("", gate)
        self.gate_button.setProperty("role", "primary")
        self.gate_button.clicked.connect(self._gate_action)
        buttons.addWidget(self.gate_button)
        buttons.addStretch(1)
        column.addLayout(buttons)
        column.addStretch(2)
        return gate

    def _password_field(self, placeholder: str, parent) -> QLineEdit:
        field = QLineEdit(parent)
        field.setEchoMode(QLineEdit.EchoMode.Password)
        field.setPlaceholderText(placeholder)
        field.setAccessibleName(placeholder)
        field.setMinimumWidth(320)
        field.setMaxLength(128)  # Unlock takes older, longer passwords and the account password.
        add_password_toggle(field)
        field.returnPressed.connect(self._gate_action)
        return field

    # Opening and closing ---------------------------------------------------------------------------

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._remapping and not event.spontaneous() and not self._unlocked:
            self._gate_mode = ""
            self._fit_page(False, animate=False)
            self._open_gate()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if not self._remapping and not event.spontaneous():
            self._lock()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._wayland:
            self._set_page_progress(self._page_progress)

    def _bar(self) -> int:
        """The title bar's height, once the window has one: every size here is the room below it."""
        bar = getattr(self, "title_bar", None)
        return bar.height() if bar is not None else 0

    def _lock(self) -> None:
        if self._unlocked and self.pages.currentWidget() is self.keys_page and self._grow is None:
            self._keys_size = (self.width(), self.height() - self._bar())
        if self.cloud_picker is not None:
            self.cloud_picker.reject()
        self._opening += 1
        self._busy = self._unlocked = False
        self._open_check = self._cloud_problem = ""
        self._rows, self._editing = [], ""
        self.table.setRowCount(0)
        self._clear_editor()
        self._say("")
        self.pages.setCurrentWidget(self.gate)
        self._fit_page(False, animate=self.isVisible())  # Asking again in the open window shrinks it.

    def _fit_page(self, unlocked: bool, animate: bool) -> None:
        if self._grow is not None:
            self._grow.stop()
            self._grow.deleteLater()
            self._grow = None
        animate = animate and motion_enabled()
        preferred, minimum = (self._keys_size, _KEYS_MINIMUM) if unlocked else (_GATE_SIZE, _GATE_MINIMUM)
        area, bar = work_area(self), self._bar()
        preferred, minimum = (preferred[0], preferred[1] + bar), (minimum[0], minimum[1] + bar)
        width, height = preferred_size(area, *preferred)
        handle = self.windowHandle()
        margins = handle.frameMargins() if handle else QMargins()
        width = min(width, max(1, area.width - margins.left() - margins.right()))
        height = min(height, max(1, area.height - margins.top() - margins.bottom()))
        target = QSize(width, height)
        self.setMinimumSize(min(_GATE_MINIMUM[0], width), min(_GATE_MINIMUM[1] + bar, height))

        def finish():
            if self._wayland and not unlocked:
                self._resize_wayland(target)
            self.setMinimumSize(min(minimum[0], width), min(minimum[1], height))

        if self._wayland:
            if unlocked:
                self._resize_wayland(target)
            self._animate_resize(self._page_progress, float(unlocked), self._set_page_progress, animate, finish)
            return

        center = self.frameGeometry().center()

        def apply(size):
            frame = QRect(QPoint(), size).marginsAdded(margins)
            frame.moveCenter(center)
            frame = QRect(*fit_rect(frame.x(), frame.y(), frame.width(), frame.height(), area))
            self.setGeometry(frame.marginsRemoved(margins))

        self._animate_resize(self.size(), target, apply, animate, finish)

    def _resize_wayland(self, size: QSize) -> None:
        if self.size() == size:
            return
        handle = self.windowHandle()
        if not self.isVisible() or handle is None or not handle.isExposed():
            self.resize(size)
            return
        # Remap the transient so the compositor places its new size over the workspace.
        self._remapping = True
        try:
            self.hide()
            self.resize(size)
            self.show()
        finally:
            self._remapping = False

    def _set_page_progress(self, progress: float) -> None:
        self._page_progress = progress
        horizontal = round(max(0, self.width() - _GATE_SIZE[0]) * (1.0 - progress))
        vertical = round(max(0, self.height() - self._bar() - _GATE_SIZE[1]) * (1.0 - progress))
        self.layout().setContentsMargins(horizontal // 2, vertical // 2,
                                         horizontal - horizontal // 2, vertical - vertical // 2)

    def _animate_resize(self, start, end, apply, animate: bool, finish=None) -> None:
        if not animate or start == end:
            apply(end)
            if finish is not None:
                finish()
            return
        grow = QVariantAnimation(self)
        grow.setDuration(_GROW_MS)
        grow.setEasingCurve(QEasingCurve.Type.OutCubic)
        grow.setStartValue(start)
        grow.setEndValue(end)
        grow.valueChanged.connect(apply)

        def done():
            self._grow = None
            if finish is not None:
                finish()
            grow.deleteLater()

        grow.finished.connect(done)
        self._grow = grow
        grow.start()

    def _open_gate(self) -> None:
        """Every opening starts here: the account's password check, fetched fresh when it can be.
        With no account and no password on this computer, Local and Global Keys open at once."""
        service = self._service()
        if service and service.is_authenticated:
            self._gate("checking")
            self._run(lambda: secret_keys.refresh_cloud(service), lambda _names: self._checked(None),
                      failed=self._checked)
        elif secret_keys.cached_password():
            self._gate("enter", "You are signed out, so only your Secret Keys password opens it.")
        else:
            self._enter_keys()  # Cloud Keys shows its own sign-in.

    def _checked(self, error) -> None:
        if secret_keys.cached_password(self._service().account_id):
            self._gate("enter", "" if error is None else
                       "Your account did not answer, so only your Secret Keys password opens it now.")
        elif error is None:
            self._gate("create")
        else:  # Cloud Keys wait for the account; Local and Global Keys are this computer's and open now.
            self._cloud_problem = str(error) or "Your account did not answer."
            self._enter_keys()
            if self._scope != "cloud":
                self._say(f"{_UNREACHABLE}, so Cloud Keys are not open. Local and Global Keys work as usual.")

    def _gate(self, mode: str, message: str = "", problem: bool = False) -> None:
        title, text, fields, button = _GATE[mode]
        self._gate_mode = mode
        self.pages.setCurrentWidget(self.gate)
        self.gate_title.setText(title)
        self.gate_text.setText(text)
        self.gate_text.setVisible(bool(text))
        self.password_edit.setPlaceholderText("New Secret Keys password" if fields == 2 else "Secret Keys password")
        for field in (self.password_edit, self.confirm_edit):
            field.clear()
            hide_password(field)
        self.password_edit.setVisible(fields >= 1)
        self.confirm_edit.setVisible(fields == 2)
        self.gate_button.setText(button)
        self.gate_button.setVisible(bool(button))
        self.gate_skip.setVisible(mode == "change")
        self._gate_say(message, problem)
        if fields:
            self.password_edit.setFocus()

    def _gate_say(self, text: str, problem: bool = False) -> None:
        self._ink(self.gate_status, problem)
        self.gate_status.setText(text)

    def _gate_action(self) -> None:
        if self._busy:
            return
        mode = self._gate_mode
        if mode == "retry":
            self._open_gate()
        elif mode == "enter":
            self._unlock()
        elif mode in ("create", "change"):
            self._set_password()

    def _unlock(self) -> None:
        password = self.password_edit.text()
        if not password:
            self._gate_say("Enter your Secret Keys password.", True)
            return
        service = self._service()
        signed_in = bool(service and service.is_authenticated)
        if secret_keys.password_matches(password, secret_keys.cached_password(service.account_id if signed_in else None)):
            self._enter_keys()
        elif signed_in:
            self._gate_say("Checking your account password…")
            self._run(lambda: service.verify_account_password(password), self._account_checked,
                      failed=lambda error: self._gate_say(
                          f"Wrong password. Your account password could not be checked: {error}", True))
        else:
            self._gate_say("Wrong password.", True)

    def _account_checked(self, matched) -> None:
        if matched:
            self._gate("change")  # Opened with the account password: offer a new Secret Keys password.
        else:
            self._gate_say("Wrong password.", True)
            self.password_edit.selectAll()

    def _set_password(self) -> None:
        new, again = self.password_edit.text(), self.confirm_edit.text()
        problem = secret_keys.password_problem(new)
        if problem:
            self._gate_say(problem, True)
            return
        if new != again:
            self._gate_say("The two passwords do not match.", True)
            return
        service = self._service()
        self._gate_say("Saving your Secret Keys password…")
        self._run(lambda: secret_keys.set_password(service, new), lambda _result: self._enter_keys(),
                  failed=lambda error: self._gate_say(str(error) or "Your account did not answer.", True))

    def _enter_keys(self) -> None:
        # Opened from the password it showed: the window grows to the keys. Opened with no password to
        # ask (signed out, none on this computer), it is the keys' size before it is painted.
        asked = bool(self._gate_mode) and self.pages.currentWidget() is self.gate
        self._unlocked = True
        service = self._service()
        self._open_check = secret_keys.cached_password(
            service.account_id if service and service.is_authenticated else None)
        for field in (self.password_edit, self.confirm_edit):
            field.clear()
        self.pages.setCurrentWidget(self.keys_page)
        self._fit_page(True, animate=asked and self.isVisible())
        self.show_scope(self._scope)

    # State ---------------------------------------------------------------------------------------

    def _sketch_dir(self):
        folder = getattr(self._backend, "sketch_dir_path", None)
        return Path(folder) if folder else None

    def _service(self):
        return getattr(self._backend, "cloud_sketch_service", None)

    @staticmethod
    def _ink(label: QLabel, problem: bool) -> None:
        from main.core.log_colors import glass_inks
        from main.core.theme import Theme
        label.setStyleSheet(f"color: {glass_inks(Theme.active_theme)['error']};" if problem else "")

    def _say(self, text: str, problem: bool = False) -> None:
        self._ink(self.status, problem)
        self.status.setText(text)

    def show_scope(self, scope: str) -> None:
        self._scope = scope
        self.scope_buttons[scope].setChecked(True)
        if not self._unlocked:
            return  # Nothing shows until the password does.
        sketch = self._sketch_dir()
        hint = _HINTS[scope]
        if scope == "local":
            hint = (f"Sketch {sketch.name}. " + hint) if sketch else "Open a sketch to keep keys for it."
        self.hint.setText(hint)
        self._say("")
        self._show_priority()
        self._clear_editor()
        if scope == "cloud":
            self.cloud_add_button.hide()
            self._show_cloud()
        else:
            self._show_key_editor(True)
            self._fill(lambda: secret_keys.entries(scope, sketch), usable=scope != "local" or sketch is not None)
            self._show_cloud_add()

    def _show_priority(self) -> None:
        sketch = self._sketch_dir()
        shown = sketch is not None and self._scope != "cloud"
        if shown:
            try:
                self.priority_buttons[secret_keys.priority(sketch)].setChecked(True)
            except secret_keys.SecretKeyError:
                shown = False  # Its key file cannot be read; Local Keys says so.
        self.priority_row.setVisible(shown)

    def _prefer(self, scope: str) -> None:
        try:
            secret_keys.set_priority(self._sketch_dir(), scope)
        except (secret_keys.SecretKeyError, OSError) as error:
            self._show_priority()
            self._say(str(error), True)
            return
        self._say(f"This sketch now uses {dict(SCOPES)[scope]} for a name that both have.")

    def _fill(self, read, usable=True) -> None:
        try:
            rows = read() if usable else []
        except secret_keys.SecretKeyError as error:
            rows = []
            self._say(str(error), True)
        self._rows = rows
        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for row, (name, type_, value) in enumerate(rows):
            self.table.setItem(row, 0, QTableWidgetItem(secret_keys.type_label(type_)))
            self.table.setItem(row, 1, QTableWidgetItem(name))
            self.table.setCellWidget(row, 2, _KeyCell(value, self.table))
        for widget in (self.table, self.type_box, self.name_edit, self.value_edit, self.save_button,
                       self.delete_button, self.cloud_add_button):
            widget.setEnabled(usable and not self._busy)

    def _show_cloud(self, refresh: bool = True) -> None:
        """Signed in, this computer's copy at once, then the account's own list."""
        service = self._service()
        signed_in = bool(service and service.is_authenticated)
        self._show_key_editor(signed_in)
        if not signed_in:
            self.hint.setText("")
            self._rows = []
            self.table.setRowCount(0)  # No account, no names: not even ones kept from an earlier sign-in.
            return
        if self._cloud_problem:  # This opening could not reach the account: only this tab waits for it.
            self._show_key_editor(False, problem=self._cloud_problem)
            self.hint.setText("")
            self._rows = []
            self.table.setRowCount(0)
            return
        if not self._open_check or self._open_check != secret_keys.cached_password(service.account_id):
            # Opened with no account (or by another account's password): this account's password opens its keys.
            self._lock()
            self._open_gate()
            return
        self._fill(lambda: secret_keys.entries("cloud"))
        if refresh and not self._busy:
            self._say("Working with your Cloud Keys…")
            self._run(lambda: secret_keys.refresh_cloud(service), self._cloud_listed)

    def _show_key_editor(self, shown: bool, problem: str = "") -> None:
        """The key table, entry row and Save/Delete, or (Cloud Keys signed out, or its account not
        answering) the panel that signs in or tries the account again."""
        for widget in (self.table, self.editor_row, self.delete_button, self.save_button):
            widget.setVisible(shown)
        heading, about, button = (_UNREACHABLE, problem, "Try again") if problem else _SIGN_IN
        self.sign_in_heading.setText(heading)
        self.sign_in_about.setText(about)
        self._ink(self.sign_in_about, bool(problem))
        self.sign_in_button.setText(button)
        self.sign_in_button.setAccessibleName("Try your account again" if problem else "Sign in to use Cloud Keys")
        self.sign_in_panel.setVisible(not shown)

    def _cloud_open(self) -> bool:
        """The account's Cloud Keys are open here: signed in, and opened with that account's password."""
        service = self._service()
        if not (service and service.is_authenticated) or not self._open_check:
            return False
        return self._open_check == secret_keys.cached_password(service.account_id)

    def _show_cloud_add(self) -> None:
        shown = self._unlocked and self._scope != "cloud" and self._cloud_open()
        self.cloud_add_button.setVisible(shown)
        if shown:
            try:
                empty = not secret_keys.names("cloud")
            except secret_keys.SecretKeyError:
                empty = True
            self.cloud_add_button.setToolTip("Your Cloud Keys have no keys yet." if empty else
                                             f"Add a key from Cloud Keys to {dict(SCOPES)[self._scope]}.")
            if empty:
                self.cloud_add_button.setEnabled(False)

    def _pick_cloud_key(self) -> None:
        """A window of the account's Cloud Keys; the ticked ones are added to this tab with their types."""
        if self._busy or self._scope == "cloud" or not self._cloud_open():
            return
        if self.cloud_picker is not None:
            self.cloud_picker.raise_()
            self.cloud_picker.activateWindow()
            return
        try:
            rows = secret_keys.entries("cloud")
        except secret_keys.SecretKeyError as error:
            self._say(str(error), True)
            return
        scope = self._scope
        picker = CloudKeyPicker(rows, dict(SCOPES)[scope], self)
        self.cloud_picker = picker

        def closed(result):
            names = picker.chosen() if int(result) == CloudKeyPicker.DialogCode.Accepted.value else []
            self.cloud_picker = None
            picker.deleteLater()
            if names and self._unlocked and self._scope == scope:
                self._add_from_cloud(names)

        picker.finished.connect(closed)
        picker.open()  # Window-modal over Secret Keys; it answers through finished.

    def _add_from_cloud(self, names: list[str]) -> None:
        if self._scope == "cloud" or not self._cloud_open():
            return
        existing = {row[0] for row in self._rows}
        taken = [name for name in names if name in existing]
        kept = taken if taken and not self._replace(*taken) else []
        added, problems = [], []
        for name in names:
            if name in kept:
                continue
            try:
                secret_keys.copy_from_cloud(self._scope, name, self._sketch_dir() if self._scope == "local" else None)
                added.append(name)
            except secret_keys.SecretKeyError as error:
                problems.append(str(error))  # The other keys are still added.
        self.show_scope(self._scope)
        said = [f"Added {', '.join(added)} from Cloud Keys to {dict(SCOPES)[self._scope]}."] if added else []
        said += [f"{name} was kept as it was." for name in kept]
        self._say(" ".join(said + problems), bool(problems))

    def _sign_in(self) -> None:
        """Open the Cloud sign-in, which closes itself once the account is in; Cloud Keys then asks for
        the account's Secret Keys password (or a new one) before it shows them. When the account did not
        answer at this opening, the same button tries it again."""
        if self._cloud_problem:
            if not self._busy:
                self._lock()
                self._open_gate()
            return
        service = self._service()
        if not (service and service.is_authenticated):  # Signed in elsewhere meanwhile: nothing to ask.
            from main.qt.cloud_sketch_panel import show_cloud_dialog
            show_cloud_dialog(self._backend, parent=self, sign_in_only=True)
        if self._scope == "cloud":
            self.show_scope("cloud")
            self.raise_()
            self.activateWindow()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.table.viewport() and event.type() == QEvent.Type.Resize:
            self._fit_columns()  # Qt reports no new sizes when it stretches columns, so size them here.
        return super().eventFilter(watched, event)

    def _fit_columns(self) -> None:
        """Type keeps its width and Variable and Key share the rest; each entry field sits under its column."""
        rest = max(80, self.table.viewport().width() - _TYPE_WIDTH)
        header = self.table.horizontalHeader()
        fields = (self.type_box, self.name_edit, self.value_edit)
        for column, (field, size) in enumerate(zip(fields, (_TYPE_WIDTH, rest // 2, rest - rest // 2))):
            header.resizeSection(column, size)
            field.setFixedWidth(max(40, size - (_GAP if column < len(fields) - 1 else 0)))
        self.editor_row.layout().setContentsMargins(self.table.frameWidth(), 0, 0, 0)

    def _default_type(self) -> None:
        self.type_box.setCurrentIndex(self.type_box.findData(secret_keys.DEFAULT_TYPE))

    def _clear_editor(self) -> None:
        self._editing = ""
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self._default_type()
        self.name_edit.clear()
        self.value_edit.clear()
        hide_password(self.value_edit)

    # Actions ---------------------------------------------------------------------------------------

    def _upper_name(self, text: str) -> None:
        cursor = self.name_edit.cursorPosition()
        self.name_edit.setText(text.upper().replace(" ", "_").replace("-", "_"))
        self.name_edit.setCursorPosition(cursor)
        if self.name_edit.text() != self._editing:
            self._editing = ""  # A new name: saving over an existing one asks first.

    def _pick(self, row: int) -> None:
        if not 0 <= row < len(self._rows):
            return
        name, type_, value = self._rows[row]
        self._editing = name
        self.type_box.setCurrentIndex(max(0, self.type_box.findData(type_)))
        self.name_edit.setText(name)
        self.value_edit.setText(value or "")
        hide_password(self.value_edit)
        self._say("" if value is not None else "This key was saved on another computer. Enter its value again "
                  "and save it.", value is None)

    def _replace(self, *names: str) -> bool:
        where, many = dict(SCOPES)[self._scope], len(names) > 1
        answer = QMessageBox.question(
            self, "Replace keys?" if many else "Replace key?",
            f"{', '.join(names)} already {'exist' if many else 'exists'} in {where}. "
            f"Do you want to replace {'them' if many else 'it'}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def _save(self) -> None:
        name, value = self.name_edit.text().strip(), self.value_edit.text()
        type_ = self.type_box.currentData() or secret_keys.DEFAULT_TYPE
        problem = secret_keys.name_problem(name) or secret_keys.value_problem(type_, value)
        if problem:
            self._say(problem, True)
            return
        if name != self._editing and any(row[0] == name for row in self._rows) and not self._replace(name):
            self._say(f"{name} was kept as it was.")
            return
        if self._scope == "cloud":
            service = self._service()
            self._say("Working with your Cloud Keys…")
            self._run(lambda: secret_keys.store_cloud(service, name, value, type_),
                      lambda _result: self._saved(name, "cloud"))
            return
        try:
            secret_keys.store(self._scope, name, value, self._sketch_dir(), type_)
        except secret_keys.SecretKeyError as error:
            self._say(str(error), True)
            return
        self._saved(name, self._scope)

    def _saved(self, name: str, scope: str) -> None:
        if self._scope == "cloud":
            self._clear_editor()
            self._fill(lambda: secret_keys.entries("cloud"))
        else:
            self.show_scope(self._scope)
        self._say(f"Saved {name} in {dict(SCOPES)[scope]}.")
        self.name_edit.setFocus(Qt.FocusReason.OtherFocusReason)  # Ready for the next key's name.

    def _delete(self) -> None:
        name = self.name_edit.text().strip()
        if not name and 0 <= self.table.currentRow() < len(self._rows):
            name = self._rows[self.table.currentRow()][0]
        if not name:
            self._say("Choose a key to delete.", True)
            return
        if self._scope == "cloud":
            service = self._service()
            self._say("Working with your Cloud Keys…")
            self._run(lambda: secret_keys.remove_cloud(service, name), lambda _result: self._deleted(name))
            return
        try:
            secret_keys.remove(self._scope, name, self._sketch_dir())
        except secret_keys.SecretKeyError as error:
            self._say(str(error), True)
            return
        self._deleted(name)

    def _deleted(self, name: str) -> None:
        self.show_scope(self._scope)
        self._say(f"Deleted {name}.")

    def _cloud_listed(self, _names) -> None:
        if self._scope == "cloud":
            self._fill(lambda: secret_keys.entries("cloud"))

    # Cloud work ------------------------------------------------------------------------------------

    def _run(self, work, done, failed=None) -> None:
        if self._busy:
            return
        self._busy = True
        opening = self._opening
        for widget in (self.save_button, self.delete_button, self.gate_button, self.gate_skip):
            widget.setEnabled(False)

        def worker():
            try:
                result, error = work(), None
            except Exception as exc:  # Shown to the user below; values are never part of a message.
                result, error = None, exc
            self._relay.finished.emit(opening, done, failed, result, error)

        threading.Thread(target=worker, name="secret-keys-cloud", daemon=True).start()

    @Slot(object, object, object, object, object)
    def _finish(self, opening, done, failed, result, error) -> None:
        if opening != self._opening:
            return  # Started before the window closed: that opening is over.
        self._busy = False
        for widget in (self.save_button, self.delete_button, self.gate_button, self.gate_skip):
            widget.setEnabled(True)
        if error is None:
            if self._unlocked:
                self._say("")
            done(result)
        elif failed is not None:
            failed(error)
        else:
            if self._scope == "cloud":
                self._show_cloud(refresh=False)  # Asking again at once would repeat the same failure.
            self._say(str(error) or "Your account did not answer.", True)
