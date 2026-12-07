"""Follow live output without interrupting the reader's scroll or selection."""
from contextlib import contextmanager
from functools import wraps

from PySide6.QtCore import QObject, QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QPlainTextEdit, QApplication, QWidget
from shiboken6 import isValid


class LogFollow(QObject):
    """Keep one viewport anchor while output changes a bounded text document.

    Scrollbar values describe document positions, not stable text identities.
    A persistent cursor follows retained text when old history is removed.
    Only output transactions suppress the reader's scrollbar change signals.
    """

    def __init__(self, view, enabled=True, *, resume_on_release=False, hold_to_pause=False):
        super().__init__(view)
        self.view = view
        self.enabled = bool(enabled)
        # Live logs follow new output, pausing during a hold. Idle wheel/key
        # navigation must remain where the reader left it until output arrives.
        # Other logs can retain their independent reading-position policy.
        self.hold_to_pause = bool(hold_to_pause)
        self.resume_on_release = bool(resume_on_release or hold_to_pause)
        self.scrollbar_held = False
        self.user_scrolled_up = False
        # A hold that began in the text (a click, or selecting a line to copy).
        self._text_hold = False
        self._text_hold_following = False
        self._depth = 0
        # Set from a viewport resize until the view is back at the end: see _keep_end_through_resize.
        self._keeping_end = False
        self._content_revision = 0
        self._hold_revision = 0
        self._plain = isinstance(view, QPlainTextEdit)
        self._pending_scroll = None
        self._resize_state = None
        self._retired_scroll_states = {}
        self._retire_scroll_timer = QTimer(self)
        self._retire_scroll_timer.setSingleShot(True)
        self._retire_scroll_timer.timeout.connect(self._retired_scroll_states.clear)
        self._settle_timer = QTimer(self)
        self._settle_timer.setSingleShot(True)
        self._settle_timer.timeout.connect(self._settle_scroll)
        self._resume_timer = QTimer(self)
        self._resume_timer.setSingleShot(True)
        self._resume_timer.timeout.connect(self._finish_release)
        bar = view.verticalScrollBar()
        self._bar = bar
        bar.valueChanged.connect(self._on_value_changed)
        bar.rangeChanged.connect(self._on_range_changed)
        # A wheel, key, arrow or track click on the bar is the reader scrolling, never Qt's own move.
        bar.actionTriggered.connect(self._on_reader_action)
        bar.sliderPressed.connect(self._press)
        bar.sliderReleased.connect(self._release)
        view.selectionChanged.connect(self._selection_changed)
        view.document().contentsChange.connect(self._on_content_changed)
        bar.installEventFilter(self)
        view.viewport().installEventFilter(self)
        view.installEventFilter(self)
        # A drag can finish outside the scrollbar or viewport, and a lost grab must
        # not leave Auto anchored. Never install this on QApplication: an application
        # filter runs Python for every event of every object on the GUI thread and
        # forces Shiboken to wrap Qt-internal objects still under construction, which
        # can crash on any host. Observe constructed widgets during a mouse hold only.
        self._release_widgets = {}
        self._release_scan_timer = QTimer(self)
        self._release_scan_timer.setSingleShot(True)
        self._release_scan_timer.timeout.connect(self._watch_release_widgets)

    def _watch_release_widgets(self):
        if not self.scrollbar_held or not isValid(self.view):
            return
        app = QApplication.instance()
        windows = app.topLevelWidgets() if app is not None else [self.view.window()]
        widgets = [widget for window in windows
                   for widget in (window, *window.findChildren(QWidget))]
        existing = {id(self.view), id(self.view.viewport()), id(self._bar)}
        current = {id(widget) for widget in widgets}
        for key, widget in tuple(self._release_widgets.items()):
            if not isValid(widget) or key not in current:
                if isValid(widget):
                    widget.removeEventFilter(self)
                self._release_widgets.pop(key, None)
        for widget in widgets:
            if id(widget) in existing or not isValid(widget):
                continue
            existing.add(id(widget))
            if id(widget) not in self._release_widgets:
                widget.installEventFilter(self)
                self._release_widgets[id(widget)] = widget

    def _unwatch_release_widgets(self):
        self._release_scan_timer.stop()
        for widget in tuple(self._release_widgets.values()):
            if isValid(widget):
                widget.removeEventFilter(self)
        self._release_widgets.clear()

    def _at_bottom(self):
        bar = self.view.verticalScrollBar()
        return bar.value() == bar.maximum()

    def _on_value_changed(self, _value):
        if self._depth:
            return
        if self._keeping_end and not self.scrollbar_held and not self._bar.isSliderDown():
            # Qt moved the view while rewrapping for a new width; nobody scrolled.
            self._follow_soon()
            return
        self._cancel_settle()
        self.user_scrolled_up = not self._at_bottom()

    def _on_reader_action(self, _action):
        if not self._depth:
            self._keeping_end = False

    def _keep_end_through_resize(self):
        """A new viewport width rewraps the text, and Qt then moves the scrollbar itself to keep
        the top line in place. That is not the reader scrolling: a view that was following stays
        at the end instead of stopping there, with its last lines out of sight."""
        if (self.enabled and not self.user_scrolled_up and not self._depth
                and not self.scrollbar_held and not self._bar.isSliderDown()):
            self._keeping_end = True
            self._follow_soon()

    def _follow_soon(self):
        """Return to the end once Qt has settled the new layout."""
        if self._pending_scroll is None:
            self._pending_scroll = self._capture(False, follow_output=False)
        self._pending_scroll["following"] = True
        self._settle_timer.start(0)

    def _on_content_changed(self, _position, removed, added):
        # QTextDocument.revision() also advances for empty edit blocks. Only
        # real content changes should make an idle output transaction follow.
        if removed or added:
            self._content_revision += 1

    def _press(self):
        self._cancel_settle()
        self._resume_timer.stop()
        if not self.scrollbar_held:
            self._hold_revision = self._content_revision
        self.scrollbar_held = True
        # Do not traverse native widget trees inside an input event filter.
        self._release_scan_timer.start(0)

    def _selection_changed(self):
        if not self._depth:
            self._cancel_settle()

    def _wrapped(self):
        return self._plain and self.view.lineWrapMode() != QPlainTextEdit.LineWrapMode.NoWrap

    def _cancel_settle(self):
        self._keeping_end = False
        self._settle_timer.stop()
        self._retire_scroll_states(self._pending_scroll, self._resize_state)
        self._pending_scroll = None
        self._resize_state = None

    def _retire_scroll_states(self, *states):
        # Qt can emit scrollbar signals while finishEdit() still iterates its
        # QTextCursorPrivate list. Dropping a captured cursor in that signal
        # frees an entry the native iterator will use next. Retire references
        # between events, while clearing the logical follow state immediately.
        for state in states:
            if state is not None:
                self._retired_scroll_states[id(state)] = state
        if self._retired_scroll_states and not self._retire_scroll_timer.isActive():
            self._retire_scroll_timer.start(0)

    def _on_range_changed(self, _minimum, _maximum):
        # Native viewport/layout changes can publish a later range even for
        # unwrapped output (notably Windows fractional scales). Coalesce that
        # work without polling or one callback per line.
        if self._depth or self.scrollbar_held or self._bar.isSliderDown():
            return
        if self._pending_scroll is None and self.enabled and not self.user_scrolled_up:
            # The reader was following before this range grew. The old maximum
            # is no longer the bottom, so capture's new-range check cannot decide.
            self._follow_soon()
        elif self._pending_scroll is not None:
            self._settle_timer.start(0)

    def _settle_scroll(self):
        state = self._pending_scroll
        self._pending_scroll = None
        self._keeping_end = False
        if state is None or not isValid(self.view) or self.scrollbar_held or self._bar.isSliderDown():
            return
        self._depth += 1
        try:
            self._restore_scroll(state)
        finally:
            self._depth -= 1

    def _release(self):
        self.scrollbar_held = False
        self._unwatch_release_widgets()
        # The scrollbar applies its final drag/track position after its event
        # filter and can also emit sliderReleased during that handler.
        self._resume_timer.start(0)

    def _finish_release(self):
        if not isValid(self.view) or self.scrollbar_held or self._bar.isSliderDown():
            return
        text_hold, self._text_hold = self._text_hold, False
        if text_hold and not self._text_hold_following:
            # Clicking or selecting text while reading earlier output keeps the
            # reader there; only a click made while following resumes following.
            self._sync_scroll()
            return
        # A live log catches up only on output the hold held back: once a build has
        # finished, letting go of the thumb leaves the reader where they dropped it.
        if self.resume_on_release and self.enabled and (
                not self.hold_to_pause or self._content_revision != self._hold_revision):
            self._resume_scroll()
        else:
            self._sync_scroll()

    def _resume_scroll(self):
        if (isValid(self.view) and self.enabled and not self._depth
                and not self.scrollbar_held and not self._bar.isSliderDown()):
            self.user_scrolled_up = False
            state = self._capture(False)
            state["following"] = True
            self._depth += 1
            try:
                self._restore_scroll(state)
                if self._wrapped():
                    self._retire_scroll_states(self._pending_scroll)
                    self._pending_scroll = state
                    self._settle_timer.start(0)
            finally:
                self._depth -= 1

    def _sync_scroll(self):
        if isValid(self.view) and not self._depth:
            self.user_scrolled_up = not self._at_bottom()

    def eventFilter(self, obj, event):
        # Child scrollbars receive destruction events after their view is gone.
        if not isValid(self.view):
            return False
        kind = event.type()
        if obj is self.view.viewport() and kind == QEvent.Type.Resize:
            # Runs before the view's own resize handling, which rewraps and moves the scrollbar.
            self._keep_end_through_resize()
        if (self.scrollbar_held
                and kind in (QEvent.Type.ChildRemoved, QEvent.Type.ChildPolished,
                             QEvent.Type.ParentChange)):
            self._release_scan_timer.start(0)
        if (self.scrollbar_held and kind == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton):
            self._release()
        if self.scrollbar_held and kind in (QEvent.Type.UngrabMouse, QEvent.Type.WindowDeactivate):
            self._release()
        if obj == self._bar:
            if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._press()
            elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                self._release()
        elif obj in (self.view, self.view.viewport()) and kind == QEvent.Type.MouseButtonPress:
            if self.hold_to_pause and event.button() == Qt.MouseButton.LeftButton:
                following = not self.user_scrolled_up
                self._press()
                self._text_hold = True
                self._text_hold_following = following
            else:
                self._cancel_settle()
        elif obj in (self.view, self.view.viewport()) and kind in (QEvent.Type.Wheel, QEvent.Type.KeyPress):
            # QAbstractScrollArea routes wheel input through its viewport.
            self._cancel_settle()
            self._resume_timer.stop()
            QTimer.singleShot(0, self._sync_scroll)
        return super().eventFilter(obj, event)

    def set_enabled(self, enabled):
        self._cancel_settle()
        self._resume_timer.stop()
        self.enabled = bool(enabled)
        if self.resume_on_release and self.enabled:
            self._resume_scroll()
        else:
            self._sync_scroll()

    def reset(self):
        self._cancel_settle()
        self._resume_timer.stop()
        # Clearing output must not release a scrollbar the reader still holds.
        self.scrollbar_held = self.scrollbar_held or self._bar.isSliderDown()
        self.user_scrolled_up = False

    def clear_document(self, clear):
        """Keep retained cursors alive until a native document clear finishes."""
        # Qt emits scrollbar changes while finishEdit still walks its cursor
        # list. Dropping a pending anchor from that synchronous signal frees a
        # QTextCursorPrivate underneath that native iteration.
        self._depth += 1
        try:
            clear()
        finally:
            self._depth -= 1

    def _capture(self, rebuild, *, follow_output=True):
        view = self.view
        bar = view.verticalScrollBar()
        wrapped = self._wrapped()
        # A return to the end still pending (after a resize or a new range) is following too:
        # output arriving before it settles must not anchor the view where Qt left it.
        pending_follow = self._pending_scroll is not None and self._pending_scroll.get("following")
        following = (self.enabled and not self.scrollbar_held and not bar.isSliderDown()
                     and ((self.hold_to_pause and follow_output)
                          or (not self.user_scrolled_up and (wrapped or self._at_bottom() or pending_follow))))
        # Appending output already adjusts the widget's active text cursor and
        # selection. Keep only rebuild coordinates as plain values; retaining
        # two extra QTextCursor objects for every output batch makes Qt's native
        # document cursor list grow rapidly under a busy serial stream.
        points = []
        if rebuild:
            selection = view.textCursor()
            for position in (selection.anchor(), selection.position()):
                point = QTextCursor(view.document())
                point.setPosition(position)
                points.append((point.blockNumber(), point.positionInBlock(), point.block().text()))
        if following:
            # Following output restores directly to the bottom and needs no
            # persistent anchor cursor. This is the hot path for build/serial
            # output and avoids one native document cursor per flush as well.
            anchor = None
            anchor_point = None
            block_number = 0
            anchor_y = 0
            row_offset = 0
        else:
            if self._plain and not wrapped:
                anchor = QTextCursor(view.firstVisibleBlock())
            else:
                anchor = view.cursorForPosition(QPoint(0, 1))
            anchor.setKeepPositionOnInsert(True)
            anchor_point = ((anchor.blockNumber(), anchor.positionInBlock(), anchor.block().text())
                            if rebuild else None)
            block_number = anchor.blockNumber()
            anchor_y = view.cursorRect(anchor).top()
            row_offset = bar.value() - self._visual_row(anchor) if wrapped else 0
            if rebuild:
                # The document is about to be rebuilt. Recreate the anchor
                # from its coordinates afterward instead of retaining a cursor
                # through the destructive replacement.
                anchor = None
        return {
            "following": following, "anchor": anchor,
            "content_revision": self._content_revision,
            "block": block_number, "y": anchor_y,
            "horizontal": view.horizontalScrollBar().value(),
            "rebuild": rebuild, "empty": view.document().isEmpty(),
            "selection_points": points,
            "anchor_point": anchor_point, "row_offset": row_offset,
        }

    @staticmethod
    def _visual_row(cursor):
        block = cursor.block()
        layout = block.layout()
        line = layout.lineForTextPosition(cursor.positionInBlock()) if layout is not None else None
        return max(0, block.firstLineNumber()) + (line.lineNumber() if line is not None and line.isValid() else 0)

    def _rebuilt_position(self, point):
        number, column, old_text = point
        block = self.view.document().findBlockByNumber(number)
        if not block.isValid():
            return max(0, self.view.document().characterCount() - 1)
        new_text = block.text()
        # Timestamp changes add or remove a prefix, leaving the selected text
        # in the same block. QTextCursor columns are UTF-16 positions.
        if old_text and (new_text.endswith(old_text) or old_text.endswith(new_text)):
            column += (len(new_text.encode("utf-16-le")) - len(old_text.encode("utf-16-le"))) // 2
        return block.position() + max(0, min(column, block.length() - 1))

    def _restore(self, state):
        view = self.view
        # Appending output must not move the active caret or erase a selection.
        if state["rebuild"]:
            selection = QTextCursor(view.document())
            selection.setPosition(self._rebuilt_position(state["selection_points"][0]))
            selection.setPosition(self._rebuilt_position(state["selection_points"][1]), QTextCursor.MoveMode.KeepAnchor)
            if view.textCursor() != selection:
                view.setTextCursor(selection)
        if state["anchor_point"] is not None:
            anchor = QTextCursor(view.document())
            anchor.setPosition(self._rebuilt_position(state["anchor_point"]))
            anchor.setKeepPositionOnInsert(True)
            state["anchor"] = anchor
            state["block"] = anchor.blockNumber()
            state["anchor_point"] = None
        self._restore_scroll(state)

    def _restore_scroll(self, state):
        view = self.view
        bar = view.verticalScrollBar()
        if state["following"] and not self.scrollbar_held and not bar.isSliderDown():
            # Moving into a lazily laid-out final block can increase the range.
            # Resolve that bounded final viewport before finishing the follow.
            for _ in range(4):
                bar.setValue(bar.maximum())
                if bar.value() == bar.maximum():
                    break
            self.user_scrolled_up = False
        elif self._wrapped():
            bar.setValue(0 if state["empty"] else self._visual_row(state["anchor"]) + state["row_offset"])
        elif self._plain:
            block = state["block"] if state["rebuild"] else state["anchor"].blockNumber()
            bar.setValue(0 if state["empty"] else max(0, block))
        elif state["empty"]:
            bar.setValue(0)
        else:
            delta = view.cursorRect(state["anchor"]).top() - state["y"]
            bar.setValue(bar.value() + delta)
        view.horizontalScrollBar().setValue(state["horizontal"])

    @contextmanager
    def update(self, *, rebuild=False, resize=False):
        outer = not self._depth
        state = (self._resize_state if resize and self._resize_state is not None
                 else self._capture(rebuild, follow_output=not (resize or rebuild))) if outer else None
        if outer:
            # Keep the original character through repeated width changes;
            # recapturing each newly wrapped row would accumulate drift.
            self._retire_scroll_states(self._resize_state)
            self._resize_state = state if resize else None
        self._depth += 1
        try:
            yield
        finally:
            try:
                if outer and (resize or rebuild or self._content_revision != state["content_revision"]):
                    self._restore(state)
                    if self._wrapped() and not self.scrollbar_held and not self._bar.isSliderDown():
                        self._retire_scroll_states(self._pending_scroll)
                        self._pending_scroll = state
                        self._settle_timer.start(0)
                    else:
                        self._cancel_settle()
            finally:
                self._depth -= 1


def preserve_log_view(*, rebuild=False):
    """Wrap a widget's output mutation in its shared following transaction."""
    def decorate(method):
        @wraps(method)
        def render(self, *args, **kwargs):
            with self._follow.update(rebuild=rebuild):
                return method(self, *args, **kwargs)
        return render
    return decorate


__all__ = ["LogFollow", "preserve_log_view"]
