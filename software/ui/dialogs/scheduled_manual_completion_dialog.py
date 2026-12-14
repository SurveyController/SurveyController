from __future__ import annotations

import copy
import re
from collections.abc import Callable, Sequence

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeyEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import QButtonGroup, QDialog, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    CheckBox,
    ComboBox,
    FluentIcon,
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

from software.app.config import (
    SHORTCUTS_SETTING_KEY,
    app_settings,
    get_bool_from_qsettings,
)
from software.core.scheduled_prefill import ScheduledPrefillMatchItem, ScheduledPrefillMatchReport
from software.ui.helpers.layout_helpers import (
    make_card_layout,
    make_hbox,
    make_vbox,
    setup_scroll_area,
)
from software.ui.helpers.message_bar import show_message_bar

type _Collector = Callable[[], tuple[bool, str]]
_LOCATION_SPLIT_RE = re.compile(r"[/\\\-\s,，]+")


def _add_labeled_row(
    layout: QVBoxLayout, card: CardWidget, text: str, min_width: int, widget: QWidget
) -> None:
    row = make_hbox(spacing=8)
    lbl = BodyLabel(text, card)
    lbl.setMinimumWidth(min_width)
    row.addWidget(lbl)
    row.addWidget(widget, 1)
    layout.addLayout(row)


def _single_line_editor(
    card: CardWidget, layout: QVBoxLayout, num: int, entry: QuestionEntry, *, is_location: bool
) -> _Collector:
    edit = LineEdit(card)
    edit.setPlaceholderText(
        "请输入省/市/区，例如：北京市/北京市/海淀区" if is_location else "请输入该题答案"
    )
    if is_location and entry.location_parts:
        edit.setText("/".join(entry.location_parts))
    layout.addWidget(edit)

    def _collect() -> tuple[bool, str]:
        raw = edit.text().strip()
        if is_location:
            parts = [p.strip() for p in _LOCATION_SPLIT_RE.split(raw) if p.strip()][:3]
            if not parts:
                edit.setFocus()
                return False, f"第 {num} 题请填写地区"
            entry.location_parts = parts
            entry.texts = [raw]
            return True, ""
        if not raw:
            edit.setFocus()
            return False, f"第 {num} 题请填写文本答案"
        entry.texts = [raw]
        entry.text_random_mode = "none"
        entry.ai_enabled = False
        return True, ""

    return _collect


def _multi_text_editor(
    card: CardWidget,
    layout: QVBoxLayout,
    num: int,
    entry: QuestionEntry,
    question: SurveyQuestionMeta,
) -> _Collector:
    labels = [str(lbl or "") for lbl in list(question.text_input_labels or [])]
    blank_count = max(len(labels), int(question.text_inputs or 0), len(entry.texts or []), 1)
    existing = list(entry.texts or [])
    editors: list[LineEdit] = []
    for idx in range(blank_count):
        lbl_text = labels[idx] if idx < len(labels) and labels[idx] else f"填空 {idx + 1}"
        edit = LineEdit(card)
        edit.setPlaceholderText(f"请输入{lbl_text}")
        if idx < len(existing) and existing[idx]:
            edit.setText(str(existing[idx]))
        _add_labeled_row(layout, card, lbl_text, 80, edit)
        editors.append(edit)

    def _collect() -> tuple[bool, str]:
        vals = [ed.text().strip() for ed in editors]
        for idx, val in enumerate(vals):
            if not val:
                editors[idx].setFocus()
                return False, f"第 {num} 题第 {idx + 1} 空尚未填写"
        entry.texts = vals
        entry.ai_enabled = False
        entry.multi_text_blank_modes = ["none"] * blank_count
        entry.multi_text_blank_ai_flags = [False] * blank_count
        return True, ""

    return _collect


def _option_combo(card: CardWidget, labels: list[str]) -> ComboBox:
    combo = ComboBox(card)
    combo.addItem("请选择...", userData=-1)
    for index, text in enumerate(labels):
        combo.addItem(text, userData=index)
    combo.setCurrentIndex(0)
    return combo


def _apply_custom_weights(entry: QuestionEntry, weights: list[float] | list[list[float]]) -> None:
    entry.custom_weights = weights
    entry.probabilities = copy.deepcopy(weights)
    entry.distribution_mode = "custom"


def _set_choices(
    entry: QuestionEntry, count: int, selected: set[int], fill_edits: dict[int, LineEdit]
) -> None:
    _apply_custom_weights(entry, [100.0 if i in selected else 0.0 for i in range(count)])
    fills: list[str | list[str] | None] = [
        fill_edits[i].text().strip() if i in selected and i in fill_edits else ""
        for i in range(count)
    ]
    if any(fills):
        entry.option_fill_texts = fills


