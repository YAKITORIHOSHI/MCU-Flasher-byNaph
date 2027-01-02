"""Cloud account and explicit sketch synchronization in owned Qt dialogs.

Vault access, source scans and network calls run in one bounded background job.
Closing a view invalidates its completion; no automatic push/pull is scheduled.
"""
from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QEvent, QTimer
from PySide6.QtGui import QAction, QPainter, QPalette
from PySide6.QtWidgets import (
    QWidget, QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QScrollArea, QFrame, QLabel, QLineEdit, QCheckBox, QListWidget,
    QListWidgetItem, QFileDialog, QMessageBox, QInputDialog, QComboBox, QSizePolicy,
    QPushButton,
)

from main.qt.glass import GlassDialog
from main.qt.icons import ActionButton, icon
from main.qt.setup_components import GlassCard
from main.qt.assistant_loader import _PhaseTrace
from main.core.cloud_sketch_service import (CloudSketchService, CloudNameConflict, CloudLocalConflict, CloudLocalCopy,
                                            CloudError, read_project_link)
from main.qt.combo_popup import GlassMenu
from main.qt.sketch_row_delegate import SKETCH_LANGUAGE_ROLE, SketchRowDelegate
from main.qt.theme import tips_only_when_cut


_CLOUD_UI_GATE = threading.Lock()


def add_password_toggle(field: QLineEdit) -> QAction:
    """Put an eye button inside a password field that shows or hides what was typed."""
    action = QAction(field)
    action.setObjectName("cloud-password-eye")
    action.setCheckable(True)

    def show(visible):
        field.setEchoMode(QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password)
        action.setIcon(icon("eye-off" if visible else "eye", size=16))
        label = "Hide password" if visible else "Show password"
        action.setText(label)
        action.setToolTip(label)

    action.toggled.connect(show)
    show(False)
    field.addAction(action, QLineEdit.ActionPosition.TrailingPosition)
    field.password_toggle = action
    return action


def hide_password(field: QLineEdit) -> None:
    toggle = getattr(field, "password_toggle", None)
    if toggle is not None:
        toggle.setChecked(False)


