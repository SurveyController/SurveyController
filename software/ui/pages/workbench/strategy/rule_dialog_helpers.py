from __future__ import annotations

from typing import Any, List

from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CardWidget,
    ComboBox,
    PrimaryPushButton,
    PushButton,
    RadioButton,
    ScrollArea,
    SubtitleLabel,
)
from surveycore.providers.contracts import SurveyQuestionMeta

ALLOWED_RULE_TYPE_CODES = {"3", "4", "5", "6"}
RULE_TYPE_CODE_LABELS = {
    "3": "单选题",
    "4": "多选题",
    "5": "量表题",
    "6": "矩阵题",
}
CONDITION_MODE_LABELS = {
    "selected": "选择了以下选项",
    "not_selected": "未选择以下选项",
}
ACTION_MODE_LABELS = {
    "must_select": "一定选择以下选项",
    "must_not_select": "一定不选择以下选项",
}


def to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return int(default)


def to_int_list(values: Any) -> List[int]:
    if not isinstance(values, list):
        return []
    result: List[int] = []
    seen = set()
    for item in values:
        try:
            idx = int(item)
        except Exception:
            continue
        if idx < 0 or idx in seen:
            continue
        seen.add(idx)
        result.append(idx)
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
    if type_code == "5" and question.get("is_rating"):
        type_label = "评价题"
    else:
        type_label = RULE_TYPE_CODE_LABELS.get(type_code, "")
    suffix = f" [{type_label}]" if type_label else ""
    if title:
        return f"第{q_num}题：{title}{suffix}"
    return f"第{q_num}题{suffix}"


