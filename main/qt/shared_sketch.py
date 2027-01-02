"""Shared Sketch in Qt: the window that makes IDs for a cloud sketch, and the one that opens an ID.

Every request runs on a worker thread; closing a window drops its answer.
"""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QRadioButton, QSizePolicy, QSpinBox,
    QVBoxLayout, QWidget,
)

from main.core import shared_sketches as shared
from main.core.cloud_sketch_service import CloudError
from main.qt.cloud_sketch_panel import CloudSketchDialog, CloudSketchPanel, _fit_prompt_fields, _prompt_body
from main.qt.glass import GlassDialog
from main.qt.setup_components import GlassCard

NO_SECRETS = "Your Secret Keys stay with you. Anything typed in the sketch itself goes along."


class _SharedDialog(GlassDialog):
    """One card with a scrolling body, pinned actions, and one request at a time."""
    _answered = Signal(int, object, str)

    def __init__(self, title, palette, sheet, size, smallest, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self._job, self._then, self._busy = 0, None, False
        self._palette = palette
        self._answered.connect(self._finish, Qt.ConnectionType.QueuedConnection)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        self._card = GlassCard(self, radius=10)
        self._card.set_palette(palette)
        outer.addWidget(self._card)
        layout = QVBoxLayout(self._card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        self._body_scroll, self._body, self._content = _prompt_body(self._card, layout)
        self._status = self._label("", "cloud-secondary")
        self._status.setAccessibleName("Shared sketch status")
        layout.addWidget(self._status)
        self._actions = QHBoxLayout()
        layout.addLayout(self._actions)
        self._build()
        self.setStyleSheet(sheet + f"""
            QRadioButton {{ color: {palette['TEXT']}; background: transparent; font-size: 12px; }}
            QSpinBox {{ color: {palette['TEXT_BRIGHT']}; font-size: 12px; }}
            QLabel#shared-id {{ color: {palette['TEXT_BRIGHT']}; font-size: 13px; font-weight: 600; }}
        """)
        fields = [field for field in self.findChildren(QLineEdit) if not isinstance(field.parent(), QSpinBox)]
        _fit_prompt_fields(fields)
        from main.qt.responsive import ScreenWatcher, fit_dialog
        fit_dialog(self, size, smallest)
        self._screen_watcher = ScreenWatcher(self, lambda _screen: _fit_prompt_fields(fields))

    def _label(self, text, name=""):
        label = QLabel(text, self._card)
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setMinimumWidth(0)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        return label

    def _button(self, text, callback, *, primary=False):
        button = QPushButton(text, self._card)
        button.setAutoDefault(False)
        button.setProperty("cloudPrimary", primary)
        button.clicked.connect(callback)
        return button

    def _request(self, message, operation, then):
        """Run ``operation`` on a worker, then ``then(answer)`` here. A problem becomes the status line."""
        self._job += 1
        job, self._then, self._busy = self._job, then, True
        self._status.setText(message)
        self._update()

        def run():
            answer, problem = None, ""
            try:
                answer = operation()
            except Exception as error:
                problem = str(error) or "The cloud did not answer. Try again."
            try:
                self._answered.emit(job, answer, problem)
            except RuntimeError:
                pass  # the window closed
        threading.Thread(target=run, daemon=True, name="MCU_SharedSketch").start()

    def _finish(self, job, answer, problem):
        if job != self._job:
            return
        self._busy = False
        self._status.setText(problem)
        if not problem:
            self._then(answer)
        self._update()

    def _update(self):
        pass

    def done(self, code):
        self._job += 1  # a late answer no longer reaches this window
        super().done(code)


class ShareDialog(_SharedDialog):
    """Make IDs for one cloud sketch, and see, copy or stop the ones it has."""

    def __init__(self, service, sketch, parent, *, noun="sketch"):
        self._service, self._sketch, self._noun = service, sketch, noun
        super().__init__(f"Share {noun}", parent._palette, parent.styleSheet(), (520, 420), (340, 280), parent)
        self._request("Loading its IDs…", self._rows, self._show_rows)

    def _build(self):
        heading = self._label(f"Share {self._sketch.get('name', 'this ' + self._noun)}", "cloud-heading")
        self._content.addWidget(heading)
        self._content.addWidget(self._label(
            f"Make an ID and send it to someone. They enter it under Shared Sketch and get their own copy of this {self._noun}, "
            "as your cloud holds it now."))
        self._limited = QRadioButton("Works", self._body)
        self._limited.setAccessibleName("An ID for a number of uses")
        self._permanent = QRadioButton("Permanent: works until you stop sharing it", self._body)
        self._kinds = QButtonGroup(self)
        for button in (self._limited, self._permanent):
            self._kinds.addButton(button)
        self._limited.setChecked(True)
        self._uses = QSpinBox(self._body)
        self._uses.setRange(1, shared.MAX_USES)
        self._uses.setMinimumHeight(30)
        self._uses.setAccessibleName("Number of uses")
        self._uses.valueChanged.connect(lambda count: self._uses.setSuffix(" time" if count == 1 else " times"))
        self._uses.setSuffix(" time")
        row = QHBoxLayout()
        row.addWidget(self._limited)
        row.addWidget(self._uses)
        row.addStretch(1)
        self._content.addLayout(row)
        self._content.addWidget(self._permanent)
        note = self._label(NO_SECRETS, "cloud-secondary")
        self._content.addWidget(note)
        self._list_title = self._label("IDs of this " + self._noun, "cloud-heading")
        self._content.addWidget(self._list_title)
        self._list = QVBoxLayout()
        self._list.setSpacing(6)
        self._content.addLayout(self._list)
        self._content.addStretch(1)
        self._close = self._button("Close", self.accept)
        self._make = self._button("Generate ID", self._generate, primary=True)
        self._make.setDefault(True)
        self._actions.addWidget(self._close)
        self._actions.addStretch(1)
        self._actions.addWidget(self._make)
        self._list_title.hide()
        self._limited.toggled.connect(lambda _on: self._update())

    def _update(self):
        self._uses.setEnabled(self._limited.isChecked() and not self._busy)
        for button in (self._limited, self._permanent, self._make, *self._body.findChildren(QPushButton)):
            button.setEnabled(not self._busy)

    def _rows(self):
        return self._service.shared.rows(self._sketch["id"])

    def _show_rows(self, rows, status=""):
        while (item := self._list.takeAt(0)) is not None:
            item.widget().hide()
            item.widget().deleteLater()
        self._list_title.setVisible(bool(rows))
        for row in rows:
            self._list.addWidget(self._row(row))
        self._status.setText(status)

    def _row(self, row):
        box = QFrame(self._body)
        line = QHBoxLayout(box)
        line.setContentsMargins(0, 0, 0, 0)
        text = QVBoxLayout()
        text.setSpacing(1)
        name = self._label(row["id"], "shared-id")
        name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        text.addWidget(name)
        text.addWidget(self._label(f"{shared.uses_text(row)} · made {CloudSketchPanel._display_time(row['created_at'])}",
                                   "cloud-secondary"))
        line.addLayout(text, 1)
        for button, label in ((self._button("Copy", lambda: self._copy(row["id"])), f"Copy {row['id']}"),
                              (self._button("Stop sharing", lambda: self._stop(row)), f"Stop sharing {row['id']}")):
            button.setParent(box)
            button.setAccessibleName(label)
            line.addWidget(button)
        return box

    def _generate(self):
        limit = shared.PERMANENT if self._permanent.isChecked() else self._uses.value()

        def generate():
            made = self._service.shared.create(self._sketch["id"], limit)
            return made["id"], self._rows()

        def show(answer):
            share_id, rows = answer
            QGuiApplication.clipboard().setText(share_id)
            self._show_rows(rows, f"{share_id} is ready, and it is copied.")
        self._request("Generating the ID…", generate, show)

    def _copy(self, share_id):
        QGuiApplication.clipboard().setText(share_id)
        self._status.setText(f"Copied {share_id}.")

    def _stop(self, row):
        prompt = QMessageBox(QMessageBox.Icon.Question, "Stop sharing",
                             f"{row['id']} opens nothing from now on. Copies that people already have stay with them.",
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.button(QMessageBox.StandardButton.Yes).setText("Stop sharing")
        prompt.button(QMessageBox.StandardButton.No).setText("Keep")
        prompt.setDefaultButton(QMessageBox.StandardButton.No)
        accepted = prompt.exec() == QMessageBox.StandardButton.Yes
        prompt.deleteLater()
        if accepted:
            def stop():
                self._service.shared.stop(row["id"])
                return self._rows()
            self._request("Stopping…", stop, lambda rows: self._show_rows(rows, f"{row['id']} no longer works."))


class SharedSketchDialog(_SharedDialog):
    """Enter an ID, see what it opens, and save that sketch on this computer. ``folder`` is the saved copy."""
    CHECK_AFTER_MS = 350

    def __init__(self, panel, parent, *, kinds=(shared.SKETCH,), refusal=""):
        self._panel, self._service = panel, panel._service
        self._kinds, self._refusal = kinds, refusal
        self.folder = None
        self._found = None
        self._tried_session = False
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.CHECK_AFTER_MS)
        super().__init__("Shared Sketch", panel._palette, panel.styleSheet(), (480, 250), (340, 220), parent)
        self._timer.setParent(self)
        self._timer.timeout.connect(self._look_up)
        self._id.setFocus()

    def _build(self):
        self._content.addWidget(self._label("Open a shared sketch", "cloud-heading"))
        self._content.addWidget(self._label("Enter the ID that you got. The sketch is saved in your SHARED folder."))
        self._id = QLineEdit(self._body)
        self._id.setPlaceholderText("mc-flshr-sktch-AbCd2345")
        self._id.setAccessibleName("ID of the shared sketch")
        self._id.setMinimumWidth(0)
        self._id.textChanged.connect(self._changed)
        self._id.returnPressed.connect(self._use)
        self._content.addWidget(self._id)
        self._preview = self._label("")
        self._content.addWidget(self._preview)
        self._content.addStretch(1)
        self._cancel = self._button("Cancel", self.reject)
        self._open = self._button("Open sketch", self._use, primary=True)
        self._open.setDefault(True)
        self._actions.addWidget(self._cancel)
        self._actions.addStretch(1)
        self._actions.addWidget(self._open)
        self._update()

    def _update(self):
        ready = self._found is not None or self._signed_out()
        self._open.setText("Sign in" if self._signed_out() else "Open sketch")
        self._open.setEnabled(not self._busy and ready)

    def _signed_out(self):
        return self._tried_session and not self._service.is_authenticated

    def _share_id(self):
        try:
            return shared.read_share_id(self._id.text())
        except CloudError:
            return ""

    def _changed(self, _text):
        self._found = None
        self._job += 1  # an answer about the ID from before is no longer wanted
        self._busy = False
        self._preview.setText("")
        self._status.setText("")
        self._timer.stop()
        if self._share_id():
            self._timer.start()
        self._update()

    def _look_up(self):
        share_id = self._share_id()
        if not share_id:
            return

        def look_up():
            if not self._service.is_authenticated and not self._tried_session:
                self._service.restore_session()
            return self._service.shared.look_up(share_id) if self._service.is_authenticated else None

        def show(row):
            self._tried_session = True
            if row is None:
                self._status.setText("Sign in to your cloud account to open shared sketches.")
                return
            if row["kind"] not in self._kinds:
                self._status.setText(self._refusal)
                return
            self._found = row
            self._preview.setText(shared.offer_text(row))
        self._request("Looking for it…", look_up, show)

    def _finish(self, job, answer, problem):
        if job == self._job:
            self._tried_session = True
            self._id.setReadOnly(False)
            self._cancel.setEnabled(True)
        super()._finish(job, answer, problem)

    def _use(self):
        if self._busy:
            return
        if self._signed_out():
            self._sign_in()
            return
        if self._found is None:
            self._timer.stop()
            if self._share_id():
                self._look_up()
            elif self._id.text().strip():
                self._status.setText("Enter an ID such as mc-flshr-sktch-AbCd2345.")
            return
        share_id = self._found["id"]

        def show(folder):
            self.folder = folder
            self.accept()
        self._id.setReadOnly(True)
        self._request(f"Saving {self._found['name']} on this computer…", lambda: self._service.shared.download(share_id), show)

    def _request(self, message, operation, then):
        super()._request(message, operation, then)
        self._cancel.setEnabled("Saving" not in message)  # a counted use is not thrown away half way

    def _sign_in(self):
        service = self._service
        dialog = CloudSketchDialog(self._panel._backend, self, sign_in_only=True, panel=lambda backend, parent, **options:
                                   CloudSketchPanel(backend, parent, service=service, **options))
        dialog.exec()
        dialog.deleteLater()
        self._panel.refresh_account()
        if service.is_authenticated:
            self._look_up()
        self._update()

    def done(self, code):
        if self._id.isReadOnly() and self._busy:
            return  # the sketch is being saved; that ends by itself
        super().done(code)
