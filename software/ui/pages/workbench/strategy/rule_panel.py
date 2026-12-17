from __future__ import annotations

import copy
import uuid
from collections.abc import Sequence
from typing import Any

from PySide6.QtCore import QRect, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QListWidgetItem, QSizePolicy, QStackedWidget, QWidget
from qfluentwidgets import (
    CaptionLabel,
    CardWidget,
    ComboBox,
    FlowLayout,
    FluentIcon,
    IconWidget,
    InfoBadge,
    InfoBarPosition,
    ListWidget,
    MessageBox,
    PillPushButton,
    PrimaryPushButton,
    PushButton,
    SegmentedWidget,
    SimpleCardWidget,
    SmoothScrollArea,
)
from surveycore.core.questions.consistency import normalize_rule_dict, sanitize_answer_rules
from surveycore.providers.contracts import SurveyQuestionMeta, ensure_survey_question_metas

from software.ui.helpers.message_bar import InfoBar
from software.ui.helpers.theme_style import (
    apply_accent_text_color,
    apply_muted_text_color,
    apply_transparent_scroll_area,
    apply_transparent_stacked_widget,
    apply_transparent_surface,
)
from software.ui.pages.workbench.shared.layout_helpers import hbox, make_button, vbox

from .utils import (
    ACTION_MODE_LABELS,
    ALLOWED_RULE_TYPE_CODES,
    CONDITION_MODE_LABELS,
    build_question_label,
    build_short_question_label,
    format_option_summary,
    format_rule_summary,
    normalize_question_type_code,
    to_int,
    to_int_list,
    to_optional_nonneg_int,
)


