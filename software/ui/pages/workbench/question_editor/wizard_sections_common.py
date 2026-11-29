from html import escape
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel
from surveycore.core.questions.config import QuestionEntry
from surveycore.core.questions.utils import (
    OPTION_FILL_AI_TOKEN,
    parse_random_int_token,
    try_parse_random_int_range,
)
from surveycore.providers.contracts import SurveyQuestionMeta

from software.ui.widgets.no_wheel import NoWheelSlider

from .question_media_preview import MediaFetcher, QuestionMediaThumbnail
from .utils import _shorten_text

_TEXT_RANDOM_NONE = "none"

_TEXT_RANDOM_NAME = "name"

_TEXT_RANDOM_MOBILE = "mobile"

_TEXT_RANDOM_ID_CARD = "id_card"

_TEXT_RANDOM_INTEGER = "integer"

_TEXT_RANDOM_NAME_TOKEN = "__RANDOM_NAME__"

_TEXT_RANDOM_MOBILE_TOKEN = "__RANDOM_MOBILE__"

_TEXT_RANDOM_ID_CARD_TOKEN = "__RANDOM_ID_CARD__"


class WizardSectionsCommonMixin:
    if TYPE_CHECKING:
        media_fetcher: MediaFetcher | None

        def _get_entry_info(self, idx: int) -> SurveyQuestionMeta: ...
        def _media_items_for(
            self, idx: int, scope: str, index: int | None = None
        ) -> List[Dict[str, Any]]: ...

    @staticmethod
    def _compute_ratio_percentages(values: List[Any]) -> List[float]:
        cleaned: List[float] = []
        for value in values:
            try:
                cleaned.append(max(0.0, float(value)))
            except Exception:
                cleaned.append(0.0)
        count = len(cleaned)
        if count <= 0:
            return []
        total = sum(cleaned)
        if total <= 0:
            return [100.0 / count] * count
        return [(item / total) * 100.0 for item in cleaned]

    @staticmethod
    def _format_ratio_percent(value: float) -> str:
        rounded = round(float(value), 1)
        text = f"{rounded:.1f}"
        if text.endswith(".0"):
            text = text[:-2]
        return f"{text}%"

    @staticmethod
    def _pick_ratio_color(value: float) -> str:
        if value < 10:
            return "#d13438"
        if value < 20:
            return "#f7630c"
        if value < 50:
            return "#ffb900"
        return "#107c10"

    def _build_ratio_preview_text(
        self, option_names: List[str], percentages: List[float], prefix: str
    ) -> str:
        if not percentages:
            return f"{prefix}暂无"
        normalized_names: List[str] = []
        for idx in range(len(percentages)):
            raw_name = str(option_names[idx] or "").strip() if idx < len(option_names) else ""
            normalized_names.append(escape(_shorten_text(raw_name or f"选项{idx + 1}", 14)))

        chunks: List[str] = []
        for idx in range(len(percentages)):
            percent_text = self._format_ratio_percent(percentages[idx])
            percent_color = self._pick_ratio_color(percentages[idx])
            colored_percent = f"<span style='color:{percent_color};'>{percent_text}</span>"
            chunks.append(f"{normalized_names[idx]} {colored_percent}")
        return f"{prefix}{'｜'.join(chunks)}"

    def _refresh_ratio_preview_label(
        self,
        label: BodyLabel,
        sliders: List[NoWheelSlider],
        option_names: List[str],
        prefix: str,
    ) -> None:
        percentages = self._compute_ratio_percentages([slider.value() for slider in sliders])
        label.setText(self._build_ratio_preview_text(option_names, percentages, prefix))

    def _build_media_text_widget(
        self,
        parent: QWidget,
        *,
        idx: int,
        scope: str,
        media_index: int | None,
        text: str,
        text_width: int,
        font_style: str,
    ) -> QWidget:
        container = QWidget(parent)
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        media_items = self._media_items_for(idx, scope, media_index)
        if media_items:
            media_column = QVBoxLayout()
            media_column.setContentsMargins(0, 0, 0, 0)
            media_column.setSpacing(6)
            for item in media_items:
                media_column.addWidget(
                    QuestionMediaThumbnail(
                        item,
                        fixed_size=48,
                        media_fetcher=self.media_fetcher,
                        parent=container,
                    )
                )
            media_column.addStretch(1)
            layout.addLayout(media_column)

        label = BodyLabel(text, container)
        label.setWordWrap(True)
        if text_width > 0:
            label.setMinimumWidth(min(96, text_width))
            label.setMaximumWidth(text_width)
            label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        else:
            label.setMinimumWidth(0)
            label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            container.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        label.setStyleSheet(font_style)
        layout.addWidget(label, 1)
        return container

    @staticmethod
    def _resolve_text_random_int_range(
        entry: QuestionEntry,
    ) -> Tuple[Optional[int], Optional[int]]:
        raw_range = getattr(entry, "text_random_int_range", []) or []
        if raw_range:
            parsed = try_parse_random_int_range(raw_range)
            if parsed is not None:
                return parsed
        for raw in entry.texts or []:
            parsed = parse_random_int_token(raw)
            if parsed is not None:
                return parsed
        return None, None

    @staticmethod
    def _normalize_fillable_option_indices(raw_indices: Any, option_count: int) -> List[int]:
        if not isinstance(raw_indices, list):
            return []
        total = max(0, int(option_count or 0))
        normalized: List[int] = []
        seen = set()
        for raw in raw_indices:
            try:
                index = int(raw)
            except Exception:
                continue
            if index < 0 or index >= total or index in seen:
                continue
            seen.add(index)
            normalized.append(index)
        return normalized

    @staticmethod
    def _resolve_option_fill_mode(raw_value: Any) -> Tuple[str, bool]:
        text = str(raw_value or "").strip()
        if not text:
            return _TEXT_RANDOM_NONE, False
        if text == OPTION_FILL_AI_TOKEN:
            return _TEXT_RANDOM_NONE, True
        if text == _TEXT_RANDOM_NAME_TOKEN:
            return _TEXT_RANDOM_NAME, False
        if text == _TEXT_RANDOM_MOBILE_TOKEN:
            return _TEXT_RANDOM_MOBILE, False
        if text == _TEXT_RANDOM_ID_CARD_TOKEN:
            return _TEXT_RANDOM_ID_CARD, False
        if parse_random_int_token(text) is not None:
            return _TEXT_RANDOM_INTEGER, False
        return _TEXT_RANDOM_NONE, False

    @staticmethod
    def _resolve_option_fill_int_range(
        raw_value: Any,
    ) -> Tuple[Optional[int], Optional[int]]:
        parsed = parse_random_int_token(raw_value)
        if parsed is None:
            return None, None
        return parsed

    @staticmethod
    def _resolve_text_random_mode(entry: QuestionEntry) -> str:
        mode = (
            str(getattr(entry, "text_random_mode", _TEXT_RANDOM_NONE) or _TEXT_RANDOM_NONE)
            .strip()
            .lower()
        )
        if mode in (
            _TEXT_RANDOM_NAME,
            _TEXT_RANDOM_MOBILE,
            _TEXT_RANDOM_ID_CARD,
            _TEXT_RANDOM_INTEGER,
        ):
            return mode
        for raw in entry.texts or []:
            token = str(raw or "").strip()
            if token == _TEXT_RANDOM_NAME_TOKEN:
                return _TEXT_RANDOM_NAME
            if token == _TEXT_RANDOM_MOBILE_TOKEN:
                return _TEXT_RANDOM_MOBILE
            if token == _TEXT_RANDOM_ID_CARD_TOKEN:
                return _TEXT_RANDOM_ID_CARD
            if parse_random_int_token(token) is not None:
                return _TEXT_RANDOM_INTEGER
        return _TEXT_RANDOM_NONE
