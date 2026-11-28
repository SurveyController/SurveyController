from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import QSize, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication, QShowEvent
from PySide6.QtWidgets import QDialog, QWidget
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from .question_media_preview import MediaFetcher
from .utils import _shorten_text
from .wizard_base import QuestionWizardBase, _CurrentPagePopUpStackedWidget
from .wizard_tree import _TREE_INDEX_ROLE, _TREE_RELATION_TARGET_ROLE, _VIEW_LOGIC, _VIEW_SEQUENTIAL
from .wizard_validation import validate_before_accept


class QuestionWizardPanel(QuestionWizardBase, QWidget):
    accepted = Signal()
    rejected = Signal()

    def __init__(
        self,
        entries: List[QuestionEntry],
        info: List[SurveyQuestionMeta | Dict[str, Any]],
        survey_title: Optional[str] = None,
        parent=None,
        reliability_mode_enabled: bool = True,
        *,
        media_fetcher: MediaFetcher | None = None,
    ):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)
        self._init_wizard_state(
            entries,
            info,
            survey_title,
            reliability_mode_enabled,
            media_fetcher=media_fetcher,
            embedded=True,
        )

    def accept(self) -> None:
        if not validate_before_accept(self):
            return
        self.accepted.emit()

    def reject(self) -> None:
        self._restore_entries()
        self.rejected.emit()


class QuestionWizardDialog(QuestionWizardBase, QDialog):
    _PREFERRED_DIALOG_SIZE = QSize(1180, 840)
    _MIN_DIALOG_SIZE = QSize(900, 620)

    def __init__(
        self,
        entries: List[QuestionEntry],
        info: List[SurveyQuestionMeta | Dict[str, Any]],
        survey_title: Optional[str] = None,
        parent=None,
        reliability_mode_enabled: bool = True,
        *,
        media_fetcher: MediaFetcher | None = None,
    ):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        window_title = "配置向导"
        if survey_title:
            window_title = f"{window_title} - {_shorten_text(survey_title, 36)}"
        self.setWindowTitle(window_title)
        self.resize(self._PREFERRED_DIALOG_SIZE)
        self._init_wizard_state(
            entries,
            info,
            survey_title,
            reliability_mode_enabled,
            media_fetcher=media_fetcher,
            embedded=False,
        )

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._bind_screen_change_signal()
        QTimer.singleShot(0, self._fit_into_available_geometry)

    def _bind_screen_change_signal(self) -> None:
        if self._screen_change_bound:
            return
        window_handle = self.windowHandle()
        if window_handle is None:
            return
        try:
            window_handle.screenChanged.connect(lambda _screen: self._fit_into_available_geometry())
            self._screen_change_bound = True
        except Exception:
            self._screen_change_bound = False

    def _resolve_target_screen(self):
        window_handle = self.windowHandle()
        if window_handle is not None and window_handle.screen() is not None:
            return window_handle.screen()

        parent_widget = self.parentWidget()
        if parent_widget is not None:
            parent_window = parent_widget.window()
            parent_screen = parent_window.screen() if parent_window is not None else None
            if parent_screen is not None:
                return parent_screen

        return self.screen() or QGuiApplication.primaryScreen()

    def _fit_into_available_geometry(self) -> None:
        screen = self._resolve_target_screen()
        if screen is None:
            return

        available = screen.availableGeometry()
        if available.width() <= 0 or available.height() <= 0:
            return

        frame_margin_width = 32
        frame_margin_height = 40
        max_width = max(self._MIN_DIALOG_SIZE.width(), available.width() - frame_margin_width)
        max_height = max(self._MIN_DIALOG_SIZE.height(), available.height() - frame_margin_height)

        target_width = min(self._PREFERRED_DIALOG_SIZE.width(), max_width)
        target_height = min(self._PREFERRED_DIALOG_SIZE.height(), max_height)

        self.setMinimumSize(
            min(self._MIN_DIALOG_SIZE.width(), target_width),
            min(self._MIN_DIALOG_SIZE.height(), target_height),
        )
        self.setMaximumSize(max_width, max_height)

        resized_width = min(max(self.width(), self.minimumWidth()), max_width)
        resized_height = min(max(self.height(), self.minimumHeight()), max_height)
        if resized_width != self.width() or resized_height != self.height():
            self.resize(resized_width, resized_height)

        frame = self.frameGeometry()
        frame.moveCenter(available.center())
        top_left = frame.topLeft()
        top_left.setX(
            max(available.left(), min(top_left.x(), available.right() - frame.width() + 1))
        )
        top_left.setY(
            max(available.top(), min(top_left.y(), available.bottom() - frame.height() + 1))
        )
        self.move(top_left)

    def reject(self) -> None:
        self._restore_entries()
        super().reject()


__all__ = [
    "QuestionWizardBase",
    "QuestionWizardDialog",
    "QuestionWizardPanel",
    "_CurrentPagePopUpStackedWidget",
    "_TREE_INDEX_ROLE",
    "_TREE_RELATION_TARGET_ROLE",
    "_VIEW_LOGIC",
    "_VIEW_SEQUENTIAL",
]
