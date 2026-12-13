from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    BodyLabel,
    CardWidget,
    ComboBox,
    HorizontalSeparator,
    InfoBarPosition,
    MessageBox,
    MessageBoxBase,
    PrimaryPushButton,
    SubtitleLabel,
    TitleLabel,
)
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import (
    SurveyQuestionMeta,
    ensure_survey_question_meta,
    ensure_survey_question_metas,
)

from software.app.config import DIMENSION_UNGROUPED, PRESET_DIMENSIONS
from software.ui.helpers.message_bar import InfoBar
from software.ui.pages.workbench.shared.layout_helpers import (
    hbox,
    make_button,
    make_line_edit,
    vbox,
)

from .dimension_sections import DimensionSectionWidget
from .question_selector_dialog import QuestionSelectorDialog
from .rule_dialog import normalize_question_type_code, to_int
from .utils import (
    entry_dimension_label,
    normalize_dimension_name,
    question_supports_dimension_grouping,
    sanitize_dimension_groups,
    summarize_bias,
)


class DimensionNameDialog(MessageBoxBase):
    def __init__(self, title: str, confirm_text: str, initial_value: str = "", parent=None):
        self._fallback_parent: QWidget | None = None
        if parent is None:
            self._fallback_parent = QWidget()
            self._fallback_parent.resize(960, 640)
            parent = self._fallback_parent
        super().__init__(parent)
        self.setWindowTitle(title)
        self._value = ""
        self.widget.setFixedWidth(520)

        self.titleLabel = TitleLabel(title, self.widget)
        self.tipLabel = BodyLabel("维度名称会用于题目分组和运行时信效度计划。", self.widget)
        self.name_edit = make_line_edit(
            self.widget, text=initial_value, placeholder="例如：满意度、信任感、使用意愿"
        )
        self.name_edit.returnPressed.connect(self.yesButton.click)
        for w in (self.titleLabel, self.tipLabel, self.name_edit):
            self.viewLayout.addWidget(w)

        self.yesButton.setText(confirm_text)
        self.cancelButton.setText("取消")
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def validate(self) -> bool:
        self._value = self.name_edit.text().strip()
        return True

    def get_value(self) -> str:
        return str(self._value or "").strip()