def _choice_editor(
    card: CardWidget,
    layout: QVBoxLayout,
    num: int,
    entry: QuestionEntry,
    question: SurveyQuestionMeta,
    labels: list[str],
    multiple: bool,
) -> _Collector:
    fillable = {i for i in question.fillable_options or [] if isinstance(i, int)}
    if not multiple and len(labels) > 8:
        combo = _option_combo(card, labels)
        layout.addWidget(combo)
        fill_edits: dict[int, LineEdit] = {}
        if fillable:
            edit = LineEdit(card)
            edit.setPlaceholderText("若所选选项含填空，请在此补充（可选）")
            layout.addWidget(edit)
            fill_edits = dict.fromkeys(fillable, edit)

        def _collect_dropdown() -> tuple[bool, str]:
            selected = combo.currentData()
            if selected is None or selected < 0:
                combo.setFocus()
                return False, f"第 {num} 题请选择一个选项"
            _set_choices(entry, len(labels), {selected}, fill_edits)
            return True, ""

        return _collect_dropdown

    group = QButtonGroup(card)
    group.setExclusive(not multiple)
    minimum = int(question.multi_min_limit or 1) if multiple else 1
    maximum = int(question.multi_max_limit or 0) if multiple else 1
    if multiple and maximum > 0:
        layout.addWidget(CaptionLabel(f"多选限制：至少 {minimum} 项，最多 {maximum} 项", card))
    fill_edits = {}
    for index, text in enumerate(labels):
        row = make_hbox(spacing=8)
        button = CheckBox(text, card) if multiple else RadioButton(text, card)
        group.addButton(button, index)
        row.addWidget(button)
        if index in fillable:
            edit = LineEdit(card)
            edit.setPlaceholderText("选项附带填空（可选）")
            edit.setMinimumWidth(180)
            row.addWidget(edit, 1)
            fill_edits[index] = edit
        else:
            row.addStretch(1)
        layout.addLayout(row)

    def _collect_choice() -> tuple[bool, str]:
        selected = {group.id(button) for button in group.buttons() if button.isChecked()}
        if not multiple and not selected:
            return False, f"第 {num} 题请选择一个选项"
        if len(selected) < max(1, minimum):
            return False, f"第 {num} 题请至少选择 {max(1, minimum)} 个选项"
        if maximum > 0 and len(selected) > maximum:
            return False, f"第 {num} 题最多只能选择 {maximum} 个选项"
        _set_choices(entry, len(labels), selected, fill_edits)
        return True, ""

    return _collect_choice


