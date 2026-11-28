from __future__ import annotations

from typing import Any

from PySide6.QtCore import QStringListModel, Qt
from PySide6.QtWidgets import QCompleter
from qfluentwidgets import EditableComboBox


class SearchableComboBox(EditableComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._str_model = QStringListModel(self)
        completer = QCompleter(self._str_model, self)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.setCompleter(completer)

    def addItem(self, text: Any, icon: Any = None, userData: Any = None) -> None:
        super().addItem(text, icon, userData)
        self._sync_model()

    def clear(self):
        super().clear()
        self._sync_model()

    def _sync_model(self):
        self._str_model.setStringList([item.text for item in self.items])

    def _onComboTextChanged(self, text: str):
        if text:
            self._closeComboMenu()
        super()._onComboTextChanged(text)
