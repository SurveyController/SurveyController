from collections.abc import Callable
from html import escape
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QByteArray, QEasingCurve, QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, LineEdit, PushButton, SegmentedWidget, setFont
from surveycore.core.questions.config import QuestionEntry
from surveycore.core.questions.utils import (
    OPTION_FILL_AI_TOKEN,
    parse_random_int_token,
    try_parse_random_int_range,
)
from surveycore.providers.contracts import SurveyQuestionMeta

from software.ui.helpers.theme_style import apply_font
from software.ui.widgets.no_wheel import NoWheelSlider

from .fill_mode_selector import (
    FILL_MODE_INTEGER,
    FILL_MODE_NONE,
    FillModeSelector,
)
from .psycho_config import BIAS_PRESET_CHOICES, build_bias_weights
from .question_media_preview import MediaFetcher, QuestionMediaThumbnail
from .utils import _apply_label_color, _bind_slider_input, _shorten_text

_TEXT_RANDOM_NONE = "none"

_TEXT_RANDOM_NAME = "name"

_TEXT_RANDOM_MOBILE = "mobile"

_TEXT_RANDOM_ID_CARD = "id_card"

_TEXT_RANDOM_INTEGER = "integer"

_TEXT_RANDOM_NAME_TOKEN = "__RANDOM_NAME__"

_TEXT_RANDOM_MOBILE_TOKEN = "__RANDOM_MOBILE__"

_TEXT_RANDOM_ID_CARD_TOKEN = "__RANDOM_ID_CARD__"


class _WeightLineEdit(LineEdit):
    def __init__(self, parent: QWidget | None = None) -> None:
        QLineEdit.__init__(self, parent=parent)
        self._isClearButtonEnabled = False
        self._completer = None
        self._completerMenu = None
        self._isError = False
        self.lightFocusedBorderColor = QColor()
        self.darkFocusedBorderColor = QColor()
        self.leftButtons = []
        self.rightButtons = []
        self.clearButton = None
        self.setProperty("transparent", True)
        self.setFixedHeight(33)
        self.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        setFont(self)

    def focusOutEvent(self, e) -> None:
        QLineEdit.focusOutEvent(self, e)

    def focusInEvent(self, e) -> None:
        QLineEdit.focusInEvent(self, e)


