"""Event-driven pointer recovery, confined to one workspace and its dialogs."""
from PySide6.QtCore import QObject, QEvent, Qt, QTimer
from PySide6.QtWidgets import QWidget, QLineEdit, QTextEdit, QPlainTextEdit
from shiboken6 import isValid


_HANDLED = (QEvent.Type.MouseMove, QEvent.Type.Enter, QEvent.Type.CursorChange, QEvent.Type.MouseButtonPress,
            QEvent.Type.FocusIn, QEvent.Type.ChildAdded, QEvent.Type.ChildRemoved, QEvent.Type.ChildPolished,
            QEvent.Type.ParentChange)


class WorkspacePointerGuard(QObject):
    """Do not let an embedded renderer leave the workspace pointer blank.

    Keep normal I-beam/link/resize/busy cursors. Never touch Windows pointer
    preferences or the application's override-cursor stack, and never poll.
    """

    def __init__(self, owner: QWidget):
        super().__init__(owner)
        self._owner = owner
        self._restoring = False
        self._handing_input = False
        # Global Python filters wrap private WebEngine objects even when their
        # events are rejected. Only watch the constructed, owned QWidget tree
        # on every host, including during native renderer shutdown on Windows.
        self._watched_widgets = {}
        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)
        self._scan_timer.timeout.connect(self._scan_owned_widgets)
        self._scan_owned_widgets()

    def _scan_owned_widgets(self):
        if not isValid(self._owner):
            return
        widgets = [self._owner, *self._owner.findChildren(QWidget)]
        owned = {id(widget) for widget in widgets}
        for key, widget in tuple(self._watched_widgets.items()):
            if not isValid(widget) or key not in owned:
                if isValid(widget):
                    widget.removeEventFilter(self)
                self._watched_widgets.pop(key, None)
        for widget in widgets:
            key = id(widget)
            if key not in self._watched_widgets:
                self._watched_widgets[key] = widget
                widget.installEventFilter(self)
                self._restore_pointer(widget)

    def _restore_pointer(self, watched):
        if not self.owns(watched) or watched.cursor().shape() != Qt.CursorShape.BlankCursor:
            return
        text_pointer = isinstance(watched, (QLineEdit, QTextEdit, QPlainTextEdit))
        ancestor = watched
        while ancestor is not None and not text_pointer:
            text_pointer = bool(ancestor.property("mcuTextPointer"))
            ancestor = ancestor.parentWidget()
        self._restoring = True
        try:
            watched.setCursor(Qt.CursorShape.IBeamCursor if text_pointer else Qt.CursorShape.ArrowCursor)
        finally:
            self._restoring = False

    def eventFilter(self, watched, event):
        kind = event.type()
        # Every event of every widget passes here, so the paints and moves of a drag leave at once.
        if kind not in _HANDLED or not isValid(watched) or not isinstance(watched, QWidget):
            return False
        explicit_input = (kind == QEvent.Type.MouseButtonPress or
                          (kind == QEvent.Type.FocusIn and event.reason() in (
                              Qt.FocusReason.MouseFocusReason, Qt.FocusReason.TabFocusReason,
                              Qt.FocusReason.BacktabFocusReason, Qt.FocusReason.ShortcutFocusReason)))
        if explicit_input and not self._handing_input and self.owns(watched):
            from main.qt.native_input import return_input_to_qt
            self._handing_input = True
            try:
                return_input_to_qt(self._owner, watched)
            finally:
                self._handing_input = False
        if kind in (QEvent.Type.ChildAdded, QEvent.Type.ChildRemoved,
                    QEvent.Type.ChildPolished, QEvent.Type.ParentChange):
            # Defer until widget construction has returned; never inspect
            # event.child() while Qt may still be polishing/destroying it.
            if isValid(self._scan_timer):
                self._scan_timer.start(0)
        if (not self._restoring
                and kind in (QEvent.Type.CursorChange, QEvent.Type.Enter, QEvent.Type.MouseMove)):
            self._restore_pointer(watched)
        return False

    def owns(self, widget: QWidget) -> bool:
        # QWidget.isAncestorOf deliberately stops at window boundaries. Follow
        # explicit ownership instead, including the detached editor and dialogs.
        while widget is not None:
            if widget is self._owner:
                return True
            widget = widget.parentWidget()
        return False
