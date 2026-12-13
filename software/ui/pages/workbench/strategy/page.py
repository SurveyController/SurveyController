from __future__ import annotations

import copy
from collections.abc import Sequence
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QStackedWidget, QWidget
from qfluentwidgets import (
    HorizontalSeparator,
    InfoBarPosition,
    MessageBox,
    PrimaryPushButton,
    ScrollArea,
    SegmentedWidget,
    TableWidget,
)
from surveycore.core.questions.consistency import sanitize_answer_rules
from surveycore.providers.contracts import SurveyQuestionMeta, ensure_survey_question_metas

from software.ui.helpers.message_bar import InfoBar
from software.ui.helpers.theme_style import (
    apply_segmented_item_style,
    apply_transparent_scroll_area,
    apply_transparent_stacked_widget,
    apply_transparent_surface,
)
from software.ui.pages.workbench.shared.layout_helpers import hbox, make_button, make_label, vbox
from software.ui.pages.workbench.shared.table_helpers import set_table_text

from .dimension_panel import DimensionGroupingPanel
from .rule_dialog import (
    ACTION_MODE_LABELS,
    ALLOWED_RULE_TYPE_CODES,
    CONDITION_MODE_LABELS,
    ConditionRuleDialog,
    build_question_label,
    normalize_question_type_code,
    to_int,
    to_int_list,
)


def _opt_row_index(raw: Any) -> int | None:
    if raw is None:
        return None
    val = to_int(raw, -1)
    return val if val >= 0 else None


