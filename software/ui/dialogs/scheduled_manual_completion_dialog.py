from __future__ import annotations

import copy
import re
from typing import Callable, Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    CheckBox,
    ComboBox,
    FluentIcon,
    InfoBar,
    InfoBarPosition,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    RadioButton,
    ScrollArea,
    StrongBodyLabel,
    SubtitleLabel,
)
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.scheduled_prefill import ScheduledPrefillMatchItem, ScheduledPrefillMatchReport
from software.ui.helpers.theme_style import (
    apply_transparent_scroll_area,
    apply_transparent_surface,
)

_LOCATION_SPLIT_RE = re.compile(r"[/\\\-\s,，]+")


class ScheduledManualCompletionDialog(QDialog):
    """定时抢填开放瞬间存在未匹配/歧义题目时的快速手动补全窗口。"""

    def __init__(
        self,
        *,
        survey_title: str,
        questions_info: Sequence[SurveyQuestionMeta],
        entries: Sequence[QuestionEntry],
        report: ScheduledPrefillMatchReport,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._survey_title = str(survey_title or "定时抢填问卷").strip()
        self._questions_by_num: dict[int, SurveyQuestionMeta] = {
            int(getattr(q, "num", 0) or 0): q for q in questions_info
        }
        self._entries_by_num: dict[int, QuestionEntry] = {
            int(getattr(e, "question_num", 0) or 0): copy.deepcopy(e) for e in entries
        }
        self._report = report
        self._pending_items: list[ScheduledPrefillMatchItem] = list(report.pending_items)
        self._collectors: list[tuple[int, Callable[[], tuple[bool, str]]]] = []
        self._updated_entries: list[QuestionEntry] = []

        self.setWindowTitle("定时抢填 · 快速补全剩余题目")
        self.setMinimumSize(640, 480)
        self.resize(720, 580)
        self.setModal(False)
        self._build_ui()
        self._bind_shortcuts()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        header_layout = QVBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(4)
        self.title_label = SubtitleLabel(f"问卷已开放：{self._survey_title}", self)
        self.summary_label = CaptionLabel(
            f"已自动预填 {self._report.matched_questions}/{self._report.total_questions} 题，"
            f"请快速补全以下 {len(self._pending_items)} 题后提交（支持 Ctrl+Enter 立即提交）",
            self,
        )
        header_layout.addWidget(self.title_label)
        header_layout.addWidget(self.summary_label)
        root.addLayout(header_layout)

        scroll = ScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content_host = QWidget(scroll)
        apply_transparent_surface(content_host)
        scroll.setWidget(content_host)
        apply_transparent_scroll_area(scroll)

        cards_layout = QVBoxLayout(content_host)
        cards_layout.setContentsMargins(2, 4, 8, 8)
        cards_layout.setSpacing(12)

        for item in self._pending_items:
            q_num = int(item.question_num)
            question = self._questions_by_num.get(q_num)
            entry = self._entries_by_num.get(q_num)
            if question is None or entry is None:
                continue
            card, collector = self._build_question_card(item, question, entry, content_host)
            cards_layout.addWidget(card)
            self._collectors.append((q_num, collector))

        cards_layout.addStretch(1)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 4, 0, 0)
        footer.setSpacing(10)

        self.skip_duration_checkbox = CheckBox("确认后立即提交（跳过剩余作答时长等待）", self)
        self.skip_duration_checkbox.setChecked(True)
        footer.addWidget(self.skip_duration_checkbox)
        footer.addStretch(1)

        self.cancel_btn = PushButton("取消提交", self)
        self.cancel_btn.setFixedHeight(36)
        self.cancel_btn.clicked.connect(self.reject)
        footer.addWidget(self.cancel_btn)

        self.submit_btn = PrimaryPushButton(FluentIcon.SEND, "确认并提交", self)
        self.submit_btn.setFixedHeight(36)
        self.submit_btn.clicked.connect(self._on_submit_clicked)
        footer.addWidget(self.submit_btn)
        root.addLayout(footer)

    def _bind_shortcuts(self) -> None:
        shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        shortcut.activated.connect(self._on_submit_clicked)
        shortcut_enter = QShortcut(QKeySequence("Ctrl+Enter"), self)
        shortcut_enter.activated.connect(self._on_submit_clicked)

    def _build_question_card(
        self,
        item: ScheduledPrefillMatchItem,
        question: SurveyQuestionMeta,
        entry: QuestionEntry,
        parent: QWidget,
    ) -> tuple[CardWidget, Callable[[], tuple[bool, str]]]:
        card = CardWidget(parent)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(8)

        title_text = str(
            question.title or item.question_title or f"第 {item.question_num} 题"
        ).strip()
        required_tag = " [必填]" if bool(getattr(question, "required", False)) else ""
        header_label = StrongBodyLabel(
            f"第 {item.question_num} 题 · {title_text}{required_tag}", card
        )
        header_label.setWordWrap(True)
        layout.addWidget(header_label)

        reason = (
            f"规则「{item.rule_keyword}」匹配失败：{item.error_detail}"
            if item.error_detail
            else "未命中预填规则，请手动填写"
        )
        reason_label = CaptionLabel(reason, card)
        reason_label.setWordWrap(True)
        layout.addWidget(reason_label)

        q_type = str(entry.question_type or item.question_type or "")
        option_texts = [str(opt or "") for opt in list(question.option_texts or [])]
        option_count = max(len(option_texts), int(entry.option_count or question.options or 0))
        fillable_set = {int(i) for i in list(question.fillable_options or []) if isinstance(i, int)}

        if bool(question.is_location) or bool(entry.is_location):
            line_edit = LineEdit(card)
            line_edit.setPlaceholderText("请输入省/市/区，例如：北京市/北京市/海淀区")
            if entry.location_parts:
                line_edit.setText("/".join(entry.location_parts))
            layout.addWidget(line_edit)

            def _collect_location() -> tuple[bool, str]:
                raw = line_edit.text().strip()
                parts = [p.strip() for p in _LOCATION_SPLIT_RE.split(raw) if p.strip()][:3]
                if not parts:
                    line_edit.setFocus()
                    return False, f"第 {item.question_num} 题请填写地区"
                entry.location_parts = parts
                entry.texts = [raw]
                return True, ""

            return card, _collect_location

        if q_type == "text":
            line_edit = LineEdit(card)
            line_edit.setPlaceholderText("请输入该题答案")
            layout.addWidget(line_edit)

            def _collect_text() -> tuple[bool, str]:
                val = line_edit.text().strip()
                if not val:
                    line_edit.setFocus()
                    return False, f"第 {item.question_num} 题请填写文本答案"
                entry.texts = [val]
                entry.text_random_mode = "none"
                entry.ai_enabled = False
                return True, ""

            return card, _collect_text

        if q_type == "multi_text":
            labels = [str(lbl or "") for lbl in list(question.text_input_labels or [])]
            blank_count = max(
                len(labels), int(question.text_inputs or 0), len(entry.texts or []), 1
            )
            existing_texts = list(entry.texts or [])
            editors: list[LineEdit] = []
            for idx in range(blank_count):
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(8)
                lbl_text = labels[idx] if idx < len(labels) and labels[idx] else f"填空 {idx + 1}"
                lbl = BodyLabel(lbl_text, card)
                lbl.setMinimumWidth(80)
                edit = LineEdit(card)
                edit.setPlaceholderText(f"请输入{lbl_text}")
                if idx < len(existing_texts) and existing_texts[idx]:
                    edit.setText(str(existing_texts[idx]))
                row.addWidget(lbl)
                row.addWidget(edit, 1)
                layout.addLayout(row)
                editors.append(edit)

            def _collect_multi_text() -> tuple[bool, str]:
                vals = [ed.text().strip() for ed in editors]
                for idx, val in enumerate(vals):
                    if not val:
                        editors[idx].setFocus()
                        return False, f"第 {item.question_num} 题第 {idx + 1} 空尚未填写"
                entry.texts = vals
                entry.ai_enabled = False
                entry.multi_text_blank_modes = ["none"] * blank_count
                entry.multi_text_blank_ai_flags = [False] * blank_count
                return True, ""

            return card, _collect_multi_text

        if q_type in {"single", "dropdown", "scale", "multilevel_dropdown"} and option_count > 0:
            labels = [
                option_texts[idx]
                if idx < len(option_texts) and option_texts[idx]
                else f"选项 {idx + 1}"
                for idx in range(option_count)
            ]
            fill_edits: dict[int, LineEdit] = {}
            if option_count <= 8:
                group = QButtonGroup(card)
                group.setExclusive(True)
                for idx, opt_text in enumerate(labels):
                    row = QHBoxLayout()
                    row.setContentsMargins(0, 0, 0, 0)
                    row.setSpacing(8)
                    rb = RadioButton(opt_text, card)
                    group.addButton(rb, idx)
                    row.addWidget(rb)
                    if idx in fillable_set:
                        fill_edit = LineEdit(card)
                        fill_edit.setPlaceholderText("选项附带填空（可选）")
                        fill_edit.setMinimumWidth(180)
                        row.addWidget(fill_edit, 1)
                        fill_edits[idx] = fill_edit
                    else:
                        row.addStretch(1)
                    layout.addLayout(row)

                def _collect_single_radio() -> tuple[bool, str]:
                    selected = group.checkedId()
                    if selected < 0:
                        return False, f"第 {item.question_num} 题请选择一个选项"
                    weights = [100.0 if i == selected else 0.0 for i in range(option_count)]
                    entry.custom_weights = weights
                    entry.probabilities = list(weights)
                    entry.distribution_mode = "custom"
                    if selected in fill_edits:
                        fill_val = fill_edits[selected].text().strip()
                        if fill_val:
                            fills: list[str | list[str] | None] = [""] * option_count
                            fills[selected] = fill_val
                            entry.option_fill_texts = fills
                    return True, ""

                return card, _collect_single_radio

            combo = ComboBox(card)
            combo.addItem("请选择...", userData=-1)
            for idx, opt_text in enumerate(labels):
                combo.addItem(opt_text, userData=idx)
            combo.setCurrentIndex(0)
            layout.addWidget(combo)

            fill_edit_combo: LineEdit | None = None
            if fillable_set:
                fill_edit_combo = LineEdit(card)
                fill_edit_combo.setPlaceholderText("若所选选项含填空，请在此补充（可选）")
                layout.addWidget(fill_edit_combo)

            def _collect_single_combo() -> tuple[bool, str]:
                selected = int(combo.currentData() if combo.currentData() is not None else -1)
                if selected < 0:
                    combo.setFocus()
                    return False, f"第 {item.question_num} 题请选择一个选项"
                weights = [100.0 if i == selected else 0.0 for i in range(option_count)]
                entry.custom_weights = weights
                entry.probabilities = list(weights)
                entry.distribution_mode = "custom"
                if fill_edit_combo is not None and selected in fillable_set:
                    fill_val = fill_edit_combo.text().strip()
                    if fill_val:
                        fills_combo: list[str | list[str] | None] = [""] * option_count
                        fills_combo[selected] = fill_val
                        entry.option_fill_texts = fills_combo
                return True, ""

            return card, _collect_single_combo

        if q_type == "multiple" and option_count > 0:
            labels = [
                option_texts[idx]
                if idx < len(option_texts) and option_texts[idx]
                else f"选项 {idx + 1}"
                for idx in range(option_count)
            ]
            min_limit = int(question.multi_min_limit or 1)
            max_limit = int(question.multi_max_limit or 0)
            if max_limit > 0:
                layout.addWidget(
                    CaptionLabel(f"多选限制：至少 {min_limit} 项，最多 {max_limit} 项", card)
                )
            checkboxes: list[CheckBox] = []
            fill_edits_multi: dict[int, LineEdit] = {}
            for idx, opt_text in enumerate(labels):
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(8)
                cb = CheckBox(opt_text, card)
                checkboxes.append(cb)
                row.addWidget(cb)
                if idx in fillable_set:
                    fill_edit = LineEdit(card)
                    fill_edit.setPlaceholderText("选项附带填空（可选）")
                    fill_edit.setMinimumWidth(180)
                    row.addWidget(fill_edit, 1)
                    fill_edits_multi[idx] = fill_edit
                else:
                    row.addStretch(1)
                layout.addLayout(row)

            def _collect_multiple() -> tuple[bool, str]:
                selected = [idx for idx, cb in enumerate(checkboxes) if cb.isChecked()]
                if len(selected) < max(1, min_limit):
                    return False, f"第 {item.question_num} 题请至少选择 {max(1, min_limit)} 个选项"
                if max_limit > 0 and len(selected) > max_limit:
                    return False, f"第 {item.question_num} 题最多只能选择 {max_limit} 个选项"
                selected_set = set(selected)
                weights = [100.0 if i in selected_set else 0.0 for i in range(option_count)]
                entry.custom_weights = weights
                entry.probabilities = list(weights)
                entry.distribution_mode = "custom"
                fills_multi: list[str | list[str] | None] = [""] * option_count
                has_fill = False
                for idx in selected:
                    if idx in fill_edits_multi:
                        txt = fill_edits_multi[idx].text().strip()
                        if txt:
                            fills_multi[idx] = txt
                            has_fill = True
                if has_fill:
                    entry.option_fill_texts = fills_multi
                return True, ""

            return card, _collect_multiple

        if q_type == "matrix" and option_count > 0:
            row_texts = [str(r or "") for r in list(question.row_texts or [])]
            row_count = max(len(row_texts), int(entry.rows or question.rows or 0), 1)
            col_labels = [
                option_texts[idx]
                if idx < len(option_texts) and option_texts[idx]
                else f"选项 {idx + 1}"
                for idx in range(option_count)
            ]
            combos: list[ComboBox] = []
            for r_idx in range(row_count):
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(8)
                r_label = (
                    row_texts[r_idx]
                    if r_idx < len(row_texts) and row_texts[r_idx]
                    else f"第 {r_idx + 1} 行"
                )
                lbl = BodyLabel(r_label, card)
                lbl.setMinimumWidth(110)
                combo = ComboBox(card)
                combo.addItem("请选择...", userData=-1)
                for c_idx, c_text in enumerate(col_labels):
                    combo.addItem(c_text, userData=c_idx)
                combo.setCurrentIndex(0)
                row.addWidget(lbl)
                row.addWidget(combo, 1)
                layout.addLayout(row)
                combos.append(combo)

            def _collect_matrix() -> tuple[bool, str]:
                matrix_weights: list[list[float]] = []
                for r_idx, combo in enumerate(combos):
                    selected = int(combo.currentData() if combo.currentData() is not None else -1)
                    if selected < 0:
                        combo.setFocus()
                        return False, f"第 {item.question_num} 题第 {r_idx + 1} 行尚未选择"
                    matrix_weights.append(
                        [100.0 if c == selected else 0.0 for c in range(option_count)]
                    )
                entry.custom_weights = matrix_weights
                entry.probabilities = [list(r) for r in matrix_weights]
                entry.distribution_mode = "custom"
                return True, ""

            return card, _collect_matrix

        fallback_label = CaptionLabel("该题型将保留默认配置，点击确认后直接参与提交。", card)
        layout.addWidget(fallback_label)
        return card, lambda: (True, "")

    def _on_submit_clicked(self) -> None:
        for _q_num, collector in self._collectors:
            ok, err = collector()
            if not ok:
                InfoBar.warning(
                    title="请补全题目",
                    content=err,
                    orient=Qt.Orientation.Horizontal,
                    isClosable=True,
                    position=InfoBarPosition.TOP,
                    duration=2600,
                    parent=self,
                )
                return
        self._updated_entries = [copy.deepcopy(entry) for entry in self._entries_by_num.values()]
        self.accept()

    def build_updated_entries(self) -> list[QuestionEntry]:
        return copy.deepcopy(self._updated_entries)

    def skip_answer_duration(self) -> bool:
        return bool(self.skip_duration_checkbox.isChecked())


__all__ = ["ScheduledManualCompletionDialog"]
