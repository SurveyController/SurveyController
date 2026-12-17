from __future__ import annotations

from collections.abc import Callable
from html import escape
from typing import TYPE_CHECKING

from PySide6.QtCore import QByteArray, QEasingCurve, QPropertyAnimation, Qt, QTimer
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, LineEdit, PushButton, SegmentedWidget
from surveycore.core.questions.config import QuestionEntry
from surveycore.core.questions.utils import (
    OPTION_FILL_AI_TOKEN,
    parse_random_int_token,
    try_parse_random_int_range,
)
from surveycore.providers.contracts import SurveyQuestionMeta

from software.ui.helpers.theme_style import apply_font
from software.ui.pages.workbench.shared.layout_helpers import hbox, make_button, vbox
from software.ui.widgets.no_wheel import NoWheelSlider

from .fill_mode_selector import FILL_MODE_INTEGER, FILL_MODE_NONE, FillModeSelector
from .psycho_config import BIAS_PRESET_CHOICES, build_bias_weights
from .question_media_preview import MediaFetcher, QuestionMediaThumbnail
from .utils import _apply_label_color, _bind_slider_input, _shorten_text

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ..shared.layout_helpers import LayoutItem

_TEXT_RANDOM_NONE = "none"
_TEXT_RANDOM_NAME = "name"
_TEXT_RANDOM_MOBILE = "mobile"
_TEXT_RANDOM_ID_CARD = "id_card"
_TEXT_RANDOM_INTEGER = "integer"
_TEXT_RANDOM_NAME_TOKEN = "__RANDOM_NAME__"
_TEXT_RANDOM_MOBILE_TOKEN = "__RANDOM_MOBILE__"
_TEXT_RANDOM_ID_CARD_TOKEN = "__RANDOM_ID_CARD__"
_VALID_RANDOM_MODES = {
    _TEXT_RANDOM_NAME,
    _TEXT_RANDOM_MOBILE,
    _TEXT_RANDOM_ID_CARD,
    _TEXT_RANDOM_INTEGER,
}
_TOKEN_TO_RANDOM_MODE = {
    _TEXT_RANDOM_NAME_TOKEN: _TEXT_RANDOM_NAME,
    _TEXT_RANDOM_MOBILE_TOKEN: _TEXT_RANDOM_MOBILE,
    _TEXT_RANDOM_ID_CARD_TOKEN: _TEXT_RANDOM_ID_CARD,
}


def make_transparent_widget(parent: QWidget, *, expanding_max: bool = True) -> QWidget:
    w = QWidget(parent)
    w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    w.setAutoFillBackground(False)
    if expanding_max:
        w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
    return w


def make_index_label(index: int, parent: QWidget) -> BodyLabel:
    lbl = BodyLabel(f"{index}.", parent)
    lbl.setFixedWidth(24)
    apply_font(lbl, px=12)
    _apply_label_color(lbl, "#888888", "#a6a6a6")
    return lbl


