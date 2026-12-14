from __future__ import annotations

from PySide6.QtCore import QStringListModel, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QCompleter, QWidget
from qfluentwidgets import EditableComboBox, FluentIconBase


class SearchableComboBox(EditableComboBox):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._str_model = QStringListModel(self)
        completer = QCompleter(self._str_model, self)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.setCompleter(completer)

    def addItem(
        self,
        text: str,
        icon: str | QIcon | FluentIconBase = "",
        userData: object = None,
    ) -> None:
        if icon == "":
            super().addItem(text, userData=userData)
        else:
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