def build_rule_dialog_ui(dialog: Any) -> None:
    root = dialog.viewLayout
    root.setContentsMargins(20, 16, 20, 16)
    root.setSpacing(12)

    title = SubtitleLabel("添加条件规则" if not dialog._rule_data else "编辑条件规则", dialog)
    root.addWidget(title)

    scroll = ScrollArea(dialog)
    scroll.setWidgetResizable(True)
    scroll.enableTransparentBackground()
    container = QWidget(dialog)
    scroll.setWidget(container)
    main = QVBoxLayout(container)
    main.setContentsMargins(0, 0, 0, 0)
    main.setSpacing(14)

    dialog._condition_card = CardWidget(container)
    condition_layout = QVBoxLayout(dialog._condition_card)
    condition_layout.setContentsMargins(18, 16, 18, 16)
    condition_layout.setSpacing(12)
    condition_layout.addWidget(SubtitleLabel("条件设置", dialog._condition_card))

    condition_question_row = QHBoxLayout()
    condition_question_row.addWidget(BodyLabel("条件题目", dialog._condition_card))
    condition_question_row.addSpacing(8)
    dialog.condition_question_combo = ComboBox(dialog._condition_card)
    dialog.condition_question_combo.setMinimumWidth(560)
    dialog._fill_question_combo(dialog.condition_question_combo)
    condition_question_row.addWidget(dialog.condition_question_combo, 1)
    condition_layout.addLayout(condition_question_row)

    dialog._condition_row_widget = QWidget(dialog._condition_card)
    condition_row_row = QHBoxLayout(dialog._condition_row_widget)
    condition_row_row.setContentsMargins(0, 0, 0, 0)
    condition_row_row.addWidget(BodyLabel("条件行", dialog._condition_card))
    condition_row_row.addSpacing(8)
    dialog.condition_row_combo = ComboBox(dialog._condition_card)
    dialog.condition_row_combo.setMinimumWidth(560)
    condition_row_row.addWidget(dialog.condition_row_combo, 1)
    dialog._condition_row_widget.hide()
    condition_layout.addWidget(dialog._condition_row_widget)

    condition_type_row = QHBoxLayout()
    condition_type_row.addWidget(BodyLabel("条件类型", dialog._condition_card))
    condition_type_row.addSpacing(8)
    dialog.condition_selected_radio = RadioButton("选择了以下选项", dialog._condition_card)
    dialog.condition_not_selected_radio = RadioButton("未选择以下选项", dialog._condition_card)
    dialog.condition_mode_group = QButtonGroup(dialog._condition_card)
    dialog.condition_mode_group.addButton(dialog.condition_selected_radio)
    dialog.condition_mode_group.addButton(dialog.condition_not_selected_radio)
    dialog.condition_selected_radio.setChecked(True)
    condition_type_row.addWidget(dialog.condition_selected_radio)
    condition_type_row.addWidget(dialog.condition_not_selected_radio)
    condition_type_row.addStretch(1)
    condition_layout.addLayout(condition_type_row)

    condition_layout.addWidget(BodyLabel("条件选项", dialog._condition_card))
    dialog.condition_options_widget = QWidget(dialog._condition_card)
    dialog.condition_options_layout = QVBoxLayout(dialog.condition_options_widget)
    dialog.condition_options_layout.setContentsMargins(8, 4, 8, 4)
    dialog.condition_options_layout.setSpacing(8)
    condition_layout.addWidget(dialog.condition_options_widget)
    main.addWidget(dialog._condition_card)

    dialog._action_card = CardWidget(container)
    action_layout = QVBoxLayout(dialog._action_card)
    action_layout.setContentsMargins(18, 16, 18, 16)
    action_layout.setSpacing(12)
    action_layout.addWidget(SubtitleLabel("动作设置", dialog._action_card))

    target_question_row = QHBoxLayout()
    target_question_row.addWidget(BodyLabel("目标题目", dialog._action_card))
    target_question_row.addSpacing(8)
    dialog.target_question_combo = ComboBox(dialog._action_card)
    dialog.target_question_combo.setMinimumWidth(560)
    dialog._fill_question_combo(dialog.target_question_combo)
    target_question_row.addWidget(dialog.target_question_combo, 1)
    action_layout.addLayout(target_question_row)

    dialog._target_row_widget = QWidget(dialog._action_card)
    target_row_row = QHBoxLayout(dialog._target_row_widget)
    target_row_row.setContentsMargins(0, 0, 0, 0)
    target_row_row.addWidget(BodyLabel("目标行", dialog._action_card))
    target_row_row.addSpacing(8)
    dialog.target_row_combo = ComboBox(dialog._action_card)
    dialog.target_row_combo.setMinimumWidth(560)
    target_row_row.addWidget(dialog.target_row_combo, 1)
    dialog._target_row_widget.hide()
    action_layout.addWidget(dialog._target_row_widget)

    action_type_row = QHBoxLayout()
    action_type_row.addWidget(BodyLabel("动作类型", dialog._action_card))
    action_type_row.addSpacing(8)
    dialog.must_select_radio = RadioButton("一定选择以下选项", dialog._action_card)
    dialog.must_not_select_radio = RadioButton("一定不选择以下选项", dialog._action_card)
    dialog.action_mode_group = QButtonGroup(dialog._action_card)
    dialog.action_mode_group.addButton(dialog.must_select_radio)
    dialog.action_mode_group.addButton(dialog.must_not_select_radio)
    dialog.must_select_radio.setChecked(True)
    action_type_row.addWidget(dialog.must_select_radio)
    action_type_row.addWidget(dialog.must_not_select_radio)
    action_type_row.addStretch(1)
    action_layout.addLayout(action_type_row)

    action_layout.addWidget(BodyLabel("目标选项", dialog._action_card))
    dialog.target_options_widget = QWidget(dialog._action_card)
    dialog.target_options_layout = QVBoxLayout(dialog.target_options_widget)
    dialog.target_options_layout.setContentsMargins(8, 4, 8, 4)
    dialog.target_options_layout.setSpacing(8)
    action_layout.addWidget(dialog.target_options_widget)
    main.addWidget(dialog._action_card)

    main.addStretch(1)
    root.addWidget(scroll, 1)

    btn_row = QHBoxLayout()
    btn_row.addStretch(1)
    dialog.cancel_btn = PushButton("取消", dialog)
    dialog.ok_btn = PrimaryPushButton("确定", dialog)
    btn_row.addWidget(dialog.cancel_btn)
    btn_row.addWidget(dialog.ok_btn)
    root.addLayout(btn_row)
