from __future__ import annotations

import copy
import uuid
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CheckBox, ComboBox, InfoBarPosition, MessageBoxBase
from surveycore.core.questions.consistency import normalize_rule_dict
from surveycore.providers.contracts import SurveyQuestionMeta, ensure_survey_question_metas

from software.ui.helpers.message_bar import InfoBar
from software.ui.helpers.theme_style import apply_muted_text_color
from software.ui.pages.workbench.question_editor.ui_helpers import clear_layout
from software.ui.pages.workbench.strategy.rule_dialog_helpers import (
    ACTION_MODE_LABELS,
    ALLOWED_RULE_TYPE_CODES,
    CONDITION_MODE_LABELS,
    RULE_TYPE_CODE_LABELS,
    build_question_label,
    build_rule_dialog_ui,
    normalize_question_type_code,
    to_int,
    to_int_list,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QButtonGroup
    from qfluentwidgets import CardWidget, PrimaryPushButton, PushButton, RadioButton


def _opt_nonneg_int(raw: Any) -> int | None:
    if raw is None:
        return None
    val = to_int(raw, -1)
    return val if val >= 0 else None


class ConditionRuleDialog(MessageBoxBase):
    _condition_card: CardWidget
    condition_question_combo: ComboBox
    _condition_row_widget: QWidget
    condition_row_combo: ComboBox
    condition_selected_radio: RadioButton
    condition_not_selected_radio: RadioButton
    condition_mode_group: QButtonGroup
    condition_options_widget: QWidget
    condition_options_layout: QVBoxLayout
    _action_card: CardWidget
    target_question_combo: ComboBox
    _target_row_widget: QWidget
    target_row_combo: ComboBox
    must_select_radio: RadioButton
    must_not_select_radio: RadioButton
    action_mode_group: QButtonGroup
    target_options_widget: QWidget
    target_options_layout: QVBoxLayout
    cancel_btn: PushButton
    ok_btn: PrimaryPushButton

    def __init__(
        self,
        questions_info: list[SurveyQuestionMeta],
        parent=None,
        rule_data: dict[str, Any] | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("添加条件规则" if not rule_data else "编辑条件规则")
        self.resize(860, 760)
        self.widget.setMinimumSize(860, 760)
        self.yesButton.hide()
        self.cancelButton.hide()
        self.buttonLayout.insertStretch(0, 1)
        self._rule_data = copy.deepcopy(rule_data) if rule_data else None
        self._result_rule: dict[str, Any] | None = None
        self._questions_info = ensure_survey_question_metas(questions_info or [])
        self._question_map: dict[int, SurveyQuestionMeta] = {
            q_num: item
            for item in self._questions_info
            if (q_num := to_int(item.get("num"), 0)) > 0
            and normalize_question_type_code(item.get("type_code")) in ALLOWED_RULE_TYPE_CODES
        }
        self._condition_checks: list[CheckBox] = []
        self._target_checks: list[CheckBox] = []
        build_rule_dialog_ui(self)
        self._bind_events()
        self._apply_initial_rule()

    def _fill_question_combo(self, combo: ComboBox) -> None:
        combo.clear()
        combo.addItem("请选择题目", userData=None)
        for question in sorted(self._question_map.values(), key=lambda x: to_int(x.get("num"), 0)):
            combo.addItem(build_question_label(question), userData=to_int(question.get("num"), 0))

    def _bind_events(self) -> None:
        self.cancel_btn.clicked.connect(self.reject)
        self.ok_btn.clicked.connect(self._on_confirm_clicked)
        self.condition_question_combo.currentIndexChanged.connect(
            lambda: self._on_side_question_changed("condition")
        )
        self.target_question_combo.currentIndexChanged.connect(
            lambda: self._on_side_question_changed("target")
        )
        self.condition_row_combo.currentIndexChanged.connect(
            lambda: self._on_side_row_changed("condition")
        )
        self.target_row_combo.currentIndexChanged.connect(
            lambda: self._on_side_row_changed("target")
        )

    def _side_widgets(self, side: str) -> tuple[ComboBox, QWidget, ComboBox, QVBoxLayout, str]:
        if side == "condition":
            return (
                self.condition_question_combo,
                self._condition_row_widget,
                self.condition_row_combo,
                self.condition_options_layout,
                "请先选择条件题目",
            )
        return (
            self.target_question_combo,
            self._target_row_widget,
            self.target_row_combo,
            self.target_options_layout,
            "请先选择目标题目",
        )

    def _on_side_question_changed(self, side: str) -> None:
        q_combo, row_widget, row_combo, _layout, _hint = self._side_widgets(side)
        q_num = self._combo_int_data(q_combo, min_val=1)
        self._update_row_selector(q_combo, row_widget, row_combo)
        self._render_side_options(side, [], q_num, self._combo_int_data(row_combo, min_val=0))

    def _on_side_row_changed(self, side: str) -> None:
        q_combo, _rw, row_combo, _layout, _hint = self._side_widgets(side)
        self._render_side_options(
            side,
            [],
            self._combo_int_data(q_combo, min_val=1),
            self._combo_int_data(row_combo, min_val=0),
        )

    def _render_side_options(
        self, side: str, selected: list[int], q_num: int | None, row_index: int | None
    ) -> None:
        _qc, _rw, _rc, layout, hint = self._side_widgets(side)
        checks = self._render_option_checks(layout, selected, q_num, row_index, hint)
        if side == "condition":
            self._condition_checks = checks
        else:
            self._target_checks = checks

    def _apply_initial_rule(self) -> None:
        self._render_side_options("condition", [], None, None)
        self._render_side_options("target", [], None, None)
        if not self._rule_data:
            return
        cond_num = to_int(self._rule_data.get("condition_question_num"), -1)
        tgt_num = to_int(self._rule_data.get("target_question_num"), -1)
        cond_row = _opt_nonneg_int(self._rule_data.get("condition_row_index"))
        tgt_row = _opt_nonneg_int(self._rule_data.get("target_row_index"))

        for q_combo, row_widget, row_combo, q_num, row_idx in (
            (
                self.condition_question_combo,
                self._condition_row_widget,
                self.condition_row_combo,
                cond_num,
                cond_row,
            ),
            (
                self.target_question_combo,
                self._target_row_widget,
                self.target_row_combo,
                tgt_num,
                tgt_row,
            ),
        ):
            self._select_combo_data(q_combo, q_num)
            self._update_row_selector(q_combo, row_widget, row_combo)
            if row_idx is not None:
                self._select_combo_data(row_combo, row_idx)

        cond_mode = str(self._rule_data.get("condition_mode") or "selected").strip()
        (
            self.condition_not_selected_radio
            if cond_mode == "not_selected"
            else self.condition_selected_radio
        ).setChecked(True)
        act_mode = str(self._rule_data.get("action_mode") or "must_select").strip()
        (
            self.must_not_select_radio if act_mode == "must_not_select" else self.must_select_radio
        ).setChecked(True)

        self._render_side_options(
            "condition",
            to_int_list(self._rule_data.get("condition_option_indices")),
            cond_num,
            cond_row,
        )
        self._render_side_options(
            "target", to_int_list(self._rule_data.get("target_option_indices")), tgt_num, tgt_row
        )

    @staticmethod
    def _select_combo_data(combo: ComboBox, value: int) -> None:
        if (idx := combo.findData(value)) >= 0:
            with QSignalBlocker(combo):
                combo.setCurrentIndex(idx)

    @staticmethod
    def _combo_int_data(combo: ComboBox, *, min_val: int) -> int | None:
        idx = combo.currentIndex()
        if idx < 0 or (data := combo.itemData(idx)) is None:
            return None
        val = to_int(data, min_val - 1)
        return val if val >= min_val else None

    def _is_matrix_question(self, question_num: int | None) -> bool:
        if not question_num:
            return False
        return (
            normalize_question_type_code(
                (self._question_map.get(question_num) or {}).get("type_code")
            )
            == "6"
        )

    def _update_row_selector(
        self, question_combo: ComboBox, row_widget: QWidget, row_combo: ComboBox
    ) -> None:
        q_num = self._combo_int_data(question_combo, min_val=1)
        row_combo.clear()
        if q_num is not None and self._is_matrix_question(q_num):
            raw_rows = (self._question_map.get(q_num) or {}).get("row_texts")
            row_combo.addItem("请选择行", userData=None)
            for i, text in enumerate(raw_rows if isinstance(raw_rows, list) else []):
                label = str(text or "").strip() or f"第{i + 1}行"
                row_combo.addItem(f"第{i + 1}行：{label}", userData=i)
            row_widget.show()
        else:
            row_widget.hide()

    def _add_muted_hint(self, layout: QVBoxLayout, text: str) -> list[CheckBox]:
        label = BodyLabel(text, self)
        apply_muted_text_color(label, subtle=True)
        layout.addWidget(label)
        return []

    def _render_option_checks(
        self,
        layout: QVBoxLayout,
        selected_indices: list[int],
        question_num: int | None,
        row_index: int | None,
        empty_hint: str,
    ) -> list[CheckBox]:
        clear_layout(layout)
        if not question_num:
            return self._add_muted_hint(layout, empty_hint)
        info = self._question_map.get(question_num) or {}
        if normalize_question_type_code(info.get("type_code")) == "6" and row_index is None:
            return self._add_muted_hint(layout, "请先选择行")
        option_texts = (
            info.get("option_texts") if isinstance(info.get("option_texts"), list) else []
        )
        if not option_texts:
            return self._add_muted_hint(layout, "该题未解析到选项，无法配置条件规则")
        selected_set = set(selected_indices or [])
        checks: list[CheckBox] = []
        for idx, text in enumerate(option_texts):
            check = CheckBox(f"{idx + 1}. {str(text or '').strip() or f'选项{idx + 1}'}", self)
            check.setChecked(idx in selected_set)
            layout.addWidget(check)
            checks.append(check)
        return checks

    def _warn(self, message: str) -> None:
        InfoBar.warning("", message, parent=self, position=InfoBarPosition.TOP, duration=2200)

    def _on_confirm_clicked(self) -> None:
        if rule := self._build_rule():
            self._result_rule = rule
            self.accept()

    def _build_rule(self) -> dict[str, Any] | None:
        cond_num = self._combo_int_data(self.condition_question_combo, min_val=1)
        tgt_num = self._combo_int_data(self.target_question_combo, min_val=1)
        if not cond_num:
            self._warn("请先选择条件题目")
            return None
        if not tgt_num:
            self._warn("请先选择目标题目")
            return None
        if cond_num == tgt_num:
            self._warn("条件题目和目标题目不能是同一题")
            return None
        if cond_num >= tgt_num:
            self._warn("仅支持前置条件：条件题号必须小于目标题号")
            return None

        for num, err in ((cond_num, "条件题目类型不支持"), (tgt_num, "目标题目类型不支持")):
            info = self._question_map.get(num)
            if (
                not info
                or normalize_question_type_code(info.get("type_code"))
                not in ALLOWED_RULE_TYPE_CODES
            ):
                self._warn(err)
                return None

        cond_row = (
            self._combo_int_data(self.condition_row_combo, min_val=0)
            if self._is_matrix_question(cond_num)
            else None
        )
        if self._is_matrix_question(cond_num) and cond_row is None:
            self._warn("请先选择条件行")
            return None
        tgt_row = (
            self._combo_int_data(self.target_row_combo, min_val=0)
            if self._is_matrix_question(tgt_num)
            else None
        )
        if self._is_matrix_question(tgt_num) and tgt_row is None:
            self._warn("请先选择目标行")
            return None

        cond_indices = [i for i, c in enumerate(self._condition_checks) if c.isChecked()]
        if not cond_indices:
            self._warn("请至少勾选一个条件选项")
            return None
        tgt_indices = [i for i, c in enumerate(self._target_checks) if c.isChecked()]
        if not tgt_indices:
            self._warn("请至少勾选一个目标选项")
            return None

        rule_id = (
            str(self._rule_data.get("id") or "").strip()
            if isinstance(self._rule_data, dict)
            else ""
        ) or uuid.uuid4().hex
        rule: dict[str, Any] = {
            "id": rule_id,
            "condition_question_num": cond_num,
            "condition_mode": "not_selected"
            if self.condition_not_selected_radio.isChecked()
            else "selected",
            "condition_option_indices": cond_indices,
            "target_question_num": tgt_num,
            "action_mode": "must_not_select"
            if self.must_not_select_radio.isChecked()
            else "must_select",
            "target_option_indices": tgt_indices,
        }
        if cond_row is not None:
            rule["condition_row_index"] = cond_row
        if tgt_row is not None:
            rule["target_row_index"] = tgt_row
        return normalize_rule_dict(rule)

    def get_rule(self) -> dict[str, Any] | None:
        return copy.deepcopy(self._result_rule)


__all__ = [
    "ACTION_MODE_LABELS",
    "ALLOWED_RULE_TYPE_CODES",
    "CONDITION_MODE_LABELS",
    "RULE_TYPE_CODE_LABELS",
    "ConditionRuleDialog",
    "build_question_label",
    "normalize_question_type_code",
    "to_int",
    "to_int_list",
]