class WizardSectionsCommonMixin:
    if TYPE_CHECKING:
        media_fetcher: MediaFetcher | None

        def _get_entry_info(self, idx: int) -> SurveyQuestionMeta: ...
        def _media_items_for(
            self, idx: int, scope: str, index: int | None = None
        ) -> list[dict[str, Any]]: ...

    @staticmethod
    def _compute_ratio_percentages(values: list[Any]) -> list[float]:
        cleaned: list[float] = []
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
        self, option_names: list[str], percentages: list[float], prefix: str
    ) -> str:
        if not percentages:
            return f"{prefix}暂无"
        normalized_names: list[str] = []
        for idx in range(len(percentages)):
            raw_name = str(option_names[idx] or "").strip() if idx < len(option_names) else ""
            normalized_names.append(escape(_shorten_text(raw_name or f"选项{idx + 1}", 14)))

        chunks: list[str] = []
        for idx in range(len(percentages)):
            percent_text = self._format_ratio_percent(percentages[idx])
            percent_color = self._pick_ratio_color(percentages[idx])
            colored_percent = f"<span style='color:{percent_color};'>{percent_text}</span>"
            chunks.append(f"{normalized_names[idx]} {colored_percent}")
        return f"{prefix}{'｜'.join(chunks)}"

    def _refresh_ratio_preview_label(
        self,
        label: BodyLabel,
        sliders: list[NoWheelSlider],
        option_names: list[str],
        prefix: str,
    ) -> None:
        percentages = self._compute_ratio_percentages([slider.value() for slider in sliders])
        label.setText(self._build_ratio_preview_text(option_names, percentages, prefix))

    def _add_ratio_preview_label(
        self,
        parent: QWidget,
        target_layout: QVBoxLayout,
        sliders: list[NoWheelSlider],
        option_names: list[str],
        prefix: str,
    ) -> BodyLabel:
        label = BodyLabel("", parent)
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        apply_font(label, px=12)
        _apply_label_color(label, "#666666", "#bfbfbf")
        target_layout.addWidget(label)

        def _update(_value: int = 0) -> None:
            self._refresh_ratio_preview_label(label, sliders, option_names, prefix)

        for slider in sliders:
            slider.valueChanged.connect(_update)
        _update()
        return label

    @staticmethod
    def _add_weight_slider_row(
        parent: QWidget,
        target_layout: QVBoxLayout,
        *,
        header_widgets: list[tuple[QWidget, int]],
        slider_min: int,
        slider_max: int,
        slider_value: int,
        show_percent: bool = False,
    ) -> NoWheelSlider:
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(8)
        for widget, stretch in header_widgets:
            if stretch:
                header_row.addWidget(widget, stretch)
            else:
                header_row.addWidget(widget)
        header_row.addStretch(1)

        slider = NoWheelSlider(Qt.Orientation.Horizontal, parent)
        slider.setRange(slider_min, slider_max)
        slider.setValue(int(min(slider_max, max(slider_min, slider_value))))
        slider.setMinimumWidth(48)
        slider.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        control_row = QHBoxLayout()
        control_row.setContentsMargins(18, 0, 0, 2)
        control_row.setSpacing(8)
        value_input = _WeightLineEdit(parent)
        value_input.setFixedWidth(52)
        value_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        value_input.setText(str(slider.value()))
        _bind_slider_input(slider, value_input)

        target_layout.addLayout(header_row)
        control_row.addWidget(slider, 1)
        control_row.addWidget(value_input)
        if show_percent:
            percent_label = QLabel("%", parent)
            percent_label.setFixedWidth(12)
            percent_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            _apply_label_color(percent_label, "#666666", "#bfbfbf")
            control_row.addWidget(percent_label)
        target_layout.addLayout(control_row)
        return slider

    @staticmethod
    def _build_weight_slider_row(
        parent: QWidget,
        *,
        header_widgets: list[tuple[QWidget, int]],
        slider_min: int,
        slider_max: int,
        slider_value: int,
        show_percent: bool = False,
    ) -> tuple[QWidget, NoWheelSlider]:
        row_widget = QWidget(parent)
        row_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        row_layout = QVBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 2)
        row_layout.setSpacing(2)
        row_layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
        slider = WizardSectionsCommonMixin._add_weight_slider_row(
            row_widget,
            row_layout,
            header_widgets=header_widgets,
            slider_min=slider_min,
            slider_max=slider_max,
            slider_value=slider_value,
            show_percent=show_percent,
        )
        return row_widget, slider

    @staticmethod
    def _build_bias_preset_row(
        parent: QWidget, target_layout: QVBoxLayout, current_bias: str
    ) -> SegmentedWidget:
        preset_row = QHBoxLayout()
        preset_row.setSpacing(8)
        preset_label = BodyLabel("倾向预设：", parent)
        apply_font(preset_label, px=12)
        _apply_label_color(preset_label, "#666666", "#bfbfbf")
        preset_row.addWidget(preset_label)
        seg = SegmentedWidget(parent)
        for value, text in BIAS_PRESET_CHOICES:
            seg.addItem(routeKey=value, text=text)
        seg.setCurrentItem(current_bias or "custom")
        preset_row.addWidget(seg)
        preset_row.addStretch(1)
        target_layout.addLayout(preset_row)
        return seg

    @staticmethod
    def _wire_bias_preset_sliders(seg: SegmentedWidget, sliders: list[NoWheelSlider]) -> None:
        applying = [False]
        anims: dict[object, QPropertyAnimation] = {}

        def _on_preset(route_key: str) -> None:
            if route_key == "custom":
                return
            applying[0] = True
            weights = build_bias_weights(len(sliders), route_key)
            for si, sl in enumerate(sliders):
                old = anims.get(sl)
                if old:
                    old.stop()
                target = int(weights[si]) if si < len(weights) else 1
                anim = QPropertyAnimation(sl, QByteArray(b"value"), sl)
                anim.setDuration(300)
                anim.setStartValue(sl.value())
                anim.setEndValue(target)
                anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                anim.start()
                anims[sl] = anim
            QTimer.singleShot(320, lambda: applying.__setitem__(0, False))

        def _on_slider(_value: int) -> None:
            if not applying[0] and seg.currentRouteKey() != "custom":
                seg.setCurrentItem("custom")

        seg.currentItemChanged.connect(_on_preset)
        for sl in sliders:
            sl.valueChanged.connect(_on_slider)

    @staticmethod
    def _renumber_rows(layout: QVBoxLayout) -> None:
        for row_idx in range(layout.count()):
            item = layout.itemAt(row_idx)
            widget = item.widget() if item is not None else None
            if widget is not None:
                labels = widget.findChildren(BodyLabel)
                if labels:
                    labels[0].setText(f"{row_idx + 1}.")

    @staticmethod
    def _build_single_fill_list_editor(
        parent: QWidget,
        target_layout: QVBoxLayout,
        *,
        list_label: str,
        initial_mode: str,
        min_value: int | None,
        max_value: int | None,
        initial_texts: list[str],
        placeholder_text: str,
        symbolic_placeholders: dict[str, str],
        strip_default_text: str | None = None,
        on_mode_changed: Callable[[str], None] | None = None,
    ) -> tuple[FillModeSelector, PushButton, QWidget, LineEdit, list[LineEdit]]:
        selector = FillModeSelector(
            parent,
            list_label=list_label,
            min_value=min_value,
            max_value=max_value,
        )
        selector.set_mode(initial_mode, emit=False)

        add_btn = PushButton("+ 添加答案", selector)
        add_btn.setFixedWidth(100)
        selector.add_inline_widget(add_btn)

        symbolic_edit = LineEdit(selector)
        symbolic_edit.setEnabled(False)
        selector.add_inline_widget(symbolic_edit, 1)
        target_layout.addWidget(selector)

        rows_container = QWidget(parent)
        rows_container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        rows_container.setAutoFillBackground(False)
        rows_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        rows_layout = QVBoxLayout(rows_container)
        rows_layout.setContentsMargins(0, 2, 0, 0)
        rows_layout.setSpacing(4)
        target_layout.addWidget(rows_container)

        edits: list[LineEdit] = []

        def add_row(initial_text: str = "") -> None:
            row_widget = QWidget(rows_container)
            row_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
            row_widget.setAutoFillBackground(False)
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 2, 0, 2)
            row_layout.setSpacing(8)

            num_lbl = BodyLabel(f"{len(edits) + 1}.", row_widget)
            num_lbl.setFixedWidth(24)
            apply_font(num_lbl, px=12)
            _apply_label_color(num_lbl, "#888888", "#a6a6a6")
            row_layout.addWidget(num_lbl)

            edit = LineEdit(row_widget)
            if strip_default_text is not None:
                normalized = str(initial_text or "").strip()
                edit.setText("" if normalized == strip_default_text else normalized)
            else:
                edit.setText(str(initial_text or ""))
            edit.setPlaceholderText(placeholder_text)
            row_layout.addWidget(edit, 1)

            del_btn = PushButton("×", row_widget)
            del_btn.setFixedWidth(32)
            row_layout.addWidget(del_btn)

            rows_layout.addWidget(row_widget)
            edits.append(edit)

            def remove_row() -> None:
                if len(edits) > 1:
                    edits.remove(edit)
                    row_widget.deleteLater()
                    QTimer.singleShot(
                        0, lambda: WizardSectionsCommonMixin._renumber_rows(rows_layout)
                    )

            del_btn.clicked.connect(remove_row)

        for item_text in initial_texts:
            add_row(str(item_text or ""))
        add_btn.clicked.connect(lambda _checked=False: add_row(""))

        def sync_visibility(mode: str) -> None:
            is_list = mode == FILL_MODE_NONE
            is_integer = mode == FILL_MODE_INTEGER
            is_symbolic = not is_list and not is_integer
            add_btn.setVisible(is_list)
            rows_container.setVisible(is_list)
            symbolic_edit.setVisible(is_symbolic)
            if is_symbolic:
                symbolic_edit.setPlaceholderText(symbolic_placeholders.get(mode, ""))
            selector.set_trailing_stretch(is_list or is_integer)
            if on_mode_changed is not None:
                on_mode_changed(mode)

        sync_visibility(initial_mode)
        selector.modeChanged.connect(sync_visibility)
        return selector, add_btn, rows_container, symbolic_edit, edits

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
        media_items = self._media_items_for(idx, scope, media_index)
        if not media_items:
            label = QLabel(text, parent)
            label.setWordWrap(True)
            if text_width > 0:
                label.setMinimumWidth(min(96, text_width))
                label.setMaximumWidth(text_width)
                label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            else:
                label.setMinimumWidth(0)
                label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            if font_style == "font-size: 13px;":
                apply_font(label, px=13)
            elif font_style:
                label.setStyleSheet(font_style)
            return label

        container = QWidget(parent)
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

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
        if font_style == "font-size: 13px;":
            apply_font(label, px=13)
        elif font_style:
            label.setStyleSheet(font_style)
        layout.addWidget(label, 1)
        return container

    @staticmethod
    def _resolve_text_random_int_range(
        entry: QuestionEntry,
    ) -> tuple[int | None, int | None]:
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
    def _normalize_fillable_option_indices(raw_indices: Any, option_count: int) -> list[int]:
        if not isinstance(raw_indices, list):
            return []
        total = max(0, int(option_count or 0))
        normalized: list[int] = []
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
    def _resolve_option_fill_mode(raw_value: Any) -> tuple[str, bool]:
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
    ) -> tuple[int | None, int | None]:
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
