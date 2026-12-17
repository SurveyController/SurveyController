from __future__ import annotations

import copy
from typing import TYPE_CHECKING, cast

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QDialog, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CardWidget,
    CheckBox,
    HorizontalSeparator,
    InfoBadge,
    LineEdit,
    MessageBox,
    SubtitleLabel,
)
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta, ensure_survey_question_meta

from software.ui.helpers.theme_style import apply_font
from software.ui.pages.workbench.shared.layout_helpers import hbox, vbox
from software.ui.widgets.setting_cards import set_widget_enabled_with_opacity

from .constants import SLIDER_TARGET_MAX, _get_entry_type_label
from .multilevel_editor import MultilevelDropdownEditor
from .question_media_preview import MediaFetcher, QuestionMediaStrip
from .utils import _apply_label_color, resolve_config_question_num
from .wizard_attached_select import build_attached_select_section
from .wizard_sections import WizardSectionsMixin
from .wizard_validation import validate_before_accept

if TYPE_CHECKING:
    from ..shared.layout_helpers import LayoutItem
    from .editor_types import AttachedSelectConfig
    from .wizard_logic_tree import LogicTreeState


class WizardCardsMixin(WizardSectionsMixin if TYPE_CHECKING else object):
    if TYPE_CHECKING:
        multilevel_map: dict[int, MultilevelDropdownEditor]
        multi_text_blank_integer_range_edits: dict[int, list[tuple[LineEdit, LineEdit]]]
        attached_select_slider_map: dict[int, list[AttachedSelectConfig]]
        _entry_snapshots: list[QuestionEntry]
        _logic_tree_state: LogicTreeState
        media_fetcher: MediaFetcher | None

        def _navigate_to_question(self, question_idx: int, animate: bool = False) -> None: ...
        def get_multi_text_blank_modes(self) -> dict[int, list[str]]: ...

    def _resolve_matrix_weights(
        self, entry: QuestionEntry, rows: int, columns: int
    ) -> list[list[float]]:
        def _clean_row(
            raw_row: float | list[float] | list[list[float]] | None,
        ) -> list[float] | None:
            if not isinstance(raw_row, (list, tuple)):
                return None
            cleaned: list[float] = []
            for value in raw_row:
                if isinstance(value, list):
                    cleaned.append(0.0)
                    continue
                try:
                    cleaned.append(max(0.0, float(value)))
                except Exception:
                    cleaned.append(0.0)
            if not cleaned:
                return None
            cleaned = (cleaned + [1.0] * columns)[:columns]
            return [1.0] * columns if all(v <= 0 for v in cleaned) else cleaned

        raw = entry.custom_weights or entry.probabilities
        if isinstance(raw, list) and any(isinstance(item, (list, tuple)) for item in raw):
            per_row: list[list[float]] = []
            last_row = None
            for idx in range(rows):
                row_raw = raw[idx] if idx < len(raw) else last_row
                per_row.append(_clean_row(row_raw) or [1.0] * columns)
                if row_raw is not None:
                    last_row = row_raw
            return per_row
        if isinstance(raw, list):
            uniform = _clean_row(raw) or [1.0] * columns
            return [list(uniform) for _ in range(rows)]
        return [[1.0] * columns for _ in range(rows)]

    @staticmethod
    def _to_float(value: str | int | float | list[float] | None, default: float) -> float:
        if value is None or isinstance(value, list):
            return float(default)
        try:
            return float(value)
        except Exception:
            return float(default)

    def _get_entry_info(self, idx: int) -> SurveyQuestionMeta:
        if 0 <= idx < len(self.info) and isinstance(self.info[idx], SurveyQuestionMeta):
            return self.info[idx]
        return ensure_survey_question_meta({}, index=idx + 1)

    def _format_question_label(self, idx: int) -> str:
        qnum = resolve_config_question_num(self._get_entry_info(idx), idx + 1)
        return f"第{qnum or idx + 1}题"

    def _media_items_for(
        self, idx: int, scope: str, index: int | None = None
    ) -> list[dict[str, object]]:
        items: list[dict[str, object]] = []
        for item in list(self._get_entry_info(idx).question_media or []):
            if not isinstance(item, dict) or str(item.get("scope") or "").strip().lower() != scope:
                continue
            if scope == "title":
                items.append(dict(item))
                continue
            raw_index = item.get("index")
            if raw_index is None:
                continue
            try:
                if int(raw_index) == index:
                    items.append(dict(item))
            except Exception:
                continue
        return items

    def _display_text_for_option(self, idx: int, option_index: int, raw_text: str) -> str:
        if text := str(raw_text or "").strip():
            return text
        return (
            f"选项 {option_index + 1}"
            if self._media_items_for(idx, "option", option_index)
            else "选项"
        )

    def _display_text_for_row(self, idx: int, row_index: int, raw_text: str) -> str:
        return str(raw_text or "").strip() or f"第 {row_index + 1} 行"

    @staticmethod
    def _make_badge(text: str, light: str, dark: str, parent: QWidget) -> InfoBadge:
        return InfoBadge.custom(text, QColor(light), QColor(dark), parent=parent)

    def _build_header_badges(
        self, idx: int, entry: QuestionEntry, info_entry: SurveyQuestionMeta, parent: QWidget
    ) -> list[InfoBadge]:
        badges = [
            self._make_badge(_get_entry_type_label(entry), "#0f6cbd", "#63b3ff", parent),
            self._make_badge(
                "必答" if bool(info_entry.required) else "非必答", "#8a3ffc", "#c7a8ff", parent
            ),
        ]
        has_media = any(
            isinstance(item, dict)
            and str(item.get("scope") or "").strip().lower() in ("title", "option", "row")
            for item in (info_entry.question_media or ())
        )
        for cond, label, light, dark in (
            (has_media, "图片题", "#0f766e", "#4fd1c5"),
            (bool(info_entry.has_display_condition), "条件显示", "#166534", "#4ade80"),
            (bool(info_entry.has_dependent_display_logic), "控制后续", "#0f766e", "#67e8f9"),
            (bool(info_entry.has_jump), "跳题", "#b45309", "#fbbf24"),
        ):
            if cond:
                badges.append(self._make_badge(label, light, dark, parent))
        return badges

    def _show_validation_error(
        self, message: str, idx: int, focus_widget: QWidget | None = None
    ) -> None:
        self._navigate_to_question(idx, animate=False)
        box = MessageBox("保存失败", message, self)
        box.yesButton.setText("知道了")
        box.cancelButton.hide()
        self._validation_error_dialog = box
        box.finished.connect(self._clear_validation_error_dialog_ref)
        box.destroyed.connect(self._clear_validation_error_dialog_ref)
        if focus_widget is not None:
            box.finished.connect(self._restore_validation_focus)
            box.setProperty("_focus_widget_after_validation_error", focus_widget)
        box.open()

    def _clear_validation_error_dialog_ref(self, *_args) -> None:
        self._validation_error_dialog = None

    def _restore_validation_focus(self, *_args) -> None:
        dialog = cast(QWidget, self).sender()
        if dialog is not None and isinstance(
            widget := dialog.property("_focus_widget_after_validation_error"), QWidget
        ):
            QTimer.singleShot(0, widget.setFocus)

    def accept(self) -> None:
        if validate_before_accept(self):
            cast(QDialog, super()).accept()

    def _resolve_slider_bounds(self, idx: int, entry: QuestionEntry) -> tuple[int, int]:
        question_info = self._get_entry_info(idx)
        min_val = self._to_float(question_info.get("slider_min"), 0.0)
        raw_max = question_info.get("slider_max")
        max_val = min(
            self._to_float(raw_max, float(SLIDER_TARGET_MAX) if raw_max is None else 10.0),
            float(SLIDER_TARGET_MAX),
        )
        if max_val <= min_val:
            max_val = min_val + 1.0
        if isinstance(entry.custom_weights, (list, tuple)) and entry.custom_weights:
            max_val = max(
                max_val,
                min(self._to_float(entry.custom_weights[0], min_val), float(SLIDER_TARGET_MAX)),
            )
        min_int, max_int = round(min_val), round(max_val)
        return min_int, max(max_int, min_int + 1)

    def _build_entry_card(self, idx: int, entry: QuestionEntry, parent: QWidget) -> CardWidget:
        info_entry = self._get_entry_info(idx)
        qnum = str(resolve_config_question_num(info_entry, idx + 1) or "")
        title_text = str(info_entry.get("title") or "").strip()
        option_texts = [
            self._display_text_for_option(idx, i, str(t or ""))
            for i, t in enumerate(list(info_entry.get("option_texts") or []))
        ]
        row_texts = [
            self._display_text_for_row(idx, i, str(t or ""))
            for i, t in enumerate(list(info_entry.get("row_texts") or []))
        ]

        card = CardWidget(parent)
        card.setUpdatesEnabled(False)
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        card_layout = vbox(card, margins=(14, 12, 14, 12), spacing=6)
        card_layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)

        title = SubtitleLabel(f"{qnum or idx + 1}.", card)
        if entry.question_type != "multilevel_dropdown":
            apply_font(title, px=16, weight=QFont.Weight.DemiBold)
        title_items: list[LayoutItem] = [title]
        title_items.extend(
            (badge, 0, Qt.AlignmentFlag.AlignLeft)
            for badge in self._build_header_badges(idx, entry, info_entry, card)
        )
        title_items.append(None)
        if entry.question_type in {
            "text",
            "multi_text",
            "single",
            "multiple",
            "dropdown",
            "multilevel_dropdown",
            "scale",
            "score",
            "matrix",
            "order",
            "slider",
        }:
            ai_check = CheckBox("AI 作答", card)
            ai_check.setChecked(entry.ai_enabled)
            self.ai_check_map[idx] = ai_check
            title_items.append(ai_check)
        card_layout.addLayout(hbox(margins=0, spacing=10, items=title_items))

        if title_text:
            desc = BodyLabel(title_text, card)
            desc.setWordWrap(True)
            desc.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
            if entry.question_type != "multilevel_dropdown":
                apply_font(desc, px=13)
                _apply_label_color(desc, "#444444", "#e0e0e0")
            card_layout.addWidget(desc)

        if title_media := self._media_items_for(idx, "title"):
            card_layout.addWidget(
                QuestionMediaStrip(
                    "题干图片",
                    title_media,
                    fixed_size=96,
                    show_item_labels=False,
                    media_fetcher=self.media_fetcher,
                    parent=card,
                )
            )
        card_layout.addWidget(HorizontalSeparator(card))

        if bool(getattr(entry, "is_location", False)):
            self._build_location_section(idx, entry, card, card_layout)
        elif entry.question_type in ("text", "multi_text"):
            self._build_text_section(idx, entry, card, card_layout)
        elif entry.question_type == "matrix":
            self._build_matrix_section(idx, entry, card, card_layout, option_texts, row_texts)
        elif entry.question_type == "order":
            self._build_order_section(idx, card, card_layout, option_texts)
        elif entry.question_type == "multilevel_dropdown":
            editor = MultilevelDropdownEditor(entry, option_texts, card)
            self.multilevel_map[idx] = editor
            card_layout.addWidget(editor, 1)
        else:
            self._build_slider_section(idx, entry, card, card_layout, option_texts)

        check = self.ai_check_map.get(idx)
        if check is not None:
            controls = card.findChildren(QWidget, "weightControls")
            presets = self.bias_preset_map.get(idx, [])
            controls.extend(presets if isinstance(presets, list) else [presets])
            if entry.question_type == "multilevel_dropdown":
                controls.append(self.multilevel_map[idx])

            def lock_weights(checked: bool) -> None:
                for widget in controls:
                    set_widget_enabled_with_opacity(widget, not checked)

            if controls:
                check.toggled.connect(lock_weights)
                if check.isChecked():
                    lock_weights(True)

        self._build_attached_select_section(idx, entry, card, card_layout)
        if entry.question_type != "multilevel_dropdown":
            card_layout.addStretch(1)
        card.setUpdatesEnabled(True)
        return card

    def _build_attached_select_section(
        self, idx: int, entry: QuestionEntry, card: CardWidget, card_layout: QVBoxLayout
    ) -> None:
        build_attached_select_section(self, idx, entry, card, card_layout)

    def _restore_entries(self) -> None:
        for idx in range(min(len(self.entries), len(self._entry_snapshots))):
            self.entries[idx].__dict__.update(copy.deepcopy(self._entry_snapshots[idx]).__dict__)