def _clear_flow_layout(layout: FlowLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            continue
        widget = item if isinstance(item, QWidget) else item.widget()
        if widget is not None:
            widget.hide()
            widget.deleteLater()


def _truncate_pill_text(text: str, limit: int = 24) -> str:
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


class ConditionRulePanel(QWidget):
    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rules: list[dict[str, Any]] = []
        self._questions_info: list[SurveyQuestionMeta] = []
        self._question_map: dict[int, SurveyQuestionMeta] = {}
        self._eligible_questions: list[SurveyQuestionMeta] = []
        self._editing_index: int | None = None
        self._condition_pills: list[PillPushButton] = []
        self._target_pills: list[PillPushButton] = []
        apply_transparent_surface(self)
        self._build_ui()
        self._bind_events()
        self._sync_editor_availability()

    def _build_ui(self) -> None:
        self.list_card = SimpleCardWidget(self)
        self.list_card.setFixedWidth(308)

        self.count_label = CaptionLabel("0 条规则", self.list_card)
        apply_muted_text_color(self.count_label)
        self.new_btn = make_button(
            "新建",
            self.list_card,
            icon=FluentIcon.ADD,
            cls=PrimaryPushButton,
            on_click=self._on_new_rule,
        )
        self.new_btn.setFixedHeight(32)

        self.list_stack = QStackedWidget(self.list_card)
        apply_transparent_stacked_widget(self.list_stack)

        self.rule_list = ListWidget(self.list_stack)
        self.rule_list.setWordWrap(True)
        self.rule_list.setSpacing(4)

        self.list_empty_host = QWidget(self.list_stack)
        apply_transparent_surface(self.list_empty_host)
        empty_label = CaptionLabel("暂无规则，在右侧直接配置后点击添加", self.list_empty_host)
        empty_label.setWordWrap(True)
        empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        apply_muted_text_color(empty_label, subtle=True)
        vbox(self.list_empty_host, margins=12, items=(None, empty_label, None))

        self.list_stack.addWidget(self.list_empty_host)
        self.list_stack.addWidget(self.rule_list)
        self.list_stack.setCurrentWidget(self.list_empty_host)

        align_v = Qt.AlignmentFlag.AlignVCenter
        vbox(
            self.list_card,
            margins=(14, 14, 14, 14),
            spacing=10,
            items=(
                hbox(
                    margins=0,
                    spacing=8,
                    items=((self.count_label, 0, align_v), None, (self.new_btn, 0, align_v)),
                ),
                (self.list_stack, 1),
            ),
        )

        self.editor_card = SimpleCardWidget(self)
        self.editor_stack = QStackedWidget(self.editor_card)
        apply_transparent_stacked_widget(self.editor_stack)

        self.unavailable_host = QWidget(self.editor_stack)
        apply_transparent_surface(self.unavailable_host)
        unavailable_label = CaptionLabel(
            "当前问卷可用题目不足（需至少 2 道单选、多选、量表、评价或矩阵题）",
            self.unavailable_host,
        )
        unavailable_label.setWordWrap(True)
        unavailable_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        apply_muted_text_color(unavailable_label, subtle=True)
        vbox(self.unavailable_host, margins=24, items=(None, unavailable_label, None))

        self.editor_host = QWidget(self.editor_stack)
        apply_transparent_surface(self.editor_host)

        self.editor_scroll = SmoothScrollArea(self.editor_host)
        self.editor_scroll.setWidgetResizable(True)
        apply_transparent_scroll_area(self.editor_scroll)
        self.editor_inner = QWidget(self.editor_scroll)
        apply_transparent_surface(self.editor_inner)
        self.editor_scroll.setWidget(self.editor_inner)

        self.condition_card = self._build_clause_card(side="condition")
        self.action_card = self._build_clause_card(side="target")

        arrow_icon = IconWidget(FluentIcon.DOWN, self.editor_inner)
        arrow_icon.setFixedSize(QSize(16, 16))
        arrow_row = hbox(margins=0, spacing=0, items=(None, arrow_icon, None))

        vbox(
            self.editor_inner,
            margins=(0, 0, 4, 0),
            spacing=10,
            items=(self.condition_card, arrow_row, self.action_card, None),
        )

        self.preview_label = CaptionLabel("", self.editor_host)
        self.preview_label.setWordWrap(True)
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        apply_muted_text_color(self.preview_label)

        self.delete_btn = make_button(
            "删除",
            self.editor_host,
            icon=FluentIcon.DELETE,
            cls=PushButton,
            on_click=self._on_delete_current,
        )
        self.delete_btn.setFixedHeight(34)
        self.delete_btn.hide()

        self.save_btn = make_button(
            "添加规则",
            self.editor_host,
            icon=FluentIcon.ADD,
            cls=PrimaryPushButton,
            on_click=self._on_save_rule,
        )
        self.save_btn.setFixedHeight(34)

        vbox(
            self.editor_host,
            margins=0,
            spacing=12,
            items=(
                (self.editor_scroll, 1),
                hbox(
                    margins=0,
                    spacing=10,
                    items=(
                        (self.preview_label, 1, align_v),
                        (self.delete_btn, 0, align_v),
                        (self.save_btn, 0, align_v),
                    ),
                ),
            ),
        )

        self.editor_stack.addWidget(self.unavailable_host)
        self.editor_stack.addWidget(self.editor_host)
        vbox(self.editor_card, margins=(16, 16, 16, 14), spacing=0, items=((self.editor_stack, 1),))

        hbox(self, margins=0, spacing=12, items=(self.list_card, (self.editor_card, 1)))

    def _build_clause_card(self, *, side: str) -> CardWidget:
        card = CardWidget(self.editor_inner)
        is_condition = side == "condition"
        badge = (
            InfoBadge.attension("如果", parent=card)
            if is_condition
            else InfoBadge.success("那么", parent=card)
        )

        q_combo = ComboBox(card)
        q_combo.setPlaceholderText("选择前置题目" if is_condition else "选择后续题目")
        q_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        mode_seg = SegmentedWidget(card)
        mode_seg.setFixedHeight(30)
        if is_condition:
            mode_seg.addItem(routeKey="selected", text="选了")
            mode_seg.addItem(routeKey="not_selected", text="没选")
            mode_seg.setCurrentItem("selected")
        else:
            mode_seg.addItem(routeKey="must_select", text="只能选")
            mode_seg.addItem(routeKey="must_not_select", text="不能选")
            mode_seg.setCurrentItem("must_select")

        row_host = QWidget(card)
        apply_transparent_surface(row_host)
        row_label = CaptionLabel("矩阵行", row_host)
        apply_muted_text_color(row_label)
        row_combo = ComboBox(row_host)
        row_combo.setPlaceholderText("选择矩阵行")
        row_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        hbox(
            row_host,
            margins=0,
            spacing=8,
            items=((row_label, 0, Qt.AlignmentFlag.AlignVCenter), (row_combo, 1)),
        )
        row_host.hide()

        options_host = QWidget(card)
        apply_transparent_surface(options_host)
        options_flow = FlowLayout(options_host, needAni=False)
        options_flow.setContentsMargins(0, 2, 0, 2)
        options_flow.setHorizontalSpacing(8)
        options_flow.setVerticalSpacing(8)

        align_v = Qt.AlignmentFlag.AlignVCenter
        vbox(
            card,
            margins=(14, 14, 14, 14),
            spacing=10,
            items=(
                hbox(
                    margins=0,
                    spacing=10,
                    items=((badge, 0, align_v), (q_combo, 1, align_v), (mode_seg, 0, align_v)),
                ),
                row_host,
                options_host,
            ),
        )

        if is_condition:
            self.condition_question_combo = q_combo
            self.condition_mode_seg = mode_seg
            self.condition_row_host = row_host
            self.condition_row_combo = row_combo
            self.condition_options_host = options_host
            self.condition_options_flow = options_flow
        else:
            self.target_question_combo = q_combo
            self.action_mode_seg = mode_seg
            self.target_row_host = row_host
            self.target_row_combo = row_combo
            self.target_options_host = options_host
            self.target_options_flow = options_flow
        return card

    def _bind_events(self) -> None:
        self.rule_list.currentRowChanged.connect(self._on_rule_selected)
        self.condition_question_combo.currentIndexChanged.connect(
            self._on_condition_question_changed
        )
        self.condition_row_combo.currentIndexChanged.connect(
            lambda: self._render_side_options("condition", [])
        )
        self.target_question_combo.currentIndexChanged.connect(self._on_target_question_changed)
        self.target_row_combo.currentIndexChanged.connect(
            lambda: self._render_side_options("target", [])
        )
        self.condition_mode_seg.currentItemChanged.connect(lambda _k: self._refresh_preview())
        self.action_mode_seg.currentItemChanged.connect(lambda _k: self._refresh_preview())

    def set_questions_info(self, info: Sequence[SurveyQuestionMeta]) -> None:
        self._questions_info = ensure_survey_question_metas(info or [])
        self._question_map = {
            q_num: q for q in self._questions_info if (q_num := to_int(q.get("num"), 0)) > 0
        }
        self._eligible_questions = sorted(
            [
                q
                for q in self._question_map.values()
                if normalize_question_type_code(q.get("type_code")) in ALLOWED_RULE_TYPE_CODES
            ],
            key=lambda item: to_int(item.get("num"), 0),
        )
        self._rules = self._sanitize_rules(self._rules, show_removed_toast=True)
        self._refill_condition_questions()
        self._sync_editor_availability()
        self._refresh_rule_list()

    def set_rules(self, rules: Sequence[dict[str, Any]]) -> None:
        self._rules = self._sanitize_rules(list(rules or []), show_removed_toast=True)
        self._editing_index = None
        self._refresh_rule_list()
        if self._rules:
            self.rule_list.setCurrentRow(0)
        else:
            self._reset_editor_for_new()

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

    def _sync_editor_availability(self) -> None:
        available = len(self._eligible_questions) >= 2
        self.editor_stack.setCurrentWidget(self.editor_host if available else self.unavailable_host)
        self.new_btn.setEnabled(available)
        if available and self._editing_index is None:
            self._reset_editor_for_new()

    def _refresh_rule_list(self) -> None:
        prev_index = self._editing_index
        fm = QFontMetrics(self.rule_list.font())
        wrap_width = max(180, self.list_card.width() - 56)
        wrap_flags = int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft)
        with QSignalBlocker(self.rule_list):
            self.rule_list.clear()
            for rule in self._rules:
                line1, line2 = format_rule_summary(rule, self._question_map)
                full_text = f"{line1}\n{line2}"
                item = QListWidgetItem(full_text)
                item.setToolTip(full_text)
                text_height = fm.boundingRect(
                    QRect(0, 0, wrap_width, 10000), wrap_flags, full_text
                ).height()
                item.setSizeHint(QSize(0, max(54, text_height + 20)))
                self.rule_list.addItem(item)
            if prev_index is not None and 0 <= prev_index < len(self._rules):
                self.rule_list.setCurrentRow(prev_index)
            else:
                self.rule_list.setCurrentRow(-1)
                self._editing_index = None

        self.count_label.setText(f"{len(self._rules)} 条规则")
        self.list_stack.setCurrentWidget(self.rule_list if self._rules else self.list_empty_host)

    def _refill_condition_questions(self) -> None:
        with QSignalBlocker(self.condition_question_combo):
            self.condition_question_combo.clear()
            self.condition_question_combo.addItem("选择前置题目", userData=None)
            for question in self._eligible_questions[:-1]:
                self.condition_question_combo.addItem(
                    build_question_label(question),
                    userData=to_int(question.get("num"), 0),
                )
            self.condition_question_combo.setCurrentIndex(0)

    def _refill_target_questions(
        self, cond_num: int | None, preserve_target: int | None = None
    ) -> None:
        with QSignalBlocker(self.target_question_combo):
            self.target_question_combo.clear()
            self.target_question_combo.addItem("选择后续题目", userData=None)
            if cond_num is not None:
                for question in self._eligible_questions:
                    q_num = to_int(question.get("num"), 0)
                    if q_num > cond_num:
                        self.target_question_combo.addItem(
                            build_question_label(question),
                            userData=q_num,
                        )
            target_idx = 0
            if preserve_target is not None:
                found = self.target_question_combo.findData(preserve_target)
                if found > 0:
                    target_idx = found
            elif self.target_question_combo.count() > 1:
                target_idx = 1
            self.target_question_combo.setCurrentIndex(target_idx)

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
        self,
        question_num: int | None,
        row_host: QWidget,
        row_combo: ComboBox,
        selected_row: int | None = None,
    ) -> None:
        with QSignalBlocker(row_combo):
            row_combo.clear()
            if question_num is not None and self._is_matrix_question(question_num):
                raw_rows = (self._question_map.get(question_num) or {}).get("row_texts")
                row_combo.addItem("选择矩阵行", userData=None)
                for i, text in enumerate(raw_rows if isinstance(raw_rows, list) else []):
                    label = str(text or "").strip() or f"第{i + 1}行"
                    row_combo.addItem(f"第{i + 1}行：{label}", userData=i)
                if selected_row is not None and (found := row_combo.findData(selected_row)) > 0:
                    row_combo.setCurrentIndex(found)
                elif row_combo.count() == 2:
                    row_combo.setCurrentIndex(1)
                else:
                    row_combo.setCurrentIndex(0)
                row_host.show()
            else:
                row_host.hide()

    def _render_side_options(self, side: str, selected_indices: list[int]) -> None:
        is_condition = side == "condition"
        q_combo = self.condition_question_combo if is_condition else self.target_question_combo
        row_combo = self.condition_row_combo if is_condition else self.target_row_combo
        options_host = self.condition_options_host if is_condition else self.target_options_host
        options_flow = self.condition_options_flow if is_condition else self.target_options_flow

        q_num = self._combo_int_data(q_combo, min_val=1)
        row_idx = (
            self._combo_int_data(row_combo, min_val=0) if self._is_matrix_question(q_num) else None
        )

        _clear_flow_layout(options_flow)
        pills: list[PillPushButton] = []

        if not q_num:
            hint = CaptionLabel("选择题目后点选选项", options_host)
            apply_muted_text_color(hint, subtle=True)
            options_flow.addWidget(hint)
        elif self._is_matrix_question(q_num) and row_idx is None:
            hint = CaptionLabel("选择矩阵行后点选选项", options_host)
            apply_muted_text_color(hint, subtle=True)
            options_flow.addWidget(hint)
        else:
            info = self._question_map.get(q_num) or {}
            raw_opts = info.get("option_texts")
            option_texts = raw_opts if isinstance(raw_opts, list) else []
            if not option_texts:
                hint = CaptionLabel("该题未解析到选项", options_host)
                apply_muted_text_color(hint, subtle=True)
                options_flow.addWidget(hint)
            else:
                selected_set = set(selected_indices)
                for idx, text in enumerate(option_texts):
                    full_label = f"{idx + 1}. {str(text or '').strip() or f'选项{idx + 1}'}"
                    pill = PillPushButton(_truncate_pill_text(full_label), options_host)
                    pill.setToolTip(full_label)
                    pill.setCheckable(True)
                    pill.setChecked(idx in selected_set)
                    pill.setFixedHeight(30)
                    pill.toggled.connect(lambda _checked: self._refresh_preview())
                    options_flow.addWidget(pill)
                    pills.append(pill)

        if is_condition:
            self._condition_pills = pills
        else:
            self._target_pills = pills
        options_host.adjustSize()
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        cond_num = self._combo_int_data(self.condition_question_combo, min_val=1)
        tgt_num = self._combo_int_data(self.target_question_combo, min_val=1)
        cond_row = (
            self._combo_int_data(self.condition_row_combo, min_val=0)
            if self._is_matrix_question(cond_num)
            else None
        )
        tgt_row = (
            self._combo_int_data(self.target_row_combo, min_val=0)
            if self._is_matrix_question(tgt_num)
            else None
        )
        cond_indices = [i for i, pill in enumerate(self._condition_pills) if pill.isChecked()]
        tgt_indices = [i for i, pill in enumerate(self._target_pills) if pill.isChecked()]

        if not cond_num:
            self.preview_label.setText("第 1 步：先选择「如果」对应的前置题目")
            apply_muted_text_color(self.preview_label)
            return
        if self._is_matrix_question(cond_num) and cond_row is None:
            self.preview_label.setText("请选择前置题的矩阵行")
            apply_muted_text_color(self.preview_label)
            return
        if not cond_indices:
            self.preview_label.setText("第 2 步：点选触发条件的前置选项")
            apply_muted_text_color(self.preview_label)
            return
        if not tgt_num:
            self.preview_label.setText("第 3 步：选择「那么」对应的后续题目")
            apply_muted_text_color(self.preview_label)
            return
        if self._is_matrix_question(tgt_num) and tgt_row is None:
            self.preview_label.setText("请选择后续题的矩阵行")
            apply_muted_text_color(self.preview_label)
            return
        if not tgt_indices:
            self.preview_label.setText("第 4 步：点选后续题受限制的选项")
            apply_muted_text_color(self.preview_label)
            return

        c_q = build_short_question_label(self._question_map, cond_num, cond_row)
        t_q = build_short_question_label(self._question_map, tgt_num, tgt_row)
        c_mode = CONDITION_MODE_LABELS.get(
            self.condition_mode_seg.currentRouteKey() or "selected", "选了"
        )
        a_mode = ACTION_MODE_LABELS.get(
            self.action_mode_seg.currentRouteKey() or "must_select", "只能选"
        )
        c_opts = format_option_summary(self._question_map, cond_num, cond_indices)
        t_opts = format_option_summary(self._question_map, tgt_num, tgt_indices)
        self.preview_label.setText(f"{c_q} {c_mode} {c_opts}  →  {t_q} {a_mode} {t_opts}")
        apply_accent_text_color(self.preview_label)

    def _on_condition_question_changed(self) -> None:
        cond_num = self._combo_int_data(self.condition_question_combo, min_val=1)
        prev_target = self._combo_int_data(self.target_question_combo, min_val=1)
        self._update_row_selector(cond_num, self.condition_row_host, self.condition_row_combo)
        self._render_side_options("condition", [])
        self._refill_target_questions(cond_num, preserve_target=prev_target)
        new_target = self._combo_int_data(self.target_question_combo, min_val=1)
        self._update_row_selector(new_target, self.target_row_host, self.target_row_combo)
        self._render_side_options("target", [])

    def _on_target_question_changed(self) -> None:
        tgt_num = self._combo_int_data(self.target_question_combo, min_val=1)
        self._update_row_selector(tgt_num, self.target_row_host, self.target_row_combo)
        self._render_side_options("target", [])

    def _on_new_rule(self) -> None:
        self._editing_index = None
        with QSignalBlocker(self.rule_list):
            self.rule_list.setCurrentRow(-1)
        self._reset_editor_for_new()

    def _reset_editor_for_new(self) -> None:
        self._editing_index = None
        self.delete_btn.hide()
        self.save_btn.setText("添加规则")
        self.save_btn.setIcon(FluentIcon.ADD)
        with QSignalBlocker(self.condition_question_combo):
            self.condition_question_combo.setCurrentIndex(0)
        self.condition_mode_seg.setCurrentItem("selected")
        self.action_mode_seg.setCurrentItem("must_select")
        self._update_row_selector(None, self.condition_row_host, self.condition_row_combo)
        self._refill_target_questions(None)
        self._update_row_selector(None, self.target_row_host, self.target_row_combo)
        self._render_side_options("condition", [])
        self._render_side_options("target", [])

    def _on_rule_selected(self, row: int) -> None:
        if not (0 <= row < len(self._rules)):
            self._reset_editor_for_new()
            return
        self._editing_index = row
        self._load_rule_into_editor(self._rules[row])

    def _load_rule_into_editor(self, rule: dict[str, Any]) -> None:
        self.delete_btn.show()
        self.save_btn.setText("保存修改")
        self.save_btn.setIcon(FluentIcon.ACCEPT)

        cond_num = to_int(rule.get("condition_question_num"), -1)
        tgt_num = to_int(rule.get("target_question_num"), -1)
        cond_row = to_optional_nonneg_int(rule.get("condition_row_index"))
        tgt_row = to_optional_nonneg_int(rule.get("target_row_index"))

        with QSignalBlocker(self.condition_question_combo):
            idx = self.condition_question_combo.findData(cond_num)
            self.condition_question_combo.setCurrentIndex(idx if idx > 0 else 0)
        self._update_row_selector(
            cond_num if cond_num > 0 else None,
            self.condition_row_host,
            self.condition_row_combo,
            selected_row=cond_row,
        )
        self._refill_target_questions(cond_num if cond_num > 0 else None, preserve_target=tgt_num)
        self._update_row_selector(
            tgt_num if tgt_num > 0 else None,
            self.target_row_host,
            self.target_row_combo,
            selected_row=tgt_row,
        )

        cond_mode = str(rule.get("condition_mode") or "selected").strip()
        self.condition_mode_seg.setCurrentItem(
            "not_selected" if cond_mode == "not_selected" else "selected"
        )
        act_mode = str(rule.get("action_mode") or "must_select").strip()
        self.action_mode_seg.setCurrentItem(
            "must_not_select" if act_mode == "must_not_select" else "must_select"
        )

        self._render_side_options("condition", to_int_list(rule.get("condition_option_indices")))
        self._render_side_options("target", to_int_list(rule.get("target_option_indices")))

    def _build_rule_from_editor(self) -> dict[str, Any] | None:
        cond_num = self._combo_int_data(self.condition_question_combo, min_val=1)
        tgt_num = self._combo_int_data(self.target_question_combo, min_val=1)
        if not cond_num:
            self._toast("请先选择前置题目")
            return None
        if not tgt_num:
            self._toast("请先选择后续题目")
            return None
        if cond_num >= tgt_num:
            self._toast("前置题号必须小于后续题号")
            return None

        cond_row = (
            self._combo_int_data(self.condition_row_combo, min_val=0)
            if self._is_matrix_question(cond_num)
            else None
        )
        if self._is_matrix_question(cond_num) and cond_row is None:
            self._toast("请先选择前置矩阵行")
            return None

        tgt_row = (
            self._combo_int_data(self.target_row_combo, min_val=0)
            if self._is_matrix_question(tgt_num)
            else None
        )
        if self._is_matrix_question(tgt_num) and tgt_row is None:
            self._toast("请先选择后续矩阵行")
            return None

        cond_indices = [i for i, pill in enumerate(self._condition_pills) if pill.isChecked()]
        if not cond_indices:
            self._toast("请至少点选一个前置选项")
            return None

        tgt_indices = [i for i, pill in enumerate(self._target_pills) if pill.isChecked()]
        if not tgt_indices:
            self._toast("请至少点选一个后续选项")
            return None

        existing = (
            self._rules[self._editing_index]
            if self._editing_index is not None and 0 <= self._editing_index < len(self._rules)
            else None
        )
        rule_id = str(existing.get("id") or "").strip() if existing else uuid.uuid4().hex
        rule: dict[str, Any] = {
            "id": rule_id,
            "condition_question_num": cond_num,
            "condition_mode": self.condition_mode_seg.currentRouteKey() or "selected",
            "condition_option_indices": cond_indices,
            "target_question_num": tgt_num,
            "action_mode": self.action_mode_seg.currentRouteKey() or "must_select",
            "target_option_indices": tgt_indices,
        }
        if cond_row is not None:
            rule["condition_row_index"] = cond_row
        if tgt_row is not None:
            rule["target_row_index"] = tgt_row
        return normalize_rule_dict(rule)

    def _on_save_rule(self) -> None:
        rule = self._build_rule_from_editor()
        if not rule:
            return
        if self._editing_index is not None and 0 <= self._editing_index < len(self._rules):
            self._rules[self._editing_index] = rule
            target_row = self._editing_index
        else:
            self._rules.append(rule)
            target_row = len(self._rules) - 1
            self._editing_index = target_row
        self._refresh_rule_list()
        self.rule_list.setCurrentRow(target_row)
        self.changed.emit()

    def _on_delete_current(self) -> None:
        if self._editing_index is None or not (0 <= self._editing_index < len(self._rules)):
            return
        box = MessageBox(
            "确认删除",
            "确定要删除这条条件规则吗？",
            self.window() or self,
        )
        box.yesButton.setText("删除")
        box.cancelButton.setText("取消")
        if not box.exec():
            return
        removed = self._editing_index
        self._rules.pop(removed)
        self._editing_index = None
        self._refresh_rule_list()
        if self._rules:
            self.rule_list.setCurrentRow(min(removed, len(self._rules) - 1))
        else:
            self._reset_editor_for_new()
        self.changed.emit()
