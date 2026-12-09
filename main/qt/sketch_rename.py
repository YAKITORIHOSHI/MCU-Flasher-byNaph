"""Rename a sketch, its folder and its main .ino together, from Recent, the Cloud tab or its own window."""
from __future__ import annotations

from pathlib import Path
import threading

from PySide6.QtWidgets import QInputDialog, QLineEdit, QMessageBox


def ask_sketch_name(parent, current: str) -> str:
    """The checked name the user typed, or "" when nothing should change."""
    from main.core.ghost_sketch import sketch_name_problem
    name, accepted = QInputDialog.getText(
        parent, "Rename sketch",
        f"New name for “{current}”. Its folder and its main .ino (setup and loop) are renamed together; "
        "a MicroPython sketch keeps main.py.", QLineEdit.EchoMode.Normal, current)
    name = name.strip() if accepted and name else ""
    if not name or name == current:
        return ""
    problem = sketch_name_problem(name)
    if problem:
        QMessageBox.warning(parent, "Rename sketch", problem)
        return ""
    return name


def rename_cloud_copy(backend, sketch_id: str, revision: int, name: str, path: str) -> None:
    """Give a renamed sketch's cloud copy the same name, off the UI thread, and say how that went."""
    def run():
        try:
            backend.cloud_sketch_service.rename_sketch(sketch_id, name, revision, root=path)
            message, kind = f"Its cloud copy is named {name} too.", "info"
        except Exception as error:  # Offline, signed out or changed elsewhere: the local rename stands.
            message, kind = (f"Renamed on this computer. The cloud copy keeps its old name ({error}); "
                             "rename it in the Cloud tab."), "warning"
        backend.emit("notification", {"title": f"Renamed to {name}", "message": message, "type": kind})
        backend.refresh_cloud_project_link()

    threading.Thread(target=run, name="MCU_CloudRename", daemon=True).start()


def rename_closed_sketch(parent, backend, folder: str, name: str = "", *, cloud=True) -> str:
    """Rename a sketch this window does not have open, then its cloud copy; return its new folder or ""."""
    from main.core.cloud_sketch_service import read_project_link
    name = name or ask_sketch_name(parent, Path(folder).name)
    if not name:
        return ""
    link = read_project_link(folder) if cloud else None
    result = backend.rename_sketch_project(folder, name)
    if not result.get("success"):
        QMessageBox.warning(parent, "Rename sketch", str(result.get("error") or "The sketch could not be renamed."))
        return ""
    if link and result.get("renamed"):
        rename_cloud_copy(backend, link["sketch_id"], link["revision"], name, result["path"])
    return result["path"]
