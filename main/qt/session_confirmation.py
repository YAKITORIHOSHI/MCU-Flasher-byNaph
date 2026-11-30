"""Confirmation for an action that ends the owning workspace's live sessions."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox


def confirm_session_end(parent, title, message, action):
    box = QMessageBox(QMessageBox.Icon.Question, title, message,
                      QMessageBox.StandardButton.NoButton, parent)
    box.setWindowModality(Qt.WindowModality.WindowModal)
    box.setTextFormat(Qt.TextFormat.PlainText)
    proceed = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    try:
        box.exec()
        return box.clickedButton() is proceed
    finally:
        box.deleteLater()