class DimensionGroupingPanel(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries: list[QuestionEntry] = []
        self._questions_info: list[SurveyQuestionMeta] = []
        self._question_info_map: dict[int, SurveyQuestionMeta] = {}
        self._dimension_groups: list[str] = []
        self._section_widgets: dict[str, DimensionSectionWidget] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        self.content_card = CardWidget(self)
        self.name_edit = make_line_edit(self.content_card, placeholder="输入新维度名称")
        self.preset_combo = ComboBox(self.content_card)
        self.preset_combo.setPlaceholderText("从预设快速添加")
        for preset in PRESET_DIMENSIONS:
            self.preset_combo.addItem(str(preset), userData=str(preset))
        self.preset_combo.setCurrentIndex(-1)
        self.add_btn = make_button(
            "新增维度", self.content_card, cls=PrimaryPushButton, on_click=self._on_add_dimension
        )

        self.sections_container = QWidget(self.content_card)
        self.sections_layout = vbox(self.sections_container, margins=0, spacing=14)
        vbox(
            self.content_card,
            margins=16,
            spacing=10,
            items=(
                SubtitleLabel("维度分组", self.content_card),
                BodyLabel(
                    "把题目拖到目标维度下完成分组，点击维度右侧按钮可重命名或删除。",
                    self.content_card,
                ),
                hbox(items=((self.name_edit, 1), self.preset_combo, self.add_btn)),
                (self.sections_container, 1),
            ),
        )
        vbox(self, margins=0, spacing=12, items=((self.content_card, 1),))

    def set_entries(
        self,
        entries: Sequence[QuestionEntry],
        questions_info: Sequence[SurveyQuestionMeta] | None = None,
    ) -> None:
        self._entries = list(entries or [])
        if questions_info is not None:
            self._questions_info = ensure_survey_question_metas(questions_info or [])
            self._question_info_map = {
                q_num: info
                for info in self._questions_info
                if (q_num := to_int(info.get("num"), 0)) > 0
            }
        self._dimension_groups = sanitize_dimension_groups(self._dimension_groups, self._entries)
        self._refresh_sections()

    def set_dimension_groups(self, groups: Sequence[Any]) -> None:
        self._dimension_groups = sanitize_dimension_groups(groups, self._entries)
        self._refresh_sections()

    def get_dimension_groups(self) -> list[str]:
        return list(self._dimension_groups)

    def _toast(self, message: str, level: str = "warning") -> None:
        if level == "success":
            return
        fn = InfoBar.error if level == "error" else InfoBar.warning
        fn(
            "",
            message,
            parent=self.window() or self,
            position=InfoBarPosition.TOP,
            duration=2600 if level == "error" else 2200,
        )

    def _commit_dimension_change(self) -> None:
        self._dimension_groups = sanitize_dimension_groups(self._dimension_groups, self._entries)
        self._refresh_sections()
        self.changed.emit()

    def _refresh_sections(self) -> None:
        self._clear_section_widgets()
        rows_by_group = self._group_question_rows()
        ordered_groups = [DIMENSION_UNGROUPED, *self._dimension_groups]
        last_index = len(ordered_groups) - 1
        for index, group_name in enumerate(ordered_groups):
            section = DimensionSectionWidget(group_name, self.sections_container)
            section.set_rows(rows_by_group.get(group_name, []))
            section.entriesDropped.connect(self._on_entries_dropped)
            section.renameRequested.connect(self._on_rename_dimension)
            section.deleteRequested.connect(self._on_delete_dimension)
            section.addQuestionsRequested.connect(self._on_add_questions_to_dimension)
            self.sections_layout.addWidget(section)
            self._section_widgets[group_name] = section
            if index < last_index:
                self.sections_layout.addWidget(HorizontalSeparator(self.sections_container))
        self.sections_layout.addStretch(1)

    def _clear_section_widgets(self) -> None:
        self._section_widgets = {}
        while self.sections_layout.count():
            item = self.sections_layout.takeAt(0)
            if item is not None and (widget := item.widget()) is not None:
                widget.deleteLater()

    def _build_question_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for idx, entry in enumerate(self._entries):
            question_num = to_int(getattr(entry, "question_num", idx + 1), idx + 1)
            info = self._question_info_map.get(
                question_num, ensure_survey_question_meta({}, index=question_num)
            )
            if not question_supports_dimension_grouping(entry, info):
                continue
            rows.append(
                {
                    "entry_index": idx,
                    "group_name": entry_dimension_label(entry),
                    "question_num": question_num,
                    "title": self._resolve_entry_title(entry, info, idx),
                    "type_label": self._resolve_entry_type_label(entry, info),
                    "bias_text": summarize_bias(entry),
                }
            )
        return sorted(rows, key=lambda item: int(item["question_num"]))

    def _group_question_rows(self) -> dict[str, list[dict[str, object]]]:
        rows_by_group: dict[str, list[dict[str, object]]] = {
            DIMENSION_UNGROUPED: [],
            **{name: [] for name in self._dimension_groups},
        }
        for row in self._build_question_rows():
            rows_by_group.setdefault(str(row.get("group_name") or DIMENSION_UNGROUPED), []).append(
                row
            )
        return rows_by_group

    @staticmethod
    def _resolve_entry_title(entry: QuestionEntry, info: SurveyQuestionMeta, index: int) -> str:
        return (
            str(getattr(entry, "question_title", "") or "").strip()
            or str(info.get("title") or "").strip()
            or f"第{index + 1}题"
        )

    @staticmethod
    def _resolve_entry_type_label(entry: QuestionEntry, info: SurveyQuestionMeta) -> str:
        if normalize_question_type_code(info.get("type_code")) == "5" and info.get("is_rating"):
            return "评价题"
        return {
            "single": "量表型单选",
            "scale": "量表题",
            "score": "评价题",
            "matrix": "矩阵题",
        }.get(str(getattr(entry, "question_type", "") or "").strip().lower(), "量表题")

    def _validate_new_dimension_name(
        self, raw_value: Any, *, old_name: str | None = None
    ) -> str | None:
        normalized = normalize_dimension_name(raw_value)
        if not normalized:
            self._toast("维度名称不能为空，也不能叫'未分组'", "warning")
            return None
        if old_name and normalized == old_name:
            return normalized
        if normalized in set(self._dimension_groups):
            self._toast(f"维度「{normalized}」已经存在了", "warning")
            return None
        return normalized

    def _on_add_dimension(self) -> None:
        preset = (
            str(self.preset_combo.currentData() or "").strip()
            if self.preset_combo.currentIndex() >= 0
            else ""
        )
        normalized = self._validate_new_dimension_name(self.name_edit.text().strip() or preset)
        if not normalized:
            return
        self._dimension_groups.append(normalized)
        self.name_edit.clear()
        self.preset_combo.setCurrentIndex(-1)
        self._commit_dimension_change()

    def _on_rename_dimension(self, group_name: str | None = None) -> None:
        current_name = str(group_name or "").strip()
        if not current_name:
            self._toast("请先选择要重命名的维度", "warning")
            return
        if current_name == DIMENSION_UNGROUPED:
            self._toast("“未分组”是系统保留组，不能重命名", "warning")
            return
        dialog = DimensionNameDialog("重命名维度", "保存", current_name, self.window() or self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        new_name = self._validate_new_dimension_name(dialog.get_value(), old_name=current_name)
        if not new_name or new_name == current_name:
            return
        self._dimension_groups = [
            new_name if name == current_name else name for name in self._dimension_groups
        ]
        for entry in self._entries:
            if normalize_dimension_name(getattr(entry, "dimension", None)) == current_name:
                entry.dimension = new_name
        self._commit_dimension_change()

    def _on_delete_dimension(self, group_name: str | None = None) -> None:
        current_name = str(group_name or "").strip()
        if not current_name:
            self._toast("请先选择要删除的维度", "warning")
            return
        if current_name == DIMENSION_UNGROUPED:
            self._toast("“未分组”是系统保留组，不能删除", "warning")
            return
        assigned_count = sum(
            1
            for entry in self._entries
            if normalize_dimension_name(getattr(entry, "dimension", None)) == current_name
        )
        box = MessageBox(
            "确认删除维度",
            f"删除后，当前维度下的 {assigned_count} 道题会自动回到“未分组”。",
            self.window() or self,
        )
        box.yesButton.setText("确认删除")
        box.cancelButton.setText("取消")
        if not box.exec():
            return
        self._dimension_groups = [name for name in self._dimension_groups if name != current_name]
        for entry in self._entries:
            if normalize_dimension_name(getattr(entry, "dimension", None)) == current_name:
                entry.dimension = None
        self._commit_dimension_change()

    def _apply_entries_to_dimension(
        self, entry_indices: Sequence[int], dimension_name: str | None
    ) -> bool:
        normalized = normalize_dimension_name(dimension_name)
        changed = False
        for idx in sorted(set(entry_indices)):
            if not isinstance(idx, int) or not (0 <= idx < len(self._entries)):
                continue
            if (
                normalize_dimension_name(getattr(self._entries[idx], "dimension", None))
                == normalized
            ):
                continue
            self._entries[idx].dimension = normalized
            changed = True
        if changed:
            self._commit_dimension_change()
        return changed

    def _on_entries_dropped(self, entry_indices: list[int], group_name: Any) -> None:
        if target_group := str(group_name or "").strip():
            self._apply_entries_to_dimension(
                entry_indices, None if target_group == DIMENSION_UNGROUPED else target_group
            )

    def _on_add_questions_to_dimension(self, group_name: str) -> None:
        target_group = str(group_name or "").strip()
        if not target_group:
            return
        ungrouped = [
            row
            for row in self._build_question_rows()
            if str(row.get("group_name") or DIMENSION_UNGROUPED) == DIMENSION_UNGROUPED
        ]
        if not ungrouped:
            self._toast("没有可添加的题目，所有题目都已分配到维度", "warning")
            return
        dialog = QuestionSelectorDialog(
            f"添加题目到「{target_group}」", ungrouped, self.window() or self
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        selected = dialog.get_selected_indices()
        if not selected:
            self._toast("未选择任何题目", "warning")
            return
        self._apply_entries_to_dimension(
            selected, None if target_group == DIMENSION_UNGROUPED else target_group
        )