class ConditionRulePanel(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rules: list[dict[str, Any]] = []
        self._questions_info: list[SurveyQuestionMeta] = []
        self._question_map: dict[int, SurveyQuestionMeta] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        hint_label = make_label(
            "适用于“选择了该选项，那么下一题就只能从这些选项中选”或“选择了该选项，那么下一题就不能从这些选项中选”的条件规则设置",
            self,
            word_wrap=True,
        )
        self.add_btn = make_button(
            "新增条件规则", self, cls=PrimaryPushButton, on_click=self._on_add_rule
        )
        self.edit_btn = make_button("编辑选中", self, on_click=self._on_edit_rule)
        self.del_btn = make_button("删除选中", self, on_click=self._on_delete_rule)

        self.table = TableWidget(self)
        self.table.setRowCount(0)
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(
            ["条件题目", "条件类型", "条件选项", "目标题目", "动作类型", "目标选项"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(TableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(TableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(420)
        header = self.table.horizontalHeader()
        for col, mode in enumerate(
            (
                header.ResizeMode.Stretch,
                header.ResizeMode.ResizeToContents,
                header.ResizeMode.Stretch,
                header.ResizeMode.Stretch,
                header.ResizeMode.ResizeToContents,
                header.ResizeMode.Stretch,
            )
        ):
            header.setSectionResizeMode(col, mode)
        self.table.doubleClicked.connect(lambda _idx: self._on_edit_rule())

        vbox(
            self,
            margins=0,
            spacing=12,
            items=(
                hint_label,
                hbox(items=(self.add_btn, self.edit_btn, self.del_btn, None)),
                (self.table, 1),
            ),
        )

    def set_questions_info(self, info: Sequence[SurveyQuestionMeta]) -> None:
        self._questions_info = ensure_survey_question_metas(info or [])
        self._question_map = {
            q_num: q for q in self._questions_info if (q_num := to_int(q.get("num"), 0)) > 0
        }
        self._rules = self._sanitize_rules(self._rules, show_removed_toast=True)
        self._refresh_table()

    def set_rules(self, rules: Sequence[dict[str, Any]]) -> None:
        self._rules = self._sanitize_rules(list(rules or []), show_removed_toast=True)
        self._refresh_table()

    def get_rules(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._rules)

    def _sanitize_rules(
        self, rules: list[dict[str, Any]], show_removed_toast: bool = False
    ) -> list[dict[str, Any]]:
        sanitized, stats = sanitize_answer_rules(rules or [], self._questions_info or None)
        if show_removed_toast and (count := int(stats.get("unsupported", 0))):
            self._toast(f"已自动移除 {count} 条不再支持的条件规则", "warning")
        return sanitized

    def _toast(self, message: str, level: str = "warning") -> None:
        fn = {"error": InfoBar.error, "success": InfoBar.success}.get(level, InfoBar.warning)
        fn(
            "",
            message,
            parent=self.window() or self,
            position=InfoBarPosition.TOP,
            duration=1800 if level == "success" else 2200,
        )

    def _selected_rows(self) -> list[int]:
        sel = self.table.selectionModel()
        return sorted({idx.row() for idx in sel.selectedRows()}) if sel is not None else []

    def _on_add_rule(self) -> None:
        selectable = [
            q
            for q in self._questions_info
            if normalize_question_type_code(q.get("type_code")) in ALLOWED_RULE_TYPE_CODES
        ]
        if len(selectable) < 2:
            self._toast(
                "当前问卷可用题目不足（需要至少 2 道单选/多选/量表/评价/矩阵题）", "warning"
            )
            return
        dialog = ConditionRuleDialog(self._questions_info, parent=self.window() or self)
        if dialog.exec() == ConditionRuleDialog.DialogCode.Accepted and (rule := dialog.get_rule()):
            self._rules.append(rule)
            self._refresh_table()
            self.changed.emit()

    def _on_edit_rule(self) -> None:
        rows = self._selected_rows()
        if not rows:
            self._toast("请先选择要编辑的条件规则", "warning")
            return
        if len(rows) > 1:
            self._toast("一次只能编辑一条条件规则", "warning")
            return
        row = rows[0]
        if not (0 <= row < len(self._rules)):
            return
        dialog = ConditionRuleDialog(
            self._questions_info, parent=self.window() or self, rule_data=self._rules[row]
        )
        if dialog.exec() == ConditionRuleDialog.DialogCode.Accepted and (rule := dialog.get_rule()):
            self._rules[row] = rule
            self._refresh_table()
            self.changed.emit()

    def _on_delete_rule(self) -> None:
        rows = self._selected_rows()
        if not rows:
            self._toast("请先选择要删除的条件规则", "warning")
            return
        msg = MessageBox(
            "确认删除",
            f"确定要删除选中的 {len(rows)} 条条件规则吗？此操作不可撤销。",
            self.window() or self,
        )
        msg.yesButton.setText("确认删除")
        msg.cancelButton.setText("取消")
        if not msg.exec():
            return
        for row in sorted(rows, reverse=True):
            if 0 <= row < len(self._rules):
                self._rules.pop(row)
        self._refresh_table()
        self.changed.emit()

    def _question_label_by_num(self, question_num: int, row_index: int | None = None) -> str:
        info = self._question_map.get(question_num)
        if not info:
            return f"第{question_num}题（题目不存在）"
        base = build_question_label(info)
        if row_index is None:
            return base
        row_texts = info.get("row_texts") if isinstance(info.get("row_texts"), list) else []
        row_label = (
            str(row_texts[row_index] or "").strip() if row_index < len(row_texts) else ""
        ) or f"第{row_index + 1}行"
        return f"{base} / {row_label}"

    def _option_label_text(self, question_num: int, option_indices: list[int]) -> str:
        if not option_indices:
            return "-"
        info = self._question_map.get(question_num) or {}
        raw_texts = info.get("option_texts")
        opt_texts: list[Any] = raw_texts if isinstance(raw_texts, list) else []
        return "；".join(
            f"{idx + 1}. {str(opt_texts[idx] or '').strip() or f'选项{idx + 1}'}"
            if isinstance(idx, int) and 0 <= idx < len(opt_texts)
            else f"{idx + 1}"
            for idx in option_indices
        )

    def _refresh_table(self) -> None:
        prev_updates, prev_sorting = self.table.updatesEnabled(), self.table.isSortingEnabled()
        self.table.setUpdatesEnabled(False)
        self.table.setSortingEnabled(False)
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(len(self._rules))
            for row, rule in enumerate(self._rules):
                c_num = to_int(rule.get("condition_question_num"), 0)
                t_num = to_int(rule.get("target_question_num"), 0)
                c_mode = str(rule.get("condition_mode") or "selected").strip()
                a_mode = str(rule.get("action_mode") or "must_select").strip()
                cells = (
                    self._question_label_by_num(
                        c_num, _opt_row_index(rule.get("condition_row_index"))
                    ),
                    CONDITION_MODE_LABELS.get(c_mode, c_mode),
                    self._option_label_text(
                        c_num, to_int_list(rule.get("condition_option_indices"))
                    ),
                    self._question_label_by_num(
                        t_num, _opt_row_index(rule.get("target_row_index"))
                    ),
                    ACTION_MODE_LABELS.get(a_mode, a_mode),
                    self._option_label_text(t_num, to_int_list(rule.get("target_option_indices"))),
                )
                for col, text in enumerate(cells):
                    set_table_text(self.table, row, col, text)
        finally:
            self.table.blockSignals(False)
            self.table.setSortingEnabled(prev_sorting)
            self.table.setUpdatesEnabled(prev_updates)


class QuestionStrategyPage(ScrollArea):
    strategyChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = QWidget(self)
        apply_transparent_surface(self.view)
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        apply_transparent_scroll_area(self)
        self._build_ui()

    def _build_ui(self) -> None:
        self.segmented = SegmentedWidget(self.view)
        self.segmented.addItem(routeKey="rules", text="条件规则")
        self.segmented.addItem(routeKey="dimensions", text="维度分组")
        self.segmented.setFixedHeight(34)
        self.segmented.setItemFontSize(14)
        apply_segmented_item_style(self.segmented)
        self.section_separator = HorizontalSeparator(self.view)

        self.stack = QStackedWidget(self.view)
        apply_transparent_stacked_widget(self.stack)
        self.rule_panel = ConditionRulePanel(self.stack)
        self.dimension_panel = DimensionGroupingPanel(self.stack)
        self.stack.addWidget(self.rule_panel)
        self.stack.addWidget(self.dimension_panel)
        vbox(
            self.view,
            margins=(0, 4, 0, 0),
            spacing=10,
            items=(hbox(items=(self.segmented, None)), self.section_separator, (self.stack, 1)),
        )

        self.segmented.currentItemChanged.connect(self._on_segment_changed)
        self.rule_panel.changed.connect(self.strategyChanged.emit)
        self.dimension_panel.changed.connect(self.strategyChanged.emit)
        self.segmented.setCurrentItem("rules")
        self.stack.setCurrentWidget(self.rule_panel)

    def _on_segment_changed(self, route_key: str) -> None:
        self.stack.setCurrentWidget(
            self.dimension_panel if route_key == "dimensions" else self.rule_panel
        )

    def set_questions_info(self, info: Sequence[SurveyQuestionMeta]) -> None:
        questions = ensure_survey_question_metas(info or [])
        self.rule_panel.set_questions_info(questions)
        self.dimension_panel.set_entries(self.dimension_panel._entries, questions)

    def set_entries(
        self, entries: Sequence[Any], info: Sequence[SurveyQuestionMeta] | None = None
    ) -> None:
        self.dimension_panel.set_entries(entries, info)

    def get_entries(self) -> list[Any]:
        return copy.deepcopy(self.dimension_panel._entries)

    def set_rules(self, rules: Sequence[dict[str, Any]]) -> None:
        self.rule_panel.set_rules(rules)

    def get_rules(self) -> list[dict[str, Any]]:
        return self.rule_panel.get_rules()

    def set_dimension_groups(self, groups: Sequence[Any]) -> None:
        self.dimension_panel.set_dimension_groups(groups)

    def get_dimension_groups(self) -> list[str]:
        return self.dimension_panel.get_dimension_groups()