class WizardSectionsCommonMixin:
    if TYPE_CHECKING:
        media_fetcher: MediaFetcher | None

        def _get_entry_info(self, idx: int) -> SurveyQuestionMeta: ...
        def _media_items_for(
            self, idx: int, scope: str, index: int | None = None
        ) -> list[dict[str, object]]: ...

    @staticmethod
    def _compute_ratio_percentages(values: Sequence[float]) -> list[float]:
        cleaned: list[float] = []
        for value in values:
            try:
                cleaned.append(max(0.0, float(value)))
            except Exception:
                cleaned.append(0.0)
        if not cleaned:
            return []
        total = sum(cleaned)
        if total <= 0:
            return [100.0 / len(cleaned)] * len(cleaned)
        return [(item / total) * 100.0 for item in cleaned]

    @staticmethod
    def _format_ratio_percent(value: float) -> str:
        text = f"{round(float(value), 1):.1f}"
        return f"{text[:-2] if text.endswith('.0') else text}%"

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
        chunks: list[str] = []
        for idx, pct in enumerate(percentages):
            raw_name = str(option_names[idx] or "").strip() if idx < len(option_names) else ""
            name = escape(_shorten_text(raw_name or f"选项{idx + 1}", 14))
            color = self._pick_ratio_color(pct)
            chunks.append(
                f"{name} <span style='color:{color};'>{self._format_ratio_percent(pct)}</span>"
            )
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
        header_items: list[LayoutItem] = [(w, s) if s else w for w, s in header_widgets]
        header_items.append(None)
        target_layout.addLayout(hbox(margins=0, spacing=8, items=header_items))

        slider = NoWheelSlider(Qt.Orientation.Horizontal, parent)
        slider.setRange(slider_min, slider_max)
        slider.setValue(int(min(slider_max, max(slider_min, slider_value))))
        slider.setMinimumWidth(48)
        slider.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        value_input = LineEdit(parent)
        value_input.setFixedWidth(52)
        value_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        value_input.setText(str(slider.value()))
        _bind_slider_input(slider, value_input)

        ctrl_items: list[LayoutItem] = [(slider, 1), value_input]
        if show_percent:
            percent_label = BodyLabel("%", parent)
            percent_label.setFixedWidth(12)
            percent_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            _apply_label_color(percent_label, "#666666", "#bfbfbf")
            ctrl_items.append(percent_label)
        controls = make_transparent_widget(parent)
        controls.setObjectName("weightControls")
        hbox(controls, margins=(18, 0, 0, 2), spacing=8, items=ctrl_items)
        target_layout.addWidget(controls)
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
        row_layout = vbox(row_widget, margins=(0, 0, 0, 2), spacing=2)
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
        preset_label = BodyLabel("倾向预设：", parent)
        apply_font(preset_label, px=12)
        _apply_label_color(preset_label, "#666666", "#bfbfbf")
        seg = SegmentedWidget(parent)
        for value, text in BIAS_PRESET_CHOICES:
            seg.addItem(routeKey=value, text=text)
        seg.setCurrentItem(current_bias or "custom")
        target_layout.addLayout(hbox(spacing=8, items=(preset_label, seg, None)))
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
                if old := anims.get(sl):
                    old.stop()
                anim = QPropertyAnimation(sl, QByteArray(b"value"), sl)
                anim.setDuration(300)
                anim.setStartValue(sl.value())
                anim.setEndValue(int(weights[si]) if si < len(weights) else 1)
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
            if widget is not None and (labels := widget.findChildren(BodyLabel)):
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
            parent, list_label=list_label, min_value=min_value, max_value=max_value
        )
        selector.set_mode(initial_mode, emit=False)

        add_btn = make_button("+ 添加答案", selector, fixed_width=100)
        selector.add_inline_widget(add_btn)
        symbolic_edit = LineEdit(selector)
        symbolic_edit.setEnabled(False)
        selector.add_inline_widget(symbolic_edit, 1)
        target_layout.addWidget(selector)

        rows_container = make_transparent_widget(parent)
        rows_layout = vbox(rows_container, margins=(0, 2, 0, 0), spacing=4)
        target_layout.addWidget(rows_container)

        edits: list[LineEdit] = []

        def add_row(initial_text: str = "") -> None:
            row_widget = make_transparent_widget(rows_container, expanding_max=False)
            edit = LineEdit(row_widget)
            if strip_default_text is not None:
                normalized = str(initial_text or "").strip()
                edit.setText("" if normalized == strip_default_text else normalized)
            else:
                edit.setText(str(initial_text or ""))
            edit.setPlaceholderText(placeholder_text)
            del_btn = make_button("×", row_widget, fixed_width=32)
            hbox(
                row_widget,
                margins=(0, 2, 0, 2),
                spacing=8,
                items=(make_index_label(len(edits) + 1, row_widget), (edit, 1), del_btn),
            )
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
        host = parent if not media_items else QWidget(parent)
        label = BodyLabel(text, host)
        label.setWordWrap(True)
        if text_width > 0:
            label.setMinimumWidth(min(96, text_width))
            label.setMaximumWidth(text_width)
            label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        else:
            label.setMinimumWidth(0)
            policy = QSizePolicy.Policy.Preferred if media_items else QSizePolicy.Policy.Maximum
            label.setSizePolicy(policy, QSizePolicy.Policy.Preferred)
            if media_items:
                host.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        if font_style == "font-size: 13px;":
            apply_font(label, px=13)
        elif font_style:
            label.setStyleSheet(font_style)
        if not media_items:
            return label

        thumbs: list[LayoutItem] = [
            QuestionMediaThumbnail(
                item, fixed_size=48, media_fetcher=self.media_fetcher, parent=host
            )
            for item in media_items
        ]
        thumbs.append(None)
        hbox(
            host, margins=0, spacing=8, items=(vbox(margins=0, spacing=6, items=thumbs), (label, 1))
        )
        return host

    @staticmethod
    def _resolve_text_random_int_range(entry: QuestionEntry) -> tuple[int | None, int | None]:
        raw_range = getattr(entry, "text_random_int_range", []) or []
        if raw_range and (parsed := try_parse_random_int_range(raw_range)) is not None:
            return parsed
        for raw in entry.texts or []:
            if (parsed := parse_random_int_token(raw)) is not None:
                return parsed
        return None, None

    @staticmethod
    def _normalize_fillable_option_indices(
        raw_indices: list[int] | None, option_count: int
    ) -> list[int]:
        if not isinstance(raw_indices, list):
            return []
        total = max(0, int(option_count or 0))
        normalized: list[int] = []
        seen: set[int] = set()
        for raw in raw_indices:
            try:
                index = int(raw)
            except Exception:
                continue
            if 0 <= index < total and index not in seen:
                seen.add(index)
                normalized.append(index)
        return normalized

    @staticmethod
    def _resolve_option_fill_mode(raw_value: str | int | float | None) -> tuple[str, bool]:
        text = str(raw_value or "").strip()
        if not text:
            return _TEXT_RANDOM_NONE, False
        if text == OPTION_FILL_AI_TOKEN:
            return _TEXT_RANDOM_NONE, True
        if text in _TOKEN_TO_RANDOM_MODE:
            return _TOKEN_TO_RANDOM_MODE[text], False
        if parse_random_int_token(text) is not None:
            return _TEXT_RANDOM_INTEGER, False
        return _TEXT_RANDOM_NONE, False

    @staticmethod
    def _resolve_option_fill_int_range(
        raw_value: str | int | float | None,
    ) -> tuple[int | None, int | None]:
        return parse_random_int_token(raw_value) or (None, None)

    @staticmethod
    def _resolve_text_random_mode(entry: QuestionEntry) -> str:
        mode = (
            str(getattr(entry, "text_random_mode", _TEXT_RANDOM_NONE) or _TEXT_RANDOM_NONE)
            .strip()
            .lower()
        )
        if mode in _VALID_RANDOM_MODES:
            return mode
        for raw in entry.texts or []:
            token = str(raw or "").strip()
            if token in _TOKEN_TO_RANDOM_MODE:
                return _TOKEN_TO_RANDOM_MODE[token]
            if parse_random_int_token(token) is not None:
                return _TEXT_RANDOM_INTEGER
        return _TEXT_RANDOM_NONE