class _ElidedLabel(QLabel):
    """Keep account/status text readable without letting long values widen a card."""

    def __init__(self, *args):
        super().__init__(*args)
        tips_only_when_cut(self)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self, event):
        if self.wordWrap():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        painter.setFont(self.font())
        lines = self.text().splitlines() or [""]
        rect = self.contentsRect()
        line_height = self.fontMetrics().height()
        visible_lines = max(1, rect.height() // line_height)
        if len(lines) > visible_lines:
            lines = lines[:visible_lines - 1] + [" ".join(lines[visible_lines - 1:])]
        top = rect.top() + max(0, (rect.height() - line_height * len(lines)) // 2)
        for line in lines:
            elided = self.fontMetrics().elidedText(line, Qt.TextElideMode.ElideRight, rect.width())
            painter.drawText(rect.x(), top, rect.width(), line_height,
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)
            top += line_height


def _prompt_body(parent, layout):
    scroll = QScrollArea(parent)
    scroll.setObjectName("cloud-prompt-scroll")
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setMinimumSize(0, 0)
    scroll.viewport().setAutoFillBackground(False)
    body = QWidget(scroll)
    body.setObjectName("cloud-content")
    content = QVBoxLayout(body)
    content.setContentsMargins(0, 0, 0, 0)
    content.setSpacing(10)
    scroll.setWidget(body)
    layout.addWidget(scroll, 1)
    return scroll, body, content


def _fit_prompt_fields(fields):
    for field in fields:
        field.ensurePolished()
        field.setMinimumHeight(max(32, field.fontMetrics().height() + 18))


class _CloudUploadDialog(GlassDialog):
    """Choose a local project only when the user asks to upload one."""

    def __init__(self, root="", parent=None):
        super().__init__(parent)
        noun = getattr(parent, "_noun", "sketch")
        self.setWindowTitle(f"Upload local {noun}")
        self.setModal(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        self._glass = GlassCard(self, radius=10)
        if parent is not None and hasattr(parent, "_palette"):
            self._glass.set_palette(parent._palette)
        outer.addWidget(self._glass)
        layout = QVBoxLayout(self._glass)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        self._body_scroll, body, content = _prompt_body(self._glass, layout)
        heading = QLabel(f"Upload a local {noun}", body)
        heading.setObjectName("cloud-heading")
        content.addWidget(heading)
        description = QLabel(f"Choose a {noun} folder and its cloud name.", body)
        description.setWordWrap(True)
        content.addWidget(description)
        row = QHBoxLayout()
        self.folder = QLineEdit(root, body)
        self.folder.setReadOnly(True)
        self.folder.setMinimumWidth(0)
        self.folder.setPlaceholderText(f"Choose a {noun} folder")
        self.folder.setAccessibleName("Local sketch folder to upload")
        row.addWidget(self.folder, 1)
        self.browse_button = QPushButton("Browse", body)
        self.browse_button.clicked.connect(self._browse)
        row.addWidget(self.browse_button)
        content.addLayout(row)
        self.name = QLineEdit(Path(root).name if root else "", body)
        self.name.setMaxLength(100)
        self.name.setMinimumWidth(0)
        self.name.setPlaceholderText(f"{noun.capitalize()} name")
        self.name.setAccessibleName("Cloud sketch name")
        content.addWidget(self.name)
        note = QLabel(getattr(parent, "_upload_note", "Sketch source files and notes are included."), body)
        note.setObjectName("cloud-secondary")
        note.setWordWrap(True)
        content.addWidget(note)
        content.addStretch(1)
        actions = QHBoxLayout()
        self.cancel_button = QPushButton("Cancel", self._glass)
        self.cancel_button.clicked.connect(self.reject)
        self.upload_button = QPushButton("Upload", self._glass)
        self.upload_button.setProperty("cloudPrimary", True)
        self.upload_button.clicked.connect(self.accept)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.upload_button)
        layout.addLayout(actions)
        self.folder.textChanged.connect(lambda: self.upload_button.setEnabled(bool(self.folder.text())))
        self.upload_button.setEnabled(bool(root))
        self.setStyleSheet(parent.styleSheet() if parent else "")
        _fit_prompt_fields((self.folder, self.name))
        from main.qt.responsive import fit_dialog, ScreenWatcher
        fit_dialog(self, (560, 320), (360, 280))
        self._screen_watcher = ScreenWatcher(self, lambda _screen:
            _fit_prompt_fields((self.folder, self.name)))

    def _browse(self):
        path = QFileDialog.getExistingDirectory(self, self.folder.placeholderText(), self.folder.text())
        if path:
            self.folder.setText(path)
            self.name.setText(Path(path).name)


class _CloudSketchActionDialog(GlassDialog):
    """Compact rename/collision prompt with pinned actions and a scrolling body."""

    def __init__(self, name, parent, *, matches=None):
        super().__init__(parent)
        self.choice = ""
        noun = parent._noun
        self.setWindowTitle(f"{noun.capitalize()} already exists" if matches else f"Rename cloud {noun}")
        card = GlassCard(self, radius=10)
        card.set_palette(parent._palette)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.addWidget(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        self._body_scroll, body, content = _prompt_body(card, layout)
        note = QLabel(body)
        note.setTextFormat(Qt.TextFormat.PlainText)
        note.setWordWrap(True)
        note.setMinimumWidth(0)
        note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        content.addWidget(note)
        self.name = QLineEdit(name, body)
        self.name.setMaxLength(100)
        self.name.setMinimumWidth(0)
        self.name.setAccessibleName("New cloud sketch name")
        self.target = QComboBox(body)
        self.target.setMinimumWidth(0)
        self.target.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        if matches:
            note.setText(f'A {noun} named “{name}” already exists. Replace its cloud sources and keep version history, or save a numbered copy.')
            self.name.hide()
            for row in matches:
                self.target.addItem(f"{row['name']} · Updated {CloudSketchPanel._display_time(row.get('updated_at'))}",
                                    dict(row))
                self.target.setItemData(self.target.count() - 1, row['name'], Qt.ItemDataRole.ToolTipRole)
            self.target.setAccessibleName("Existing sketch to replace")
            self.target.setVisible(len(matches) > 1)
            content.addWidget(self.target)
        else:
            note.setText(f"Enter a new name. The {noun}'s folder and main {parent._main_file} on this computer are renamed with it.")
            self.target.hide()
            content.addWidget(self.name)
        content.addStretch(1)
        actions = QHBoxLayout()
        def add(text, choice):
            button = QPushButton(text, card)
            button.clicked.connect(lambda: self._choose(choice))
            actions.addWidget(button)
            return button
        add("Cancel", "")
        if matches:
            add("Replace", "replace")
            self.confirm_button = add("Save a copy", "copy")
        else:
            self.confirm_button = add("Rename", "rename")
            self.name.textChanged.connect(lambda text: self.confirm_button.setEnabled(bool(text.strip())))
        self.confirm_button.setProperty("cloudPrimary", True)
        self.confirm_button.setDefault(True)
        layout.addLayout(actions)
        self.setStyleSheet(parent.styleSheet())
        _fit_prompt_fields((self.name,))
        from main.qt.responsive import fit_dialog, ScreenWatcher
        fit_dialog(self, (480, 250), (320, 210))
        self._screen_watcher = ScreenWatcher(self, lambda _screen: _fit_prompt_fields((self.name,)))
        if not matches:
            self.name.selectAll()
            self.name.setFocus()

    def _choose(self, choice):
        self.choice = choice
        self.accept() if choice else self.reject()


class _CloudPasswordDialog(GlassDialog):
    """Change the signed-in account's password: the current one, then the new one twice."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Change password")
        card = GlassCard(self, radius=10)
        card.set_palette(parent._palette)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.addWidget(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        self._body_scroll, body, content = _prompt_body(card, layout)
        note = QLabel("Enter your current password, then the new one twice. It needs at least six characters.", body)
        note.setWordWrap(True)
        note.setMinimumWidth(0)
        note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        content.addWidget(note)
        self.fields = []
        for placeholder, name in (("Current password", "Current cloud account password"),
                                  ("New password", "New cloud account password"),
                                  ("New password again", "Confirm new cloud account password")):
            field = QLineEdit(body)
            field.setEchoMode(QLineEdit.EchoMode.Password)
            field.setPlaceholderText(placeholder)
            field.setAccessibleName(name)
            field.setMinimumWidth(0)
            add_password_toggle(field)
            content.addWidget(field)
            self.fields.append(field)
        self.current, self.new, self.confirm = self.fields
        self.problem = QLabel(body)
        self.problem.setObjectName("cloud-secondary")
        self.problem.setWordWrap(True)
        content.addWidget(self.problem)
        content.addStretch(1)
        actions = QHBoxLayout()
        cancel = QPushButton("Cancel", card)
        cancel.clicked.connect(self.reject)
        self.confirm_button = QPushButton("Change password", card)
        self.confirm_button.setProperty("cloudPrimary", True)
        self.confirm_button.setDefault(True)
        self.confirm_button.clicked.connect(self.accept)
        actions.addWidget(cancel)
        actions.addWidget(self.confirm_button)
        layout.addLayout(actions)
        for field in self.fields:
            field.textChanged.connect(self._check)
        self._check()
        self.setStyleSheet(parent.styleSheet())
        _fit_prompt_fields(self.fields)
        from main.qt.responsive import fit_dialog, ScreenWatcher
        fit_dialog(self, (440, 300), (320, 260))
        self._screen_watcher = ScreenWatcher(self, lambda _screen: _fit_prompt_fields(self.fields))
        self.current.setFocus()

    def _check(self):
        new, confirm = self.new.text(), self.confirm.text()
        problem = ("" if not new else "Use at least six characters." if len(new) < 6 else
                   "The new passwords do not match." if confirm and confirm != new else "")
        self.problem.setText(problem)
        self.confirm_button.setEnabled(bool(self.current.text()) and len(new) >= 6 and confirm == new)


class _CloudLocalReplaceDialog(GlassDialog):
    """Explain exactly which local sources an explicitly approved pull replaces; opening the
    local copy instead is the default."""

    OPEN_LOCAL = 2  # done() code of "Open local"

    def __init__(self, conflict, parent):
        super().__init__(parent)
        linked = "edited" in conflict  # This computer's copy of the same cloud sketch, not a same-name project.
        self.setWindowTitle("Sketch already on this computer" if linked else "Local sketch project already exists")
        card = GlassCard(self, radius=10)
        card.set_palette(parent._palette)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.addWidget(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        self._body_scroll, body, content = _prompt_body(card, layout)
        note = QLabel(body)
        note.setTextFormat(Qt.TextFormat.PlainText)
        note.setWordWrap(True)
        note.setMinimumWidth(0)
        note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        if linked:
            difference = ("It has changes that are not in Cloud yet, and Cloud also has a newer version."
                          if conflict["edited"] and conflict["moved"] else
                          "It has changes that are not in Cloud yet." if conflict["edited"] else
                          "Cloud has a newer version of it.")
            note.setText(f'“{conflict["name"]}” is already saved on this computer:\n\n{conflict["root"]}\n\n'
                         f'{difference}\n\nOpen the copy on this computer instead? Use cloud replaces its root '
                         'sketch sources and text notes with the cloud version and keeps a recovery copy of them.')
        else:
            note.setText(f'A local sketch project named “{conflict["name"]}” already exists:\n\n'
                         f'{conflict["root"]}\n\n'
                         'Open that local project instead, or replace its root sketch sources and text notes '
                         'with this cloud version? Local source files absent from the cloud version will be '
                         'removed. A recovery copy of saved sources is kept. Other files, build caches and AI '
                         'history are kept.')
        content.addWidget(note)
        content.addStretch(1)
        actions = QHBoxLayout()
        self.cancel_button = QPushButton("Cancel", card)
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        self.replace_button = QPushButton("Use cloud" if linked else "Replace", card)
        self.replace_button.setAutoDefault(False)
        self.replace_button.clicked.connect(self.accept)
        self.open_button = QPushButton("Open local", card)
        self.open_button.setDefault(True)
        self.open_button.setProperty("cloudPrimary", True)
        self.open_button.clicked.connect(lambda: self.done(self.OPEN_LOCAL))
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.replace_button)
        actions.addWidget(self.open_button)
        layout.addLayout(actions)
        self.setStyleSheet(parent.styleSheet())
        from main.qt.responsive import fit_dialog, ScreenWatcher
        fit_dialog(self, (480, 310), (320, 240))
        self._screen_watcher = ScreenWatcher(self)


class CloudSketchPanel(QWidget):
    palette_changed = Signal(dict)
    project_pulled = Signal(str)
    cloud_opened = Signal(str)
    signed_in = Signal()
    _finished = Signal(int, object)
    _job_phase = Signal(int, int)

    # Account loading and sign-in say what is happening, step by step, in place of the form.
    # Deliberately still, like the assistant's loader: a step lights when it really starts.
    _LOADING_STEPS = {
        "initialize": ("Loading your cloud account", (
            "Restoring a kept sign-in, if you chose Remember me…",
            "Checking the connection to the cloud service…",
            "Loading your sketches…")),
        "sign_in": ("Signing in", (
            "Checking your email and password with the cloud service…",
            "Checking the connection to the cloud service…",
            "Signed in. Loading your sketches…")),
        "create": ("Creating your account", (
            "Creating your account with the cloud service…",
            "Checking the connection to the cloud service…",
            "Account created. Loading your sketches…")),
    }
    LOADING_ELAPSED_AFTER_SECONDS = 5
    _noun, _main_file = "sketch", ".ino"  # What the list holds: MCU Simulator also keeps whole projects.

    def __init__(self, backend=None, parent=None, *, service=None, this_sketch=False, sign_in_only=False):
        super().__init__(parent)
        self._backend = backend
        # Opened only to sign in (Secret Keys' Cloud Keys): the sketch list is never loaded.
        self._sign_in_only = bool(sign_in_only)
        # The workspace's Cloud button is about its open sketch alone: Push, Pull and Versions once it is
        # linked, Upload local until then. The project selector, made for choosing, lists every sketch.
        self._this_sketch = bool(this_sketch)
        self._uploaded = ("", "")  # (local folder, cloud sketch) of the upload whose cloud copy was asked for.
        self._service = service or getattr(backend, "cloud_sketch_service", None) or CloudSketchService()
        self._closed = False
        self._initialized = False
        self._busy = False
        self._waiting_for_save = False
        self._generation = 0
        self._state = {}
        self._saved_login_exists = False
        self._cards = []
        self._forms = []
        self._job_buttons = []
        self._project_token = None
        self._held_editors = []
        self.setObjectName("cloud-sketch-panel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumSize(0, 0)
        self._content_fit_timer = QTimer(self)
        self._content_fit_timer.setSingleShot(True)
        self._content_fit_timer.timeout.connect(self._fit_centered_content)
        self._setup_ui()
        self._finished.connect(self._finish_job, Qt.ConnectionType.QueuedConnection)
        self._job_phase.connect(self._on_job_phase, Qt.ConnectionType.QueuedConnection)
        from main.qt.signals import signals
        signals.cloud_project_updated.connect(self._on_link_changed)
        self.apply_theme()
        self._update_controls()

    def _on_link_changed(self, payload):
        # Cloud Auto-Save moved the link on: later pushes and pulls use its new version.
        root = self._active_root()
        if not self._busy and not self._closed and payload.get("path") == root == self._state.get("root"):
            self._apply_state({"link": payload.get("link")})

    def _label(self, text, parent=None, *, elide=False):
        label = _ElidedLabel(parent or self) if elide else QLabel(parent or self)
        label.setText(text)
        label.setWordWrap(not elide)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setMinimumWidth(0)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        return label

    def _button(self, text, callback, parent=None):
        button = ActionButton(text, parent or self)
        button.clicked.connect(callback)
        self._job_buttons.append(button)
        return button

    def _card(self, parent):
        card = GlassCard(parent, radius=9)
        self._cards.append(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        self._content_layout.addWidget(card)
        return card, layout

    def _setup_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(5)
        self._scroll = QScrollArea(self)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget(self._scroll)
        content.setObjectName("cloud-content")
        content.setMinimumWidth(0)
        self._content_layout = QVBoxLayout(content)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(7)
        self._scroll.setWidget(content)
        self._scroll.setAutoFillBackground(False)
        self._content_viewport = self._scroll.viewport()
        self._content_viewport.setAutoFillBackground(False)
        self._content_viewport.installEventFilter(self)
        content.setAutoFillBackground(False)
        outer.addWidget(self._scroll, 1)

        self._content_layout.addStretch(1)
        self._account_card, account = self._card(content)
        self._account_card.setMaximumWidth(700)
        self._content_layout.setAlignment(self._account_card, Qt.AlignmentFlag.AlignHCenter)
        account.setContentsMargins(10, 8, 10, 8)
        account.setSpacing(6)
        heading = QHBoxLayout()
        self._account_title = self._label("Cloud" if self._this_sketch else "Cloud sketches", self._account_card)
        self._account_title.setObjectName("cloud-heading")
        heading.addWidget(self._account_title, 1)
        account.addLayout(heading)
        self._account_summary = self._label("Sign in to keep your sketches in your private cloud account.", self._account_card, elide=True)
        self._account_summary.setWordWrap(True)
        account_summary_row = QHBoxLayout()
        account_summary_row.setContentsMargins(0, 0, 0, 0)
        account_summary_row.addWidget(self._account_summary, 1)
        account.addLayout(account_summary_row)
        self._loading = QWidget(self._account_card)
        self._loading.setObjectName("cloud-loading")
        self._loading.setAccessibleName("Cloud account loading")
        loading = QVBoxLayout(self._loading)
        loading.setContentsMargins(0, 6, 0, 6)
        loading.setSpacing(6)
        self._loading_trace = _PhaseTrace(self._loading, steps=3)
        loading.addWidget(self._loading_trace)
        self._loading_title = self._label("", self._loading)
        self._loading_title.setObjectName("cloud-heading")
        loading.addWidget(self._loading_title)
        self._loading_detail = self._label("", self._loading)
        loading.addWidget(self._loading_detail)
        self._loading_elapsed = self._label("", self._loading)
        self._loading_elapsed.setObjectName("cloud-secondary")
        self._loading_elapsed.hide()
        loading.addWidget(self._loading_elapsed)
        self._loading.hide()
        account.addWidget(self._loading)
        self._loading_kind = ""
        self._loading_started = 0.0
        self._loading_clock = QTimer(self)
        self._loading_clock.setInterval(1000)
        self._loading_clock.timeout.connect(self._tick_loading)
        self._auth_pages = QWidget(self._account_card)
        auth_pages_layout = QVBoxLayout(self._auth_pages)
        auth_pages_layout.setContentsMargins(0, 0, 0, 0)
        self._login_fields = QWidget(self._auth_pages)
        login = QVBoxLayout(self._login_fields)
        login.setContentsMargins(0, 0, 0, 0)
        login.setSpacing(5)
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(5)
        form.setHorizontalSpacing(9)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._forms.append(form)
        self._email = QLineEdit(self._login_fields)
        self._email.setPlaceholderText("Email address")
        self._email.setAccessibleName("Cloud account email")
        self._password = QLineEdit(self._login_fields)
        self._password.setPlaceholderText("Password")
        self._password.setEchoMode(QLineEdit.EchoMode.Password)
        self._password.setAccessibleName("Cloud account password")
        self._password.returnPressed.connect(self._sign_in)
        add_password_toggle(self._password)
        form.addRow("Email", self._email)
        form.addRow("Password", self._password)
        login.addLayout(form)
        forgot_row = QHBoxLayout()
        forgot_row.setContentsMargins(0, 0, 0, 0)
        forgot_row.addStretch(1)
        self._forgot_btn = self._button("Forgot password?", self._forgot_password, self._login_fields)
        forgot_row.addWidget(self._forgot_btn)
        login.addLayout(forgot_row)
        self._save_login = QCheckBox("Save credentials", self._account_card)
        self._save_login.setToolTip("Store your login encrypted in your operating system's credential vault")
        self._remember = QCheckBox("Remember me", self._account_card)
        self._remember.setToolTip("Restore your encrypted sign-in session on your next launch")
        self._sign_in_btn = self._button("Sign in", self._sign_in, self._login_fields)
        self._sign_in_btn.setProperty("cloudPrimary", True)
        self._create_btn = self._button("Create account", self._show_create_account, self._login_fields)
        auth_pages_layout.addWidget(self._login_fields)

        self._register_fields = QWidget(self._auth_pages)
        register = QVBoxLayout(self._register_fields)
        register.setContentsMargins(0, 0, 0, 0)
        register.setSpacing(5)
        register_heading = self._label("Create your cloud account", self._register_fields)
        register_heading.setObjectName("cloud-heading")
        register.addWidget(register_heading)
        register_form = QFormLayout()
        register_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        register_form.setContentsMargins(0, 0, 0, 0)
        register_form.setVerticalSpacing(5)
        self._forms.append(register_form)
        self._register_email = QLineEdit(self._register_fields)
        self._register_email.setPlaceholderText("Email address")
        self._register_email.setAccessibleName("New cloud account email")
        self._register_password = QLineEdit(self._register_fields)
        self._register_password.setPlaceholderText("At least 6 characters")
        self._register_password.setEchoMode(QLineEdit.EchoMode.Password)
        self._register_password.setAccessibleName("New cloud account password")
        self._register_password.returnPressed.connect(self._create_account)
        add_password_toggle(self._register_password)
        self._register_confirm = QLineEdit(self._register_fields)
        self._register_confirm.setPlaceholderText("Enter password again")
        self._register_confirm.setEchoMode(QLineEdit.EchoMode.Password)
        self._register_confirm.setAccessibleName("Confirm new cloud account password")
        self._register_confirm.returnPressed.connect(self._create_account)
        add_password_toggle(self._register_confirm)
        register_form.addRow("Email", self._register_email)
        register_form.addRow("Password", self._register_password)
        register_form.addRow("Confirm", self._register_confirm)
        register.addLayout(register_form)
        self._register_btn = self._button("Create account", self._create_account, self._register_fields)
        self._register_btn.setProperty("cloudPrimary", True)
        self._back_to_sign_in = self._button("Back to sign in", self._show_sign_in, self._register_fields)
        auth_pages_layout.addWidget(self._register_fields)
        self._register_fields.hide()
        account.addWidget(self._auth_pages)
        self._auth_options = QWidget(self._account_card)
        auth_options = QHBoxLayout(self._auth_options)
        auth_options.setContentsMargins(0, 0, 0, 0)
        auth_options.addWidget(self._save_login)
        auth_options.addWidget(self._remember)
        auth_options.addStretch(1)
        account.addWidget(self._auth_options)
        self._auth_action_pages = QWidget(self._account_card)
        auth_actions_layout = QVBoxLayout(self._auth_action_pages)
        auth_actions_layout.setContentsMargins(0, 0, 0, 0)
        self._login_action_page = QWidget(self._auth_action_pages)
        self._sign_in_btn.setParent(self._login_action_page)
        self._create_btn.setParent(self._login_action_page)
        login_actions = QHBoxLayout(self._login_action_page)
        login_actions.setContentsMargins(0, 0, 0, 0)
        login_actions.addWidget(self._sign_in_btn)
        login_actions.addWidget(self._create_btn)
        auth_actions_layout.addWidget(self._login_action_page)
        self._register_action_page = QWidget(self._auth_action_pages)
        self._register_btn.setParent(self._register_action_page)
        self._back_to_sign_in.setParent(self._register_action_page)
        register_actions = QHBoxLayout(self._register_action_page)
        register_actions.setContentsMargins(0, 0, 0, 0)
        register_actions.addWidget(self._register_btn)
        register_actions.addWidget(self._back_to_sign_in)
        auth_actions_layout.addWidget(self._register_action_page)
        self._register_action_page.hide()
        account.addWidget(self._auth_action_pages)
        self._signed_in_actions = QWidget(self._account_card)
        self._signed_in_actions.hide()
        account_actions = QHBoxLayout(self._signed_in_actions)
        account_actions.setContentsMargins(0, 0, 0, 0)
        self._account_button = self._button("Account", lambda: None, self._signed_in_actions)
        self._account_menu = GlassMenu(self._account_button)
        self._sign_out_action = self._account_menu.addAction("Sign out", self._sign_out)
        self._forget_action = self._account_menu.addAction("Sign out and forget saved login", self._forget_login)
        self._account_menu.addSeparator()
        self._change_password_action = self._account_menu.addAction("Change password…", self._change_password)
        self._delete_account_action = self._account_menu.addAction("Delete account…", self._delete_account)
        self._account_button.setMenu(self._account_menu)
        account_actions.addWidget(self._account_button)
        account_summary_row.addWidget(self._signed_in_actions)
        self._security = self._label("Saved logins use your device's credential vault. Connection values are never displayed; cloud traffic uses HTTPS.", self._account_card)
        self._security.setObjectName("cloud-secondary")
        account.addWidget(self._security)
        self._forget_btn = self._button("Forget saved login", self._forget_login, self._account_card)
        self._forget_btn.hide()
        account.addWidget(self._forget_btn)
        self._auth_screen = 0

        self._management = QWidget(content)
        self._management.setMaximumWidth(700)
        management = QVBoxLayout(self._management)
        management.setContentsMargins(0, 0, 0, 0)
        management.setSpacing(7)
        self._content_layout.addWidget(self._management, 0, Qt.AlignmentFlag.AlignHCenter)
        self._management.hide()

        self._sketches_card = sketches_card = GlassCard(self._management, radius=9)
        self._cards.append(sketches_card)
        sketches = QVBoxLayout(sketches_card)
        sketches.setContentsMargins(10, 8, 10, 8)
        sketches.setSpacing(6)
        management.addWidget(sketches_card, 1)
        self._sketch_header = QWidget(sketches_card)
        self._sketch_header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        sketch_heading = QHBoxLayout(self._sketch_header)
        sketch_heading.setContentsMargins(0, 0, 0, 0)
        self._sketch_title = self._label("Your sketches", self._sketch_header)
        sketch_heading.addWidget(self._sketch_title, 1)
        self._refresh_btn = self._button("Refresh", self._refresh, self._sketch_header)
        sketch_heading.addWidget(self._refresh_btn)
        self._sketch_actions = self._button("Actions", lambda: None, self._sketch_header)
        self._sketch_actions.setAccessibleName("Selected cloud sketch actions")
        self._sketch_menu = GlassMenu(self._sketch_actions)
        self._share_sketch_action = self._sketch_menu.addAction("Share sketch…", self._share_sketch)
        self._rename_sketch_action = self._sketch_menu.addAction("Rename sketch…", self._rename_sketch)
        self._delete_sketch_action = self._sketch_menu.addAction("Delete sketch…", self._delete_sketch)
        self._sketch_actions.setMenu(self._sketch_menu)
        sketch_heading.addWidget(self._sketch_actions)
        sketches.addWidget(self._sketch_header)
        self._sketches = QListWidget(sketches_card)
        tips_only_when_cut(self._sketches)
        self._sketches.setAccessibleName("Cloud sketch list")
        self._sketches.setMinimumHeight(105)
        # The explicit reading minimum owns the short-window budget; QListWidget's
        # default 192px hint must not force the outer account view to scroll.
        self._sketches.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self._sketches.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._sketches.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._sketches.setItemDelegate(SketchRowDelegate(self._sketches))
        self._sketches.itemSelectionChanged.connect(self._selection_changed)
        self._sketches.itemDoubleClicked.connect(lambda *_: self._open_cloud())
        sketches.addWidget(self._sketches, 1)
        self._empty = self._label("Sign in to see your sketches. Upload a local sketch to start.", sketches_card)
        sketches.addWidget(self._empty)
        self._linked_section = QWidget(sketches_card)
        linked_layout = QVBoxLayout(self._linked_section)
        linked_layout.setContentsMargins(0, 0, 0, 0)
        linked_layout.setSpacing(6)
        self._linked = self._label("", self._linked_section, elide=True)
        linked_layout.addWidget(self._linked)
        self._linked_actions = QWidget(self._linked_section)
        linked_actions = QHBoxLayout(self._linked_actions)
        linked_actions.setContentsMargins(0, 0, 0, 0)
        linked_actions.setSpacing(6)
        self._push_btn = self._button("Push changes", self._push_current, self._linked_actions)
        self._pull_btn = self._button("Pull latest", self._pull_current, self._linked_actions)
        self._history_btn = self._button("Versions", self._load_history, self._linked_actions)
        self._share_btn = self._button("Share", self._share_linked, self._linked_actions)
        for button in (self._push_btn, self._pull_btn, self._history_btn, self._share_btn):
            linked_actions.addWidget(button, 1)
        linked_layout.addWidget(self._linked_actions)
        sketches.addWidget(self._linked_section)
        self._history_box = QWidget(sketches_card)
        history_row = QHBoxLayout(self._history_box)
        history_row.setContentsMargins(0, 0, 0, 0)
        self._revisions = QComboBox(self._history_box)
        self._revisions.setMinimumWidth(0)
        self._revisions.setAccessibleName("Cloud revision to restore")
        history_row.addWidget(self._revisions, 1)
        self._restore_btn = self._button("Restore version", self._restore_revision, self._history_box)
        history_row.addWidget(self._restore_btn)
        sketches.addWidget(self._history_box)
        self._history_box.hide()

        # Upload selections stay out of the main view until Upload local is chosen.
        self._local_path = QLineEdit(self._management)
        self._local_path.setReadOnly(True)
        self._local_path.setMinimumWidth(0)
        self._local_path.setPlaceholderText("Choose a sketch folder")
        self._local_path.setAccessibleName("Local sketch folder to upload")
        self._local_path.setText(self._active_root())
        self._local_path.hide()
        self._name = QLineEdit(self._management)
        self._name.hide()

        self._content_layout.addStretch(1)

        self._sync_actions = QWidget(self)
        self._sync_actions.hide()
        footer = QVBoxLayout(self._sync_actions)
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(6)
        linked_layout.removeWidget(self._linked_actions)
        self._linked_actions.setParent(self._sync_actions)
        footer.addWidget(self._linked_actions)
        primary_actions = QHBoxLayout()
        primary_actions.setContentsMargins(0, 0, 0, 0)
        primary_actions.setSpacing(6)
        self._upload_btn = self._button("Upload local", self._show_upload)
        self._open_btn = self._button("Open sketch", self._open_cloud)
        self._open_btn.setProperty("cloudPrimary", True)
        self._open_btn.setAccessibleName("Open cloud sketch in another window")
        self._upload_btn.setToolTip("Save this sketch to your cloud account" if self._this_sketch else
                                    "Choose a local sketch to upload to your account")
        self._upload_btn.setAccessibleName("Upload local sketch to cloud")
        primary_actions.addWidget(self._upload_btn, 1)
        primary_actions.addWidget(self._open_btn, 1)
        footer.addLayout(primary_actions)
        self._sync_actions.setMaximumWidth(700)
        if self._this_sketch:
            for widget in (self._sketch_header, self._sketches, self._open_btn):
                widget.hide()
            sketches.addStretch(1)
        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 0, 0, 0)
        footer_row.setSpacing(0)
        footer_row.addStretch()
        footer_row.addWidget(self._sync_actions, 1)
        footer_row.addStretch()
        outer.addLayout(footer_row)
        self._status = self._label("Sign in to manage cloud sketches.", elide=True)
        self._status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._status.setAccessibleName("Cloud operation status")
        self._status.setMaximumWidth(700)
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(0)
        status_row.addStretch()
        status_row.addWidget(self._status, 1)
        status_row.addStretch()
        outer.addLayout(status_row)
        for field in self.findChildren(QLineEdit):
            field.setMinimumWidth(0)
            field.installEventFilter(self)

    def eventFilter(self, watched, event):
        if self._closed:
            return super().eventFilter(watched, event)
        if watched is self._content_viewport and event.type() == QEvent.Type.Resize:
            # Native scrollbar/screen changes can resize only the viewport.
            # Fixed card widths must follow that final reading area too.
            self._content_fit_timer.start(0)
        elif event.type() == QEvent.Type.FocusIn:
            self._scroll.ensureWidgetVisible(watched, 8, 12)
        return super().eventFilter(watched, event)

    @property
    def _plural(self):
        return self._noun + ("es" if self._noun.endswith("sketch") else "s")

    def _active_root(self):
        return str(getattr(self._backend, "sketch_dir_path", None) or "")

    def _backend_busy(self):
        backend = self._backend
        return bool(backend and (getattr(backend, "is_busy", False)
                    or getattr(backend, "active_operation", None) is not None
                    or getattr(backend, "_current_op_phase", None) is not None
                    or (getattr(backend, "_cloud_project_operation", None)
                        and getattr(backend, "_cloud_project_operation") != self._project_token)))

    def _can_change_project(self):
        if self._backend_busy():
            self._status.setText("Wait for the current project action to finish before synchronizing.")
            return False
        manager = getattr(self._backend, "ai_review_manager", None)
        if manager and manager.has_any_pending_ai_edits():
            self._status.setText("Accept or reject pending AI changes before synchronizing this sketch.")
            return False
        return not self._closed

    def showEvent(self, event):
        super().showEvent(event)
        if not self._initialized and not self._closed:
            self._initialize()

    def _initialize(self):
        def initialize():
            if self._service.configured and not self._service.is_authenticated:
                self._service.restore_session()
        if self._request("initialize", "Checking cloud service…", initialize,
                         include_saved=True, include_connectivity=True):
            self._initialized = True

    def _snapshot(self, root, *, load_sketches=True, include_saved=False, include_connectivity=False,
                  progress=None):
        service = self._service
        load_sketches = load_sketches and not self._sign_in_only
        state = {"configured": service.configured, "authenticated": service.is_authenticated,
                 "account": service.account_info, "secure": service.secure_storage_status,
                 "root": root, "link": read_project_link(root) if root else None}
        state["configuration_error"] = (getattr(service, "configuration_error", "")
                                        if not state["configured"] else "")
        if include_connectivity:
            if progress:
                progress(1)
            state["connectivity"] = bool(service.check_connection())
        if load_sketches and state["authenticated"] and progress:
            progress(2)
        if load_sketches or not state["authenticated"]:
            state["sketches"] = (self._cloud_rows() if not self._this_sketch else
                                 [service.sketch(state["link"]["sketch_id"])] if self._own_link(state) else []
                                 ) if state["authenticated"] else []
        if include_saved:
            state["saved_login"] = service.saved_login()
        return state

    def _cloud_rows(self):
        return self._service.list_sketches()

    def _shown_rows(self, rows):
        """The rows of the account that the list shows."""
        return rows

    @staticmethod
    def _own_link(state):
        """The open sketch's cloud link, when it belongs to the signed-in account."""
        link = state.get("link")
        return link if link and link.get("uid") == state.get("account", {}).get("uid") else None

    def _request(self, kind, message, operation, *, project_io=False, include_saved=False,
                 include_connectivity=False, redactions=()):
        if self._closed or self._busy or self._waiting_for_save:
            return False
        authenticated_kinds = {"upload", "open", "push", "pull", "restore", "history", "rename_sketch", "delete_sketch"}
        if kind in authenticated_kinds | {"refresh"} \
                and not self._state.get("authenticated"):
            self._status.setText("Sign in to manage cloud sketches.")
            return False
        if project_io and not self._can_change_project():
            return False
        if not _CLOUD_UI_GATE.acquire(blocking=False):
            self._status.setText("Another cloud operation is running. Try again when it finishes.")
            return False
        self._busy = True
        self._generation += 1
        generation, root = self._generation, self._active_root()
        account_uid = self._state.get("account", {}).get("uid") if kind in authenticated_kinds else None
        token = object() if project_io and self._backend else None
        self._project_token = token
        if token:
            self._backend._cloud_project_operation = token
            self._hold_editor()
            self._emit_project_phase(True)
        self._status.setText(message)
        if kind in self._LOADING_STEPS:
            self._show_loading(kind)
        self._update_controls()
        def phase(step):
            try:
                self._job_phase.emit(generation, step)
            except RuntimeError:
                pass  # The panel closed; its loader has nothing left to show.

        def run():
            result = {"kind": kind, "value": None, "state": {}, "error": "", "refresh_error": ""}
            def safe_message(exc):
                message = str(exc) or "The cloud operation could not complete. Try again."
                for secret in redactions:
                    if secret:
                        message = message.replace(secret, "[hidden]")
                return message[:1500]
            try:
                if account_uid and self._service.account_info.get("uid") != account_uid:
                    raise ValueError("The cloud account changed. Refresh before managing sketches.")
                result["value"] = operation()
            except Exception as exc:
                result["error"] = safe_message(exc)
                if isinstance(exc, CloudNameConflict):
                    result["upload_conflict"] = {"root": exc.root, "name": exc.name, "matches": exc.matches}
                if isinstance(exc, CloudLocalConflict):
                    result["local_conflict"] = {"root": exc.root, "name": exc.name, "sketch_id": exc.sketch_id,
                                                "local_state": exc.local_state, "revision": exc.revision}
                if isinstance(exc, CloudLocalCopy):
                    result["local_copy"] = {"root": exc.root, "name": exc.name, "sketch_id": exc.sketch_id,
                                            "edited": exc.edited, "moved": exc.moved}
                if getattr(exc, "local_sources_changed", False) and str(getattr(exc, "project_root", root)) == str(root):
                    result["sources_changed"] = True
                    result["value"] = root
            try:
                result["state"] = self._snapshot(root, include_saved=include_saved,
                                                  include_connectivity=include_connectivity, progress=phase)
            except Exception as exc:
                result["refresh_error"] = safe_message(exc)
                try:
                    result["state"] = self._snapshot(root, load_sketches=False,
                        include_saved=include_saved, include_connectivity=include_connectivity)
                except Exception:
                    pass
            try:
                self._finished.emit(generation, result)
            except RuntimeError:
                if token and getattr(self._backend, "_cloud_project_operation", None) is token:
                    self._backend._cloud_project_operation = False
                _CLOUD_UI_GATE.release()
        try:
            threading.Thread(target=run, daemon=True, name="MCU_CloudSketch").start()
        except Exception:
            if token:
                self._backend._cloud_project_operation = False
                self._release_editor()
                self._emit_project_phase(False)
            _CLOUD_UI_GATE.release()
            self._busy = False
            self._status.setText("The cloud worker could not start. Try again.")
            self._update_controls()
            return False
        return True

    def _finish_job(self, generation, result):
        if self._closed or generation != self._generation:
            self._complete_job()
            return
        if hasattr(self, "_hide_loading") and callable(self._hide_loading):
            self._hide_loading()
        self._apply_state(result.get("state", {}))
        kind, value = result["kind"], result.get("value")
        if result.get("local_conflict"):
            self._complete_job()
            self._resolve_local_conflict(result["local_conflict"])
            return
        if result.get("local_copy"):
            self._complete_job()
            self._resolve_local_copy(result["local_copy"])
            return
        if result.get("upload_conflict"):
            self._complete_job()
            self._resolve_upload_conflict(result["upload_conflict"])
            return
        if result.get("error") and result.get("sources_changed"):
            self._reload_current(result)
            return
        if result.get("error"):
            self._status.setText(result["error"])
        elif kind == "open":
            if self._backend_busy():
                self._status.setText("Cloud sketch downloaded. Wait for the current action before opening it.")
            else:
                try:
                    response = self._open_sketch(value) if self._backend else {"success": False}
                    if response.get("rename_to") and self._backend:
                        from main.qt.project_dialog import confirm_arduino_folder_rename
                        if confirm_arduino_folder_rename(self, Path(value), response):
                            value = self._backend.rename_arduino_sketch_folder(str(value), response["rename_to"])
                            response = self._open_sketch(value)
                    if response.get("success"):
                        self._status.setText(f"Cloud {self._noun} opened.")
                        self._complete_job()
                        self.cloud_opened.emit(str(value))
                        return
                    else:
                        self._status.setText(response.get("error", "The cloud sketch window could not open."))
                except Exception as error:
                    self._status.setText(f"The cloud sketch window could not open. {error}")
        elif kind in {"pull", "restore"}:
            self._reload_current(result)
            return
        elif kind == "history":
            self._revisions.clear()
            for row in (value or [])[:20]:
                # Seconds tell apart two saves in one minute.
                when = self._display_time(row.get("created_at"), seconds=True)
                self._revisions.addItem(when or "Unknown time", row["revision"])
            self._history_box.setVisible(bool(self._revisions.count()))
            self._scroll.ensureWidgetVisible(self._history_box, 8, 12)
            self._status.setText("Choose a version to restore.")
        elif kind == "upload":
            self._status.setText(f"Uploaded {(value or {}).get('name', f'local {self._noun}')}.")
        elif kind == "rename_sketch":
            self._status.setText(f"Cloud {self._noun} renamed to {(value or {}).get('name', '')}.")
        elif kind == "delete_sketch":
            self._status.setText(f"Cloud {self._noun} deleted. Local {self._noun} files are kept.")
        elif kind == "push":
            when = self._display_time((value or {}).get("updated_at"))
            self._status.setText(f"Cloud {self._noun} updated {when}." if when else f"Cloud {self._noun} updated.")
            refresh_link = getattr(self._backend, "refresh_cloud_project_link", None)
            if callable(refresh_link):
                refresh_link()
        elif kind in {"sign_in", "create"}:
            for field in (self._password, self._register_password, self._register_confirm):
                field.clear()
                hide_password(field)
            warning = (value or {}).get("storage_warning") if isinstance(value, dict) else ""
            if warning:
                self._save_login.setChecked(False)
                self._remember.setChecked(False)
            self._status.setText(warning or "Signed in. Cloud sketches are ready.")
        elif kind == "reset_password":
            self._status.setText("If an account uses this address, a password reset email is on its way. "
                                 "Follow its link, then sign in with the new password.")
        elif kind == "change_password":
            self._status.setText("Password changed. Use the new password the next time you sign in.")
        elif kind in {"sign_out", "forget", "delete"}:
            self._password.clear()
            hide_password(self._password)
            if kind == "forget":
                self._save_login.setChecked(False)
            self._history_box.hide()
            self._status.setText("Account and cloud sketches deleted." if kind == "delete" else
                                 "Signed out and saved login removed." if kind == "forget" else "Signed out.")
        elif kind == "initialize":
            self._status.setText((("Connected to your cloud account." if self._this_sketch else f"Select a {self._noun} to open.")
                                  if self._state.get("authenticated") else
                                  "Sign in to access your cloud sketches.") if result.get("state", {}).get("connectivity")
                                 else "Cloud service is unreachable. Please check your internet connection.")
        else:
            self._status.setText(f"Cloud {self._plural} are ready." if self._state.get("authenticated") else
                                 "Sign in to open or upload cloud sketches." if self._state.get("configured") else
                                 "The built-in cloud connection is unavailable.")
        if result.get("refresh_error") and not result.get("error"):
            self._status.setText("Cloud refresh failed: " + result["refresh_error"])
        if (self._state.get("configuration_error") and not self._state.get("authenticated")
                and not result.get("error")):
            self._status.setText(self._state["configuration_error"])
        self._complete_job()
        if kind in {"initialize", "sign_in", "create"} and not result.get("error") \
                and self._state.get("authenticated"):
            self.signed_in.emit()
        if kind == "upload" and not result.get("error"):
            self._offer_cloud_copy(value or {})

    def _offer_cloud_copy(self, row):
        """The uploaded folder stays local: only its downloaded cloud copy can push and pull."""
        if not row.get("id"):
            return
        prompt = QMessageBox(QMessageBox.Icon.Question, "Work on the cloud copy?",
                             f"“{row.get('name', 'This sketch')}” is saved in your cloud.\n\n"
                             "Download that copy and work on it from now on? Only the downloaded copy can push and "
                             "pull its changes, or push them by itself with Cloud Auto-Save in Settings. "
                             f"Your local {self._noun} stays as it is.",
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setDefaultButton(QMessageBox.StandardButton.Yes)
        accepted = prompt.exec() == QMessageBox.StandardButton.Yes
        prompt.deleteLater()
        if accepted and not self._closed:
            self._uploaded = (self._local_path.text(), row["id"])
            self._open_cloud(row)

    def _open_sketch(self, path):
        """Open a downloaded cloud copy: in this window when it takes over the sketch just uploaded from it
        (already saved for the upload), else in a window of its own."""
        backend, (folder, sketch_id) = self._backend, self._uploaded
        workspace = self._ancestor_with("project_session_warning")
        link = read_project_link(path) if workspace and sketch_id else None
        if (not link or link["sketch_id"] != sketch_id or folder != self._active_root()
                or getattr(backend, "is_ghost_sketch", False) is True):
            return backend.open_project_window(str(path))
        warning = workspace.project_session_warning()
        from main.qt.session_confirmation import confirm_session_end
        if warning and not confirm_session_end(self, "Open the cloud copy?", warning, "End Sessions and Open"):
            return {"success": False, "error": "Your local sketch stays open. The cloud copy is in Project > Cloud."}
        return backend.open_project(str(path))

    def _complete_job(self, *, restart_autosave=True):
        token = self._project_token
        if token and getattr(self._backend, "_cloud_project_operation", None) is token:
            self._backend._cloud_project_operation = False
            self._emit_project_phase(False)
        self._project_token = None
        _CLOUD_UI_GATE.release()
        self._busy = False
        self._release_editor(restart_autosave=restart_autosave)
        if not self._closed:
            if self._loading_kind:
                if hasattr(self, "_hide_loading") and callable(self._hide_loading):
                    self._hide_loading()
                self._apply_state({})
            self._update_controls()

    def _ancestor_with(self, name):
        ancestor = self.parentWidget()
        while ancestor is not None and getattr(ancestor, name, None) is None:
            ancestor = ancestor.parentWidget()
        return ancestor

    def _pull_handler(self):
        return getattr(self._ancestor_with("_on_cloud_project_pulled"), "_on_cloud_project_pulled", None)

    def _reload_current(self, result):
        """Show the restored files in the editor, then release the project. Always ends in ``success``."""
        self._status.setText("Cloud sources restored. Reloading editor buffers…")
        finished = False
        def success():
            nonlocal finished
            if finished:
                return
            finished = True
            self._status.setText((result.get("error") or "Cloud sources restored. A recovery copy of the previous source files was kept.")
                + (" Cloud refresh failed; check your connection." if result.get("refresh_error") else ""))
            self.project_pulled.emit(str(result["value"]))
            self._complete_job(restart_autosave=False)
        def failure():
            # The open page did not take the restored files. A fresh page reads them from disk, so neither
            # old text nor this window's lock can outlive the pull.
            editor = self._editor()
            if editor is not None and not finished:
                editor.reload_from_disk()
            success()
        handler = self._pull_handler()
        try:
            if handler:
                handler(str(result["value"]), callback=success, failure_callback=failure)
            elif self._editor() is not None:
                self._editor().reload_cloud_snapshot(callback=success, failure_callback=failure)
            else:
                success()
        except Exception:
            failure()

    def _editor(self):
        return getattr(self._ancestor_with("_editor_panel"), "_editor_panel", None)

    def _hold_editor(self):
        editor = self._editor()
        if editor is None:
            return
        timer = getattr(editor, "_autosave_timer", None)
        remaining = timer.remainingTime() if timer and timer.isActive() else -1
        enabled = editor.isEnabled()
        autosave = getattr(editor, "_autosave_enabled", False)
        self._held_editors.append((editor, enabled, autosave, remaining))
        if timer:
            timer.stop()
        editor._autosave_enabled = False
        editor.setEnabled(False)

    def _release_editor(self, *, restart_autosave=True):
        for editor, enabled, autosave, remaining in self._held_editors:
            try:
                editor.setEnabled(enabled)
                editor._autosave_enabled = autosave
                if restart_autosave and autosave and remaining >= 0:
                    editor._autosave_timer.start(max(1, remaining))
            except RuntimeError:
                pass
        self._held_editors.clear()

    def _emit_project_phase(self, busy):
        emit = getattr(self._backend, "emit", None)
        if callable(emit):
            emit("operation:phase", {"phase": "cloud_sync" if busy else "idle",
                 "op": "cloud_sync" if busy else "", "is_busy": busy, "can_stop": False})

    @staticmethod
    def _display_time(value, seconds=False):
        try:
            return datetime.fromtimestamp(float(value) / 1000).strftime("%b %d, %Y %H:%M" + (":%S" if seconds else ""))
        except (ValueError, OSError, TypeError):
            return ""

    def _apply_state(self, state):
        self._state.update({key: value for key, value in state.items()
                            if key not in {"saved_login", "configuration"}})
        authenticated = self._state.get("authenticated", False)
        self._auth_pages.setVisible(not authenticated)
        self._auth_action_pages.setVisible(not authenticated)
        self._auth_options.setVisible(not authenticated)
        self._security.setVisible(not authenticated)
        self._management.setVisible(authenticated)
        self._sync_actions.setVisible(authenticated)
        self._signed_in_actions.setVisible(authenticated)
        email = self._state.get("account", {}).get("email", "")
        self._account_summary.setWordWrap(not authenticated)
        self._account_summary.setText(email if authenticated else
                                      "Sign in to access your private cloud sketches.")
        secure, detail = self._state.get("secure", (False, "Credential storage is unavailable."))
        self._save_login.setEnabled(secure)
        self._remember.setEnabled(secure)
        self._security.setText("Login encryption: " + detail)
        if not secure:
            self._save_login.setChecked(False)
            self._remember.setChecked(False)
        if "saved_login" in state:
            saved = state["saved_login"]
            self._saved_login_exists = bool(saved)
            if saved:
                self._email.setText(saved.get("email", "") or email)
                self._password.setText(saved.get("password", ""))
                self._register_email.setText(saved.get("email", ""))
                self._save_login.setChecked(secure)
                self._remember.setChecked(bool(self._state.get("account", {}).get("remember_me")) and secure)
            elif email and not self._email.text().strip():
                # With nothing saved, keep what the person typed: a sign-in that
                # failed or never went through must not wipe the form.
                self._email.setText(email)
            self._forget_btn.setVisible(bool(saved) and secure and not authenticated)
        if authenticated:
            self._set_auth_screen(0)
        self._content_layout.setStretch(0, 0 if authenticated else 1)
        self._content_layout.setStretch(self._content_layout.indexOf(self._management), 1 if authenticated else 0)
        self._content_layout.setStretch(self._content_layout.count() - 1, 0 if authenticated else 1)
        storage_warning = self._state.get("account", {}).get("storage_warning", "")
        if storage_warning and not self._state.get("secure", (False, ""))[0]:
            self._security.setText("Login encryption: " + storage_warning)
        if "sketches" in state:
            selected = self._selected_sketch().get("id")
            self._sketches.clear()
            target = None
            for row in self._shown_rows(state["sketches"])[:100]:
                name = row.get("name", "Cloud sketch")
                updated = self._display_time(row.get("updated_at"))
                detail = f"Updated {updated} · {row.get('file_count', 0)} files"
                # Sketches saved before edit times were recorded show none until their next edit.
                edited = self._display_time(row.get("edited_at")) if row.get("edited_at") else ""
                if edited and edited != updated:
                    detail += f" · Edited {edited}"
                item = QListWidgetItem(f"{name}\n{detail}")
                item.setData(Qt.ItemDataRole.UserRole, row)
                if tag := row.get("language"):
                    item.setData(SKETCH_LANGUAGE_ROLE, tag)
                    item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{name} ({tag}), {detail}")
                item.setIcon(icon("cloud", self._palette["CYAN"]))
                item.setToolTip(f"{name}\nUpdated {self._display_time(row.get('updated_at'))}"
                                + (f"\nEdited {edited}" if edited else ""))
                self._sketches.addItem(item)
                if row.get("id") == selected:
                    target = item
            self._sketches.setCurrentItem(target)  # nothing is chosen until the person chooses it
            self._empty.setVisible(not self._sketches.count() and not self._this_sketch)
            self._empty.setText(f"No cloud {self._plural} yet. Upload a local {self._noun} to begin." if authenticated else "Sign in to see your sketches.")
        link = self._state.get("link")
        if self._own_link(self._state):
            metadata = next((row for row in self._state.get("sketches", [])
                             if row.get("id") == link.get("sketch_id")), {})
            name = metadata.get("name") or link.get("name") or "Current cloud sketch"
            # The cloud copy's time when this computer holds that copy; the list may not have loaded yet.
            updated = self._display_time(metadata.get("updated_at")) if metadata.get("revision") == link["revision"] else ""
            detail = (f"Updated {updated}" if updated else "A newer copy is in the cloud: Pull gets it"
                      if metadata.get("revision", 0) > link["revision"] else "")
            self._linked.setText(f"Open {self._noun}: {name}" + (f"\n{detail}" if detail else ""))
        elif link:
            self._linked.setText(f"This {self._noun} is linked to another cloud account.\n"
                                 "Sign in with that account to push or pull it.")
        else:
            self._linked.setText((f"This is a local {self._noun}." if self._active_root() else "Nothing is here yet.")
                                 + f"\nUpload {'it' if self._active_root() else f'this {self._noun}'} to save it in your cloud.")
        self._update_controls()
        self._fit_centered_content()

    # ── Loading ─────────────────────────────────────────────────────────────

    def _show_loading(self, kind):
        import time
        title, steps = self._LOADING_STEPS[kind]
        self._loading_kind = kind
        self._loading_started = time.monotonic()
        self._loading_title.setText(title)
        self._loading_detail.setText(steps[0])
        self._loading_trace.set_phase(0)
        self._loading_elapsed.hide()
        # The form stays as typed; it only steps aside so nobody edits it mid-sign-in.
        for widget in (self._auth_pages, self._auth_action_pages, self._auth_options,
                       self._security, self._forget_btn):
            widget.hide()
        self._loading.show()
        self._loading_clock.start()

    def _hide_loading(self):
        self._loading_kind = ""
        self._loading_clock.stop()
        self._loading.hide()

    def _on_job_phase(self, generation, step):
        if generation != self._generation or not self._loading_kind:
            return
        _title, steps = self._LOADING_STEPS[self._loading_kind]
        step = max(0, min(len(steps) - 1, int(step)))
        self._loading_trace.set_phase(step)
        self._loading_detail.setText(steps[step])

    def _tick_loading(self):
        import time
        if not self._loading_kind:
            self._loading_clock.stop()
            return
        seconds = int(time.monotonic() - self._loading_started)
        if seconds >= self.LOADING_ELAPSED_AFTER_SECONDS:
            self._loading_elapsed.setText(f"Still working… {seconds} s")
            self._loading_elapsed.show()

    def _selected_sketch(self):
        # Not the current row: Qt gives a list that takes the keyboard a current row, without choosing it.
        item = next(iter(self._sketches.selectedItems()), None)
        return item.data(Qt.ItemDataRole.UserRole) if item else {}

    def _selection_changed(self, *_):
        self._update_controls()

    def _update_controls(self):
        idle = not (self._closed or self._busy or self._waiting_for_save)
        authenticated = self._state.get("authenticated", False)
        for button in self._job_buttons:
            button.setEnabled(idle)
        for field in (self._email, self._password, self._name):
            field.setEnabled(idle)
        for field in (self._register_email, self._register_password, self._register_confirm):
            field.setEnabled(idle)
        self._sign_in_btn.setEnabled(idle and self._state.get("configured", False))
        self._create_btn.setEnabled(self._sign_in_btn.isEnabled())
        self._forgot_btn.setEnabled(self._sign_in_btn.isEnabled())
        self._register_btn.setEnabled(idle and self._state.get("configured", False))
        self._back_to_sign_in.setEnabled(idle)
        self._open_btn.setEnabled(idle and authenticated and bool(self._selected_sketch()) and not self._backend_busy())
        self._upload_btn.setEnabled(idle and authenticated and not self._backend_busy())
        selected = bool(self._selected_sketch())
        self._sketch_actions.setEnabled(idle and authenticated and selected and not self._backend_busy())
        self._share_sketch_action.setEnabled(self._sketch_actions.isEnabled())
        self._rename_sketch_action.setEnabled(self._sketch_actions.isEnabled())
        self._delete_sketch_action.setEnabled(self._sketch_actions.isEnabled())
        link = self._state.get("link")
        # Push and Pull belong to the open project's own cloud link. They no longer also
        # wait for that sketch to appear in a freshly loaded list: one timed-out or
        # unreadable list made them vanish. The service still checks the link, account,
        # revision and ETag before any transfer, and reports a sketch that is gone.
        linked_account = bool(self._own_link(self._state))
        root = bool(self._active_root())
        self._linked_section.setVisible(authenticated and (root and linked_account or self._this_sketch))
        self._linked_actions.setVisible(authenticated and root and linked_account)
        if self._this_sketch:
            self._upload_btn.setVisible(not linked_account)
        if not linked_account:
            self._history_box.hide()
        for button in (self._push_btn, self._pull_btn, self._history_btn, self._share_btn):
            button.setEnabled(idle and authenticated and linked_account and not self._backend_busy())
        self._restore_btn.setEnabled(self._pull_btn.isEnabled() and self._revisions.count() > 0)
        secure = self._state.get("secure", (False, ""))[0]
        self._save_login.setEnabled(idle and secure)
        self._remember.setEnabled(idle and secure)
        self._forget_btn.setEnabled(idle and secure)
        self._forget_btn.setText("Forget saved login")
        self._forget_btn.setVisible(secure and self._saved_login_exists and not authenticated
                                    and not self._loading_kind)
        self._forget_btn.setEnabled(idle and secure and self._saved_login_exists)
        self._account_button.setEnabled(idle)
        self._sign_out_action.setEnabled(idle and authenticated)
        self._forget_action.setVisible(secure and self._saved_login_exists)
        self._forget_action.setEnabled(idle and authenticated and secure)
        self._delete_account_action.setEnabled(idle and authenticated)
        self._change_password_action.setEnabled(idle and authenticated)

    def _sign_in(self):
        self._authenticate(False)

    def _show_create_account(self):
        if not self._state.get("configured"):
            self._status.setText("The built-in cloud connection is unavailable.")
            return
        if not self._register_email.text().strip():
            self._register_email.setText(self._email.text().strip())
        self._register_password.clear()
        self._register_confirm.clear()
        self._set_auth_screen(1)
        self._register_email.setFocus()

    def _show_sign_in(self):
        self._set_auth_screen(0)

    def _set_auth_screen(self, index):
        self._auth_screen = 1 if index else 0
        self._login_fields.setVisible(self._auth_screen == 0)
        self._register_fields.setVisible(self._auth_screen == 1)
        self._login_action_page.setVisible(self._auth_screen == 0)
        self._register_action_page.setVisible(self._auth_screen == 1)
        self._auth_pages.updateGeometry()
        self._auth_action_pages.updateGeometry()

    def _create_account(self):
        self._authenticate(True)

    def _authenticate(self, create):
        email = (self._register_email.text() if create else self._email.text()).strip()
        password = self._register_password.text() if create else self._password.text()
        if not email or not password:
            self._status.setText("Enter your email address and password.")
            return
        if create and password != self._register_confirm.text():
            self._status.setText("The two passwords do not match.")
            self._register_confirm.setFocus()
            return
        save, remember = self._save_login.isChecked(), self._remember.isChecked()
        operation = self._service.create_account if create else self._service.sign_in
        self._request("create" if create else "sign_in", "Creating account…" if create else "Signing in…",
                      lambda: operation(email, password, save_login=save, remember_me=remember),
                      include_saved=True, redactions=(password, self._register_confirm.text()))

    def _sign_out(self):
        self._request("sign_out", "Signing out…", self._service.sign_out)

    def _forget_login(self):
        self._request("forget", "Removing saved login…", lambda: self._service.sign_out(forget_saved=True), include_saved=True)

    def _forgot_password(self):
        email = self._email.text().strip()
        if not email:
            self._status.setText("Enter your email address, then choose Forgot password.")
            self._email.setFocus()
            return
        self._request("reset_password", "Sending a password reset email…",
                      lambda: self._service.send_password_reset(email))

    def _change_password(self):
        if not self._state.get("authenticated"):
            self._status.setText("Sign in before changing your password.")
            return
        dialog = _CloudPasswordDialog(self)
        try:
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            current, new = dialog.current.text(), dialog.new.text()
        finally:
            dialog.deleteLater()
        if accepted and not self._closed:
            self._request("change_password", "Changing your password…",
                          lambda: self._service.change_password(current, new), include_saved=True,
                          redactions=(current, new))

    def _delete_account(self):
        if not self._state.get("authenticated"):
            self._status.setText("Sign in before deleting a cloud account.")
            return
        if QMessageBox.question(self, "Delete cloud account", "Permanently delete this account and all its cloud sketches? Local sketch files are kept.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        password, accepted = QInputDialog.getText(self, "Confirm account deletion", "Enter your account password:", QLineEdit.EchoMode.Password)
        if accepted and password and not self._closed:
            self._request("delete", "Deleting cloud account…", lambda: self._service.delete_account(password), redactions=(password,))


    def _refresh(self):
        if not self._state.get("authenticated"):
            self._status.setText("Sign in to manage cloud sketches.")
            return
        if not self._initialized:
            self._initialize()
        else:
            self._request("refresh", "Refreshing cloud sketches…", lambda: None, include_connectivity=True)

    def _show_upload(self):
        if not self._state.get("authenticated") or self._busy or self._waiting_for_save or self._backend_busy():
            return
        root = self._active_root()
        if self._this_sketch and getattr(self._backend, "is_ghost_sketch", False) is not True:
            self._local_path.setText(root)
            self._name.clear()
            self._upload_local()
            return
        dialog = _CloudUploadDialog("" if self._state.get("link") else root, self)  # A Ghost Sketch needs a name.
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._local_path.setText(dialog.folder.text())
            self._name.setText(dialog.name.text())
            self._upload_local()
        dialog.deleteLater()

    def _with_saved_project(self, root, callback):
        if not self._can_change_project() or self._busy or self._waiting_for_save:
            return
        current = self._active_root()
        dirty = bool(self._backend and any(getattr(self._backend, "modified_files", {}).values()))
        if Path(root) != Path(current) or not dirty:
            callback()
            return
        editor = self._editor()
        save_all = getattr(editor, "trigger_save_all", None)
        if not callable(save_all):
            self._status.setText("Save the current sketch in the editor before uploading or pushing.")
            return
        self._waiting_for_save = True
        self._status.setText("Saving editor changes before synchronizing…")
        self._update_controls()
        def saved():
            self._waiting_for_save = False
            if not self._closed and self._active_root() == current and self._can_change_project():
                callback()
            self._update_controls()
        def failed():
            self._waiting_for_save = False
            if not self._closed:
                self._status.setText("Save All failed or timed out. No cloud sources were changed.")
                self._update_controls()
        try:
            save_all(callback=saved, failure_callback=failed)
        except Exception:
            failed()

    def _rename_sketch(self):
        if self._busy or self._waiting_for_save or self._closed or self._backend_busy() or not self._state.get("authenticated"):
            return
        row = dict(self._selected_sketch())
        if not row:
            return
        dialog = _CloudSketchActionDialog(row.get("name", ""), self)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        name = dialog.name.text().strip()
        dialog.deleteLater()
        if not accepted or not name or self._backend_busy():
            return

        def rename_cloud(path=""):
            if path is not None and not self._closed:
                self._request("rename_sketch", "Renaming cloud sketch…",
                              lambda: self._service.rename_sketch(row["id"], name, row["revision"], root=path or None))

        folder = self._service.linked_folder(row["id"])
        if folder is None or folder.name == name:
            rename_cloud(str(folder or ""))
            return
        # Its local copy takes the new name first, folder and main .ino; an open sketch reopens renamed.
        workspace = self.parentWidget()
        while workspace is not None and not hasattr(workspace, "rename_sketch_project"):
            workspace = workspace.parentWidget()
        if workspace is not None:
            workspace.rename_sketch_project(str(folder), name, done=lambda path: rename_cloud(path or None),
                                            cloud=False)
        elif self._backend is not None:
            from main.qt.sketch_rename import rename_closed_sketch
            rename_cloud(rename_closed_sketch(self, self._backend, str(folder), name, cloud=False) or None)

    def _share_sketch(self):
        """Make and manage the IDs that open the selected cloud sketch."""
        self._share(dict(self._selected_sketch()))

    def _share_linked(self):
        link = self._current_link()
        if link:
            row = next((row for row in self._state.get("sketches", []) if row.get("id") == link["sketch_id"]), {})
            self._share({"id": link["sketch_id"], "name": row.get("name") or link.get("name") or f"this {self._noun}"})

    def _share(self, row):
        if row.get("id") and self._state.get("authenticated") and not (self._busy or self._waiting_for_save or self._closed):
            from main.qt.shared_sketch import ShareDialog
            dialog = ShareDialog(self._service, row, self, noun=self._noun)
            dialog.exec()
            dialog.deleteLater()

    def refresh_account(self):
        """A sign-in from another window of this one's account shows here at once, or when this view next opens."""
        self._initialized = False
        if self.isVisible() and not self._busy:
            self._initialize()

    def _delete_sketch(self):
        if self._busy or self._waiting_for_save or self._closed or self._backend_busy() or not self._state.get("authenticated"):
            return
        row = dict(self._selected_sketch())
        if not row:
            return
        prompt = QMessageBox(QMessageBox.Icon.Warning, f"Delete cloud {self._noun}",
                             f'Permanently delete “{row.get("name", "Cloud sketch")}” and its cloud version history? IDs that share it stop working. Local {self._noun} files are kept.',
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setDefaultButton(QMessageBox.StandardButton.No)
        accepted = prompt.exec() == QMessageBox.StandardButton.Yes
        prompt.deleteLater()
        if accepted and not self._backend_busy():
            self._request("delete_sketch", "Deleting cloud sketch…",
                          lambda: self._service.delete_sketch(row["id"], row["revision"]))

    def _resolve_upload_conflict(self, conflict):
        if self._closed or self._busy or self._backend_busy() or not self._state.get("authenticated"):
            return
        dialog = _CloudSketchActionDialog(conflict["name"], self, matches=conflict["matches"])
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        choice, row = dialog.choice, dialog.target.currentData()
        dialog.deleteLater()
        if not accepted:
            self._status.setText(f"Upload cancelled. Cloud {self._plural} are kept.")
            return
        options = {"duplicate": True} if choice == "copy" else {"replace_id": row["id"], "expected_revision": row["revision"]}
        self._upload_local(root=conflict["root"], name=conflict["name"], options=options)

    def _upload_local(self, *, root=None, name=None, options=None):
        if not self._state.get("authenticated"):
            self._status.setText("Sign in to upload a local sketch.")
            return
        root = root if root is not None else self._local_path.text().strip()
        name = name if name is not None else self._name.text().strip() or None
        if not root:
            self._status.setText(f"Choose a local {self._noun} folder to upload.")
            return
        def upload():
            from main.core.constants import is_application_codebase_dir
            if is_application_codebase_dir(root):
                raise ValueError("Choose a sketch folder; the MCU Flasher application cannot be uploaded as a sketch.")
            return self._service.upload_project(root, name=name, **(options or {}))
        self._with_saved_project(root, lambda: self._request("upload", f"Uploading local {self._noun}…", upload, project_io=True))

    def _open_cloud(self, row=None):
        if not self._state.get("authenticated"):
            self._status.setText("Sign in to open cloud sketches.")
            return
        row = row or self._selected_sketch()
        if not row or self._backend_busy():
            return
        sketch_id = row["id"]
        def download():
            from main.core.config import find_project_window
            working = self._working_folder(row, is_project_open=lambda path: bool(find_project_window(str(path))))
            if find_project_window(str(working)):
                return working
            if read_project_link(working):
                # This computer already holds it: never replace it without asking.
                edited, moved = self._service.local_copy_state(working, sketch_id)
                if edited or moved:
                    raise CloudLocalCopy(working, sketch_id, row.get("name") or working.name, edited, moved)
                return working
            return self._service.pull_project(sketch_id)
        self._request("open", f"Opening the cloud {self._noun}…", download)

    def _working_folder(self, row, **options):
        """Where this computer keeps its copy of a cloud sketch."""
        return self._service.working_directory(row["id"], sketch_name=row.get("name"), simulator=self._noun == "project",
                                               **options)

    def _resolve_local_conflict(self, conflict):
        if self._closed or self._busy or not self._state.get("authenticated") or not self._can_change_project():
            return
        from main.core.config import find_project_window
        if find_project_window(conflict["root"]):
            self._status.setText("A project with this name is open. Close that workspace before replacing its saved sources.")
            return
        account_uid = self._state.get("account", {}).get("uid")
        dialog = _CloudLocalReplaceDialog(conflict, self)
        choice = dialog.exec()
        dialog.deleteLater()
        if choice == _CloudLocalReplaceDialog.OPEN_LOCAL:
            self._request("open", "Opening the local sketch…", lambda: Path(conflict["root"]))
            return
        if choice != QDialog.DialogCode.Accepted:
            self._status.setText("Download cancelled. The existing local project is kept.")
            return
        if account_uid != self._state.get("account", {}).get("uid") or not self._can_change_project():
            return
        def check_target():
            if find_project_window(conflict["root"]):
                raise CloudError("The existing project was opened. Close its workspace before replacing it.")
        def replace():
            check_target()
            return self._service.pull_project(conflict["sketch_id"], destination=conflict["root"],
                replace_existing=True, expected_local_state=conflict["local_state"],
                expected_revision=conflict["revision"], publication_guard=check_target)
        self._request("open", "Replacing existing local sketch sources…", replace, project_io=True)

    def _resolve_local_copy(self, copy):
        """This computer's copy of the cloud sketch differs from Cloud: open it, or use the cloud version."""
        if self._closed or self._busy or not self._state.get("authenticated") or not self._can_change_project():
            return
        dialog = _CloudLocalReplaceDialog(copy, self)
        choice = dialog.exec()
        dialog.deleteLater()
        if choice == _CloudLocalReplaceDialog.OPEN_LOCAL:
            self._request("open", "Opening the copy on this computer…", lambda: Path(copy["root"]))
        elif choice == QDialog.DialogCode.Accepted:
            from main.core.config import find_project_window

            def replace():
                if find_project_window(copy["root"]):
                    raise CloudError("The sketch was opened. Pull the cloud version in its workspace.")
                return self._service.pull_project(copy["sketch_id"], destination=copy["root"])
            self._request("open", "Downloading the cloud version…", replace, project_io=True)
        else:
            self._status.setText("Kept the copy on this computer as it is.")

    def _current_link(self):
        root = self._active_root()
        if root != self._state.get("root") or not self._state.get("link"):
            self._status.setText("Refresh cloud status after opening a cloud-linked project.")
            return None
        return dict(self._state["link"])

    def _push_current(self):
        if not self._state.get("authenticated"):
            self._status.setText("Sign in to push cloud changes.")
            return
        link = self._current_link()
        if link:
            root = self._active_root()
            self._with_saved_project(root, lambda: self._request("push", f"Pushing saved {self._noun}…",
                lambda: self._service.push_project(root, link["sketch_id"], link["revision"]), project_io=True))

    def _pull_current(self):
        self._pull_revision(None)

    def _restore_revision(self):
        revision = self._revisions.currentData()
        if revision is not None:
            self._pull_revision(revision)

    def _pull_revision(self, revision):
        if not self._state.get("authenticated"):
            self._status.setText("Sign in to pull cloud changes.")
            return
        link = self._current_link()
        if not link or not self._can_change_project():
            return
        root = self._active_root()
        title = f"Restore the copy of {self._revisions.currentText()}" if revision else f"Pull latest cloud {self._noun}"
        if QMessageBox.question(self, title, f"Replace this {self._noun}'s linked source files with the cloud version? Unsaved editor changes will be discarded. A recovery copy of saved source files is kept.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        if root != self._active_root() or not self._can_change_project():
            return
        def pull():
            watcher = getattr(self._backend, "ai_watcher", None)
            kwargs = {"destination": root, "revision": revision}
            if watcher:
                kwargs["source_guard"] = lambda paths: watcher.user_file_operation(*paths)
            return self._service.pull_project(link["sketch_id"], **kwargs)
        self._request("restore" if revision else "pull", "Restoring cloud source files…", pull, project_io=True)

    def _load_history(self):
        if not self._state.get("authenticated"):
            self._status.setText("Sign in to view cloud history.")
            return
        link = self._current_link()
        if link:
            self._request("history", "Loading cloud revision history…", lambda: self._service.list_revisions(link["sketch_id"]))

    def dispose(self):
        self._closed = True
        self._content_fit_timer.stop()
        self._generation += 1
        self._password.clear()

    def closeEvent(self, event):
        if self._busy or self._waiting_for_save:
            self._status.setText("Wait for the cloud operation to finish before closing this view.")
            event.ignore()
            return
        self.dispose()
        super().closeEvent(event)

    def _name_primary(self, compact):
        self._open_btn.setText("Open" if compact else f"Open {self._noun}")
        self._upload_btn.setText("Upload" if compact else "Upload local")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = event.size().width() < 480
        if hasattr(self, "_forms"):
            for form in self._forms:
                form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows if compact else QFormLayout.RowWrapPolicy.DontWrapRows)
        if hasattr(self, "_open_btn"):
            self._name_primary(compact)
            self._push_btn.setText("Push" if compact else "Push changes")
            self._pull_btn.setText("Pull" if compact else "Pull latest")
            self._restore_btn.setText("Restore" if compact else "Restore version")
            short = event.size().height() < 420
            self._sketches.setMinimumHeight(48 if short else 105)
        if hasattr(self, "_scroll") and not self._closed:
            self._content_fit_timer.start(0)

    def _fit_centered_content(self):
        if self._closed or not hasattr(self, "_scroll"):
            return
        available = max(0, self._scroll.viewport().width() - 16)
        width = min(700, available)
        if width:
            self._account_card.setFixedWidth(width)
            self._management.setFixedWidth(width)
            self._sync_actions.setMaximumWidth(width)
            self._status.setMaximumWidth(width)

    def apply_theme(self, mode=None):
        from main.qt.theme import get_palette
        from main.core.theme import Theme
        from src.modules.ui_palette import setup_text_palette
        original = get_palette(mode or Theme.active_theme)
        adjusted = setup_text_palette({"T_" + key: value for key, value in original.items()}, glass=True)
        pal = self._palette = dict(original)
        pal.update({key[2:]: value for key, value in adjusted.items() if key.startswith("T_")})
        self._sketches.itemDelegate().set_colors(pal)
        for card in self._cards:
            card.set_palette(original)
        from main.qt.theme import glass_tokens, liquid_button_sheet
        mode = mode or Theme.active_theme
        glass = glass_tokens(mode)
        # Liquid Glass like the rest of the project selector: every action is the theme's
        # glass with its outline, caught light and floor; the primary one is accent glass
        # with the theme's bright text, never a solid block.
        primary = pal["TEXT_BRIGHT"]
        self.setStyleSheet(f"""
            QWidget#cloud-sketch-panel {{ background: transparent; }}
            QWidget#cloud-content, QScrollArea {{ background: transparent; }}
            QLabel {{ color: {pal['TEXT']}; background: transparent; font-size: 12px; }}
            QLabel#cloud-heading {{ font-size: 15px; font-weight: 700; color: {pal['TEXT_BRIGHT']}; }}
            QLabel#cloud-secondary {{ color: {pal['TEXT_DIM']}; font-size: 11px; }}
            QLineEdit, QComboBox {{
                color: {pal['TEXT_BRIGHT']}; background: {glass['well']}; border: 1px solid {glass['rim']};
                border-radius: 10px; padding: 7px 9px; font-size: 12px;
                selection-background-color: {glass['selection']}; selection-color: {pal['TEXT_BRIGHT']};
            }}
            QLineEdit:focus, QComboBox:focus, QListWidget:focus {{ border-color: {pal['CYAN']}; }}
            QComboBox QAbstractItemView {{ background: {pal['BG_MID']}; color: {pal['TEXT']};
                selection-background-color: {pal['BG_HOVER']}; selection-color: {pal['TEXT_BRIGHT']}; }}
            QCheckBox {{ color: {pal['TEXT']}; background: transparent; font-size: 12px; }}
            QListWidget {{ color: {pal['TEXT']}; background: {glass['reading']}; border: 1px solid {glass['reading_rim']};
                border-radius: 10px; padding: 4px; font-size: 12px; outline: none; }}
            QListWidget::item {{ padding: 7px 9px; border: 1px solid transparent; border-radius: 7px; }}
            QListWidget::item:hover {{ background: {glass['hover']}; }}
            QListWidget::item:selected {{ background: {glass['selection']}; color: {pal['TEXT_BRIGHT']};
                border-color: {pal['BORDER_LIT']}; }}
        """ + liquid_button_sheet(mode, "glass", radius=11, padding="7px 12px")
            + liquid_button_sheet(mode, "accent", radius=11, padding="7px 12px",
                                  selector='QPushButton[cloudPrimary="true"]') + f"""
            QPushButton {{ min-height: 18px; }}
            QPushButton:focus {{ border: 2px solid {pal['CYAN']}; padding: 6px 11px; }}
        """)
        for field in self.findChildren(QLineEdit):
            field.setMinimumHeight(max(32, field.fontMetrics().height() + 18))
        self._status.setFixedHeight(self._status.fontMetrics().height())
        for button in self._job_buttons:
            if button._icon_name:
                button.setIcon(icon(button._icon_name, primary if button.property("cloudPrimary") else pal["TEXT_BRIGHT"]))
        for index in range(self._sketches.count()):
            self._sketches.item(index).setIcon(icon("cloud", pal["CYAN"]))
        self._loading_trace.set_inks(pal["CYAN"], original["BORDER"], original["BG_DARK"])
        self.palette_changed.emit(original)


class CloudSketchDialog(GlassDialog):
    def __init__(self, backend, parent=None, *, on_pulled=None, sign_in_only=False, panel=CloudSketchPanel):
        super().__init__(parent)
        self.setWindowTitle("Cloud sign-in — MCU Flasher" if sign_in_only else "Cloud — MCU Flasher")
        self.setModal(True)
        self._glass = GlassCard(self, radius=0)
        self._glass.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._glass.lower()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        self.panel = panel(backend, self, this_sketch=True, sign_in_only=sign_in_only)
        self._glass.set_palette(self.panel._palette)
        self.panel.palette_changed.connect(self._glass.set_palette)
        self.panel.cloud_opened.connect(self.accept)
        if sign_in_only:
            # Its caller shows what the account unlocks; the cloud sketch list never opens here.
            self.panel.signed_in.connect(self.accept)
        layout.addWidget(self.panel)
        if on_pulled and self.panel._pull_handler() is None:
            self.panel.project_pulled.connect(on_pulled)
        from main.qt.responsive import fit_dialog, ScreenWatcher
        fit_dialog(self, (540, 360), (360, 300))
        self._screen_watcher = ScreenWatcher(self)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_glass"):
            self._glass.setGeometry(self.rect())

    def done(self, code):
        if self.panel._busy or self.panel._waiting_for_save:
            self.panel._status.setText("Wait for the cloud operation to finish before closing this view.")
            return
        self.panel.dispose()
        super().done(code)


def show_cloud_dialog(backend, parent=None, *, on_pulled=None, sign_in_only=False):
    dialog = CloudSketchDialog(backend, parent, on_pulled=on_pulled, sign_in_only=sign_in_only)
    dialog.exec()
    dialog.deleteLater()
    return dialog
