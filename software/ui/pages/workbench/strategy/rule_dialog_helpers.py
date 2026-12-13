from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QButtonGroup, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CardWidget,
    ComboBox,
    PrimaryPushButton,
    RadioButton,
    ScrollArea,
    SubtitleLabel,
)
from surveycore.providers.contracts import SurveyQuestionMeta

from software.ui.pages.workbench.shared.layout_helpers import hbox, make_button, vbox

ALLOWED_RULE_TYPE_CODES = {"3", "4", "5", "6"}
RULE_TYPE_CODE_LABELS = {"3": "单选题", "4": "多选题", "5": "量表题", "6": "矩阵题"}
CONDITION_MODE_LABELS = {"selected": "选择了以下选项", "not_selected": "未选择以下选项"}
ACTION_MODE_LABELS = {"must_select": "一定选择以下选项", "must_not_select": "一定不选择以下选项"}


def to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return int(default)


def to_int_list(values: Any) -> list[int]:
    if not isinstance(values, list):
        return []
    result: set[int] = set()
    for item in values:
        try:
            idx = int(item)
        except Exception:
            continue
        if idx >= 0:
            result.add(idx)
    return sorted(result)


def normalize_question_type_code(value: Any) -> str:
    try:
        return str(value or "").strip()
    except Exception:
        return ""


def build_question_label(question: SurveyQuestionMeta) -> str:
    q_num = to_int(question.get("num"), 0)
    title = str(question.get("title") or "").strip()
    type_code = normalize_question_type_code(question.get("type_code"))
    type_label = (
        "评价题"
        if type_code == "5" and question.get("is_rating")
        else RULE_TYPE_CODE_LABELS.get(type_code, "")
    )
    suffix = f" [{type_label}]" if type_label else ""
    return f"第{q_num}题：{title}{suffix}" if title else f"第{q_num}题{suffix}"


def _build_rule_section_card(
    dialog: Any,
    container: QWidget,
    *,
    section_title: str,
    q_label: str,
    row_label: str,
    type_label: str,
    radio_a_text: str,
    radio_b_text: str,
    options_label: str,
) -> tuple[
    CardWidget,
    ComboBox,
    QWidget,
    ComboBox,
    RadioButton,
    RadioButton,
    QButtonGroup,
    QWidget,
    QVBoxLayout,
]:
    card = CardWidget(container)
    q_combo = ComboBox(card)
    q_combo.setMinimumWidth(560)
    dialog._fill_question_combo(q_combo)

    row_widget = QWidget(card)
    row_combo = ComboBox(card)
    row_combo.setMinimumWidth(560)
    hbox(row_widget, margins=0, items=(BodyLabel(row_label, card), 8, (row_combo, 1)))
    row_widget.hide()

    radio_a = RadioButton(radio_a_text, card)
    radio_b = RadioButton(radio_b_text, card)
    mode_group = QButtonGroup(card)
    mode_group.addButton(radio_a)
    mode_group.addButton(radio_b)
    radio_a.setChecked(True)

    options_widget = QWidget(card)
    options_layout = vbox(options_widget, margins=(8, 4, 8, 4), spacing=8)
    vbox(
        card,
        margins=(18, 16, 18, 16),
        spacing=12,
        items=(
            SubtitleLabel(section_title, card),
            hbox(items=(BodyLabel(q_label, card), 8, (q_combo, 1))),
            row_widget,
            hbox(items=(BodyLabel(type_label, card), 8, radio_a, radio_b, None)),
            BodyLabel(options_label, card),
            options_widget,
        ),
    )
    return (
        card,
        q_combo,
        row_widget,
        row_combo,
        radio_a,
        radio_b,
        mode_group,
        options_widget,
        options_layout,
    )


def build_rule_dialog_ui(dialog: Any) -> None:
    root = dialog.viewLayout
    root.setContentsMargins(20, 16, 20, 16)
    root.setSpacing(12)
    root.addWidget(
        SubtitleLabel("添加条件规则" if not dialog._rule_data else "编辑条件规则", dialog)
    )

    scroll = ScrollArea(dialog)
    scroll.setWidgetResizable(True)
    scroll.enableTransparentBackground()
    container = QWidget(dialog)
    scroll.setWidget(container)

    (
        dialog._condition_card,
        dialog.condition_question_combo,
        dialog._condition_row_widget,
        dialog.condition_row_combo,
        dialog.condition_selected_radio,
        dialog.condition_not_selected_radio,
        dialog.condition_mode_group,
        dialog.condition_options_widget,
        dialog.condition_options_layout,
    ) = _build_rule_section_card(
        dialog,
        container,
        section_title="条件设置",
        q_label="条件题目",
        row_label="条件行",
        type_label="条件类型",
        radio_a_text="选择了以下选项",
        radio_b_text="未选择以下选项",
        options_label="条件选项",
    )
    (
        dialog._action_card,
        dialog.target_question_combo,
        dialog._target_row_widget,
        dialog.target_row_combo,
        dialog.must_select_radio,
        dialog.must_not_select_radio,
        dialog.action_mode_group,
        dialog.target_options_widget,
        dialog.target_options_layout,
    ) = _build_rule_section_card(
        dialog,
        container,
        section_title="动作设置",
        q_label="目标题目",
        row_label="目标行",
        type_label="动作类型",
        radio_a_text="一定选择以下选项",
        radio_b_text="一定不选择以下选项",
        options_label="目标选项",
    )

    vbox(
        container, margins=0, spacing=14, items=(dialog._condition_card, dialog._action_card, None)
    )
    root.addWidget(scroll, 1)

    dialog.cancel_btn = make_button("取消", dialog)
    dialog.ok_btn = make_button("确定", dialog, cls=PrimaryPushButton)
    root.addLayout(hbox(items=(None, dialog.cancel_btn, dialog.ok_btn)))