def _matrix_editor(
    card: CardWidget,
    layout: QVBoxLayout,
    num: int,
    entry: QuestionEntry,
    question: SurveyQuestionMeta,
    labels: list[str],
) -> _Collector:
    row_texts = [str(r or "") for r in list(question.row_texts or [])]
    row_count = max(len(row_texts), int(entry.rows or question.rows or 0), 1)
    combos: list[ComboBox] = []
    for r_idx in range(row_count):
        r_label = (
            row_texts[r_idx]
            if r_idx < len(row_texts) and row_texts[r_idx]
            else f"第 {r_idx + 1} 行"
        )
        combo = _option_combo(card, labels)
        _add_labeled_row(layout, card, r_label, 110, combo)
        combos.append(combo)

    def _collect_matrix() -> tuple[bool, str]:
        matrix_weights: list[list[float]] = []
        for r_idx, combo in enumerate(combos):
            selected = int(combo.currentData() if combo.currentData() is not None else -1)
            if selected < 0:
                combo.setFocus()
                return False, f"第 {num} 题第 {r_idx + 1} 行尚未选择"
            matrix_weights.append([100.0 if c == selected else 0.0 for c in range(len(labels))])
        _apply_custom_weights(entry, matrix_weights)
        return True, ""

    return _collect_matrix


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
        self._questions_by_num = {int(q.num or 0): q for q in questions_info}
        self._entries_by_num = {int(e.question_num or 0): copy.deepcopy(e) for e in entries}
        self._report = report
        self._pending_items: list[ScheduledPrefillMatchItem] = list(report.pending_items)
        self._collectors: list[tuple[int, _Collector]] = []
        self._updated_entries: list[QuestionEntry] = []

        self.setWindowTitle("定时抢填：快速补全剩余题目")
        self.setMinimumSize(640, 480)
        self.resize(720, 580)
        self.setModal(False)
        self._shortcuts_enabled = get_bool_from_qsettings(
            app_settings().value(SHORTCUTS_SETTING_KEY), False
        )
        self._build_ui()
        self.submit_btn.setAutoDefault(False)
        self.cancel_btn.setAutoDefault(False)
        if self._shortcuts_enabled:
            for seq in ("Ctrl+Return", "Ctrl+Enter"):
                QShortcut(QKeySequence(seq), self).activated.connect(self._on_submit_clicked)

    def _build_ui(self) -> None:
        root = make_vbox(self, margins=(20, 16, 20, 16), spacing=12)
        header_layout = make_vbox(spacing=4)
        self.title_label = SubtitleLabel(f"问卷已开放：{self._survey_title}", self)
        self.summary_label = CaptionLabel(
            f"已自动预填 {self._report.matched_questions}/{self._report.total_questions} 题，"
            f"请快速补全以下 {len(self._pending_items)} 题后提交"
            + ("，按 Ctrl + Enter 提交" if self._shortcuts_enabled else ""),
            self,
        )
        header_layout.addWidget(self.title_label)
        header_layout.addWidget(self.summary_label)
        root.addLayout(header_layout)

        scroll = ScrollArea(self)
        content_host = setup_scroll_area(scroll)
        cards_layout = make_vbox(content_host, margins=(2, 4, 8, 8), spacing=12)
        for item in self._pending_items:
            q_num = int(item.question_num)
            question, entry = self._questions_by_num.get(q_num), self._entries_by_num.get(q_num)
            if question is None or entry is None:
                continue
            card, collector = self._build_question_card(item, question, entry, content_host)
            cards_layout.addWidget(card)
            self._collectors.append((q_num, collector))
        cards_layout.addStretch(1)
        root.addWidget(scroll, 1)
        if self._shortcuts_enabled:
            first = None
            for field in content_host.findChildren(QWidget):
                if isinstance(field, (RadioButton, CheckBox)):
                    field.installEventFilter(self)
                if first is None and isinstance(field, (RadioButton, CheckBox, LineEdit, ComboBox)):
                    first = field
            if first:
                first.setFocus(Qt.FocusReason.TabFocusReason)

        footer = make_hbox(margins=(0, 4, 0, 0), spacing=10)
        self.skip_duration_checkbox = CheckBox("确认后立即提交（跳过剩余作答时长等待）", self)
        self.skip_duration_checkbox.setChecked(True)
        footer.addWidget(self.skip_duration_checkbox)
        footer.addStretch(1)

        self.cancel_btn = PushButton("取消提交", self)
        self.cancel_btn.setFixedHeight(36)
        self.cancel_btn.clicked.connect(self.reject)
        self.submit_btn = PrimaryPushButton(FluentIcon.SEND, "确认并提交", self)
        self.submit_btn.setFixedHeight(36)
        self.submit_btn.clicked.connect(self._on_submit_clicked)
        footer.addWidget(self.cancel_btn)
        footer.addWidget(self.submit_btn)
        root.addLayout(footer)

    def _build_question_card(
        self,
        item: ScheduledPrefillMatchItem,
        question: SurveyQuestionMeta,
        entry: QuestionEntry,
        parent: QWidget,
    ) -> tuple[CardWidget, _Collector]:
        card, layout = make_card_layout(parent, margins=(16, 12, 16, 14), spacing=8)
        title_text = str(
            question.title or item.question_title or f"第 {item.question_num} 题"
        ).strip()
        for lbl in (
            StrongBodyLabel(
                f"第 {item.question_num} 题：{title_text}{' [必填]' if question.required else ''}",
                card,
            ),
            CaptionLabel(
                f"规则「{item.rule_keyword}」匹配失败：{item.error_detail}"
                if item.error_detail
                else "未命中预填规则，请手动填写",
                card,
            ),
        ):
            lbl.setWordWrap(True)
            layout.addWidget(lbl)

        q_type, num = str(entry.question_type or item.question_type or ""), item.question_num
        is_loc = bool(question.is_location or entry.is_location)
        if is_loc or q_type == "text":
            return card, _single_line_editor(card, layout, num, entry, is_location=is_loc)
        if q_type == "multi_text":
            return card, _multi_text_editor(card, layout, num, entry, question)

        options = question.option_texts or []
        count = max(len(options), int(entry.option_count or question.options or 0))
        labels = [
            str(options[i]) if i < len(options) and options[i] else f"选项 {i + 1}"
            for i in range(count)
        ]
        if labels and q_type in {"single", "dropdown", "scale", "multilevel_dropdown", "multiple"}:
            return card, _choice_editor(
                card, layout, num, entry, question, labels, q_type == "multiple"
            )
        if labels and q_type == "matrix":
            return card, _matrix_editor(card, layout, num, entry, question, labels)
        layout.addWidget(CaptionLabel("该题型将保留默认配置，点击确认后直接参与提交。", card))
        return card, lambda: (True, "")

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            isinstance(watched, (RadioButton, CheckBox))
            and event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and not event.modifiers()
            and (group := watched.group()) is not None
        ):
            key = event.key()
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Left, Qt.Key.Key_Down, Qt.Key.Key_Right):
                delta = -1 if key in (Qt.Key.Key_Up, Qt.Key.Key_Left) else 1
                buttons = group.buttons()
                target = buttons[(buttons.index(watched) + delta) % len(buttons)]
                target.setFocus(Qt.FocusReason.TabFocusReason)
                if group.exclusive():
                    target.setChecked(True)
                return True
        return super().eventFilter(watched, event)

    def _on_submit_clicked(self) -> None:
        for _q_num, collector in self._collectors:
            ok, err = collector()
            if not ok:
                show_message_bar(
                    parent=self, title="请补全题目", message=err, level="warning", duration=2600
                )
                return
        self._updated_entries = [copy.deepcopy(entry) for entry in self._entries_by_num.values()]
        self.accept()

    def build_updated_entries(self) -> list[QuestionEntry]:
        return copy.deepcopy(self._updated_entries)

    def skip_answer_duration(self) -> bool:
        return bool(self.skip_duration_checkbox.isChecked())


__all__ = ["ScheduledManualCompletionDialog"]
