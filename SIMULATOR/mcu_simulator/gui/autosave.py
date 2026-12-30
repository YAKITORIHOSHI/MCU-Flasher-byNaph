"""The project saves itself every few seconds. Nobody can switch that off.

A project with a folder is saved there, as Ctrl+S does it. One that was never saved has no place of its own, and only the person
gives it one, so a copy of it waits in the app's cache for the case that the window ends without a word. The next start offers it."""

import os
import threading
import time
import uuid

from PySide6.QtCore import QLockFile, QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QMessageBox

from gui import schematic
from gui.sketch_project import CIRCUIT, GHOST_STORE, Replaced
from src.modules.platform_runtime import app_cache_dir

SECONDS = 10


def _store():
    return app_cache_dir() / GHOST_STORE


def _claim(path) -> QLockFile | None:
    """Hold a copy for this window. Nothing when another window that still runs has it."""
    lock = QLockFile(str(path) + ".lock")
    lock.setStaleLockTime(0)  # only a program that ended gives it up, however long that takes
    return lock if lock.tryLock(0) else None


class AutoSave(QObject):
    """Takes a picture of the project between two events of the window, so never in the middle of an assistant's command or of
    a drag, and writes it on a thread of its own. The window waits for neither."""

    _written = Signal()

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._next = time.monotonic() + SECONDS
        self._thread = self._result = None
        self._copy = self._lock = self._kept = None  # of a project without a folder: the file, whose it is, and what it has
        self.at = None  # when the project's own folder last had everything
        self.problem = ""
        self._written.connect(self._take, Qt.ConnectionType.QueuedConnection)

    # ── when ─────────────────────────────────────────────────────────────────
    def look(self) -> None:
        """Comes round with the window's readings. What cannot be saved at this moment is tried again at the next one."""
        if self._thread is None and time.monotonic() >= self._next and not self._must_wait():
            self._next = time.monotonic() + SECONDS
            if self._window._project_open:
                self._save()

    def _must_wait(self) -> bool:
        return (QApplication.mouseButtons() != Qt.MouseButton.NoButton or QApplication.activeModalWidget() is not None
                or self._window._checking_folder or not self._window.view.isEnabled())  # an assistant tries places for the parts

    # ── what ─────────────────────────────────────────────────────────────────
    def _save(self) -> None:
        window, lock = self._window, self._window.engine_thread.lock
        if not lock.acquire(timeout=.002):
            self._next = 0
            return
        folder = window._saved_folder
        try:
            if folder is not None:
                if not folder.root.is_dir():
                    raise OSError(f"{folder.root} is not there any more.")
                window._save_code(quiet=True)
            data = window._circuit_snapshot()
        except (OSError, ValueError, RuntimeError) as why:
            self._tell(str(why))
            return
        finally:
            lock.release()
        if folder is not None and data != window._saved_schematic:
            self._write(folder.circuit, data, folder)
        elif folder is not None:
            self._tell("")
        elif data != self._kept and (data["parts"] or data.get("boards", True)):
            if self._copy is None:
                path = _store() / f"unsaved-{os.getpid()}-{uuid.uuid4().hex[:8]}{CIRCUIT}"
                path.parent.mkdir(parents=True, exist_ok=True)
                self._copy, self._lock = path, _claim(path)
            self._write(self._copy, data, None)

    def _write(self, path, data, folder) -> None:
        def work():
            problem = ""
            try:
                if folder is None:
                    schematic.save(path, data, rest=True)
                else:
                    schematic.save(path, data, rest=True, around=folder.replacing())
            except Replaced:
                problem = None  # the window sees that too, and takes it or asks
            except (OSError, ValueError, RuntimeError) as why:
                problem = str(why)
            self._result = data, folder, problem
            try:
                self._written.emit()
            except RuntimeError:
                pass  # the window closed meanwhile

        self._thread = threading.Thread(target=work, name="autosave")
        self._thread.start()

    def _take(self) -> None:
        result, self._result = self._result, None
        if result is None:
            return
        self._thread = None
        data, folder, problem = result
        if folder is None:
            self._kept = None if problem else data
        elif folder is self._window._folder and problem is not None:
            if not problem:
                self._window._saved_schematic = data
            self._tell(problem)

    def _tell(self, problem) -> None:
        if not problem:
            self.at = time.localtime()
        self.problem = problem
        self._window._show_place()

    # ── beside the window's own saves ────────────────────────────────────────
    def finish(self) -> None:
        """Let a save that is under way end, before the person's own save, or before the project goes somewhere else."""
        if self._thread is not None:
            self._thread.join()
            self._take()

    def saved(self) -> None:
        """The window has just saved everything itself."""
        self._next = time.monotonic() + SECONDS
        if self._window._saved_folder is not None:
            self.forget()
            self._tell("")

    def forget(self) -> None:
        """The project is saved, or the person let it go, so the copy is not needed any more."""
        self.finish()
        if self._copy is not None:
            self._copy.unlink(missing_ok=True)
            if self._lock is not None:
                self._lock.unlock()
        self._copy = self._lock = self._kept = self.at = None
        self.problem = ""

    def adopt(self, path, lock) -> None:
        """Go on with the copy that an earlier window left. It stays unsaved until the person saves it."""
        self._copy, self._lock = path, lock
        self._window._saved_schematic = None


def left_behind() -> list[tuple]:
    """The copies of windows that ended without saving, the newest first, each with its lock."""
    found = []
    try:
        for path in _store().glob(f"unsaved-*{CIRCUIT}"):
            if (lock := _claim(path)) is not None:
                found.append((path.stat().st_mtime, path, lock))
    except OSError:
        pass
    return [(path, lock) for _, path, lock in sorted(found, key=lambda row: row[0], reverse=True)]


def recover():
    """Offer an unsaved project that a window left behind. Returns the project, its file and its lock, or nothing."""
    from gui.projects import GHOST, open_project
    chosen = None
    for path, lock in left_behind():
        if chosen is None:
            try:
                project = open_project(path)
            except (OSError, ValueError, RecursionError):
                project = None  # it stays where it is, for whoever looks for it
            if project is not None:
                box = QMessageBox(QMessageBox.Icon.Question, "Unsaved project",
                                  "MCU Simulator ended before your last project was saved. Do you want to open it again?")
                count = len(project.scene.part_items) + len(project.scene.boards)
                box.setInformativeText(f"It has {count} part{'s' if count != 1 else ''} and is from "
                                       f"{time.strftime('%d %B, %H:%M', time.localtime(path.stat().st_mtime))}.")
                again = box.addButton("Open it", QMessageBox.ButtonRole.AcceptRole)
                later = box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
                away = box.addButton("Delete it", QMessageBox.ButtonRole.DestructiveRole)
                box.setDefaultButton(again)
                box.setEscapeButton(later)
                box.exec()
                if box.clickedButton() is again:
                    project.label = GHOST
                    chosen = project, path, lock
                    continue
                if box.clickedButton() is away:
                    path.unlink(missing_ok=True)
        lock.unlock()
    return chosen
