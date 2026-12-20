from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from PySide6.QtCore import QPoint, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtWidgets import QListWidgetItem, QSizePolicy, QWidget
from qfluentwidgets import (
    Action,
    BodyLabel,
    CaptionLabel,
    CardWidget,
    CheckBox,
    ComboBox,
    FluentIcon,
    InfoBadge,
    InfoBarPosition,
    ListWidget,
    MenuAnimationType,
    MessageBox,
    MessageBoxBase,
    PushButton,
    RoundMenu,
    SearchLineEdit,
    SimpleCardWidget,
    SmoothScrollArea,
    SubtitleLabel,
    ToolButton,
)
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import (
    SurveyQuestionMeta,
    ensure_survey_question_meta,
    ensure_survey_question_metas,
)

from software.app.config import DIMENSION_UNGROUPED
from software.ui.helpers.message_bar import InfoBar
from software.ui.helpers.qfluent_compat import QFluentCompat
from software.ui.helpers.theme_style import (
    apply_accent_text_color,
    apply_muted_text_color,
    apply_transparent_scroll_area,
    apply_transparent_surface,
)
from software.ui.pages.workbench.shared.layout_helpers import (
    hbox,
    make_button,
    make_line_edit,
    vbox,
)

from .utils import (
    entry_dimension_label,
    normalize_dimension_name,
    normalize_question_type_code,
    question_supports_dimension_grouping,
    sanitize_dimension_groups,
    summarize_bias,
    to_int,
)

_GROUP_ALL = "__all_dimension_questions__"


class DimensionNameDialog(MessageBoxBase):
    def __init__(
        self, title: str, confirm_text: str, initial_value: str = "", parent: QWidget | None = None
    ) -> None:
        resolved_parent = QFluentCompat.mask_parent(parent)
        super().__init__(resolved_parent)
        self._fallback_parent = resolved_parent if resolved_parent is not parent else None
        if self._fallback_parent is not None:
            self.destroyed.connect(self._fallback_parent.deleteLater)
        self.setWindowTitle(title)
        self._value = ""
        self.widget.setFixedWidth(440)

        self.titleLabel = SubtitleLabel(title, self.widget)
        self.name_edit = make_line_edit(self.widget, text=initial_value, placeholder="输入维度名称")
        self.name_edit.returnPressed.connect(self.yesButton.click)
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.name_edit)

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

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._entries: list[QuestionEntry] = []
        self._questions_info: list[SurveyQuestionMeta] = []
        self._question_info_map: dict[int, SurveyQuestionMeta] = {}
        self._dimension_groups: list[str] = []
        self._active_group: str = _GROUP_ALL
        apply_transparent_surface(self)
        self._build_ui()
        self._bind_events()
        self._refresh_all()

    def _build_ui(self) -> None:
        self.group_card = SimpleCardWidget(self)
        self.group_card.setFixedWidth(268)

        self.name_edit = make_line_edit(self.group_card, placeholder="输入维度名，回车新建")
        self.add_btn = ToolButton(FluentIcon.ADD, self.group_card)
        self.add_btn.setFixedSize(32, 32)
        self.add_btn.setToolTip("新建维度")

        self.group_list = ListWidget(self.group_card)
        self.group_list.setSpacing(2)
        self.group_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        self.rename_btn = make_button(
            "重命名",
            self.group_card,
            icon=FluentIcon.EDIT,
            cls=PushButton,
            on_click=self._on_rename_dimension,
        )
        self.rename_btn.setFixedHeight(32)
        self.delete_btn = make_button(
            "删除",
            self.group_card,
            icon=FluentIcon.DELETE,
            cls=PushButton,
            on_click=self._on_delete_dimension,
        )
        self.delete_btn.setFixedHeight(32)

        vbox(
            self.group_card,
            margins=(14, 14, 14, 14),
            spacing=10,
            items=(
                hbox(margins=0, spacing=6, items=((self.name_edit, 1), self.add_btn)),
                (self.group_list, 1),
                hbox(margins=0, spacing=8, items=((self.rename_btn, 1), (self.delete_btn, 1))),
            ),
        )

        self.questions_card = SimpleCardWidget(self)

        self.search_edit = SearchLineEdit(self.questions_card)
        self.search_edit.setPlaceholderText("搜索题号或题干")
        self.mode_hint_label = CaptionLabel("", self.questions_card)
        apply_muted_text_color(self.mode_hint_label)

        self.question_scroll = SmoothScrollArea(self.questions_card)
        self.question_scroll.setWidgetResizable(True)
        apply_transparent_scroll_area(self.question_scroll)

        self.question_container = QWidget(self.question_scroll)
        apply_transparent_surface(self.question_container)
        self.question_layout = vbox(self.question_container, margins=(0, 0, 4, 0), spacing=8)
        self.question_scroll.setWidget(self.question_container)

        align_v = Qt.AlignmentFlag.AlignVCenter
        vbox(
            self.questions_card,
            margins=(16, 14, 16, 14),
            spacing=12,
            items=(
                hbox(
                    margins=0,
                    spacing=12,
                    items=((self.search_edit, 1), (self.mode_hint_label, 0, align_v)),
                ),
                (self.question_scroll, 1),
            ),
        )

        hbox(self, margins=0, spacing=12, items=(self.group_card, (self.questions_card, 1)))

    def _bind_events(self) -> None:
        self.name_edit.returnPressed.connect(self._on_add_dimension)
        self.add_btn.clicked.connect(self._on_add_dimension)
        self.group_list.currentRowChanged.connect(self._on_group_selected)
        self.group_list.customContextMenuRequested.connect(self._on_group_context_menu)
        self.search_edit.textChanged.connect(lambda _text: self._refresh_question_cards())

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
        self._refresh_all()

    def set_dimension_groups(self, groups: Sequence[Any]) -> None:
        self._dimension_groups = sanitize_dimension_groups(groups, self._entries)
        self._refresh_all()

    def get_dimension_groups(self) -> list[str]:
        return list(self._dimension_groups)

    def _is_custom_group(self, group_name: str) -> bool:
        return group_name not in {_GROUP_ALL, DIMENSION_UNGROUPED}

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
        self._refresh_all()
        self.changed.emit()

    def _refresh_all(self) -> None:
        valid_groups = {_GROUP_ALL, DIMENSION_UNGROUPED, *self._dimension_groups}
        if self._active_group not in valid_groups:
            self._active_group = _GROUP_ALL

        all_rows = self._build_question_rows()
        counts: dict[str, int] = {
            _GROUP_ALL: len(all_rows),
            DIMENSION_UNGROUPED: 0,
            **{name: 0 for name in self._dimension_groups},
        }
        for row in all_rows:
            g_name = str(row.get("group_name") or DIMENSION_UNGROUPED)
            counts[g_name] = counts.get(g_name, 0) + 1

        list_items: list[tuple[str, str]] = [
            (_GROUP_ALL, f"全部题目 ({counts[_GROUP_ALL]})"),
            (DIMENSION_UNGROUPED, f"{DIMENSION_UNGROUPED} ({counts[DIMENSION_UNGROUPED]})"),
            *((name, f"{name} ({counts.get(name, 0)})") for name in self._dimension_groups),
        ]

        with QSignalBlocker(self.group_list):
            self.group_list.clear()
            active_row = 0
            for idx, (key, label) in enumerate(list_items):
                item = QListWidgetItem(label)
                item.setToolTip(label)
                item.setData(Qt.ItemDataRole.UserRole, key)
                item.setSizeHint(QSize(0, 36))
                self.group_list.addItem(item)
                if key == self._active_group:
                    active_row = idx
            self.group_list.setCurrentRow(active_row)

        self._sync_group_actions()
        self._refresh_question_cards(all_rows)

    def _sync_group_actions(self) -> None:
        is_custom = self._is_custom_group(self._active_group)
        self.rename_btn.setEnabled(is_custom)
        self.delete_btn.setEnabled(is_custom)
        if is_custom:
            self.mode_hint_label.setText(f"勾选题目即归入「{self._active_group}」")
            apply_accent_text_color(self.mode_hint_label)
        elif not self._dimension_groups:
            self.mode_hint_label.setText("先在左侧输入名称新建维度")
            apply_muted_text_color(self.mode_hint_label)
        else:
            self.mode_hint_label.setText("选择右侧下拉框或点击左侧维度直接勾选")
            apply_muted_text_color(self.mode_hint_label)

    def _on_group_selected(self, row: int) -> None:
        item = self.group_list.item(row) if row >= 0 else None
        group_name = str(item.data(Qt.ItemDataRole.UserRole) or _GROUP_ALL) if item else _GROUP_ALL
        self._active_group = group_name
        self._sync_group_actions()
        self._refresh_question_cards()

    def _build_group_context_menu(self) -> RoundMenu:
        menu = RoundMenu(parent=self)
        rename_action = Action(FluentIcon.EDIT, "重命名维度", menu)
        rename_action.triggered.connect(self._on_rename_dimension)
        delete_action = Action(FluentIcon.DELETE, "删除维度", menu)
        delete_action.triggered.connect(self._on_delete_dimension)
        menu.addAction(rename_action)
        menu.addAction(delete_action)
        return menu

    def _on_group_context_menu(self, pos: QPoint) -> None:
        item = self.group_list.itemAt(pos)
        if item is None:
            return
        group_name = str(item.data(Qt.ItemDataRole.UserRole) or _GROUP_ALL)
        if not self._is_custom_group(group_name):
            return
        self.group_list.setCurrentItem(item)
        menu = self._build_group_context_menu()
        menu.exec(
            self.group_list.viewport().mapToGlobal(pos),
            aniType=MenuAnimationType.DROP_DOWN,
        )

    def _clear_question_cards(self) -> None:
        while self.question_layout.count():
            item = self.question_layout.takeAt(0)
            if item is not None and (widget := item.widget()) is not None:
                widget.hide()
                widget.deleteLater()

    def _refresh_question_cards(self, all_rows: list[dict[str, Any]] | None = None) -> None:
        self._clear_question_cards()
        rows_source = all_rows if all_rows is not None else self._build_question_rows()
        is_custom = self._is_custom_group(self._active_group)

        if self._active_group == DIMENSION_UNGROUPED:
            rows = [
                row
                for row in rows_source
                if str(row.get("group_name") or DIMENSION_UNGROUPED) == DIMENSION_UNGROUPED
            ]
        else:
            rows = list(rows_source)

        query = self.search_edit.text().strip().lower()
        if query:
            rows = [
                row
                for row in rows
                if query in str(row.get("question_num", "")).lower()
                or query in str(row.get("title", "")).lower()
            ]

        if not rows:
            if not rows_source:
                empty_text = "当前问卷没有可分组的量表、评价或矩阵题"
            elif query:
                empty_text = "未找到匹配的题目"
            else:
                empty_text = "所有可分组题目均已分配维度"
            hint = CaptionLabel(empty_text, self.question_container)
            hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
            apply_muted_text_color(hint, subtle=True)
            self.question_layout.addStretch(1)
            self.question_layout.addWidget(hint)
            self.question_layout.addStretch(1)
            return

        group_choices = [DIMENSION_UNGROUPED, *self._dimension_groups]
        for row in rows:
            card = (
                self._build_checkable_question_card(row, self._active_group)
                if is_custom
                else self._build_overview_question_card(row, group_choices)
            )
            self.question_layout.addWidget(card)
        self.question_layout.addStretch(1)

    def _build_checkable_question_card(self, row: dict[str, Any], target_group: str) -> CardWidget:
        card = CardWidget(self.question_container)
        q_num = to_int(row.get("question_num"), 0)
        entry_index = to_int(row.get("entry_index"), -1)
        title = str(row.get("title") or f"第{q_num}题")
        type_label = str(row.get("type_label") or "")
        bias_text = str(row.get("bias_text") or "")
        current_group = str(row.get("group_name") or DIMENSION_UNGROUPED)
        in_target = current_group == target_group

        check = CheckBox("", card)
        check.setChecked(in_target)
        check.toggled.connect(
            lambda checked, idx=entry_index, group=target_group: self._on_question_toggled(
                idx, group, checked
            )
        )

        num_badge = InfoBadge.info(f"Q{q_num}", parent=card)

        title_label = BodyLabel(title, card)
        title_label.setToolTip(title)
        title_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        title_label.setMinimumWidth(80)

        meta_text = f"{type_label} / {bias_text}" if bias_text else type_label
        meta_label = CaptionLabel(meta_text, card)
        apply_muted_text_color(meta_label, subtle=True)

        align_v = Qt.AlignmentFlag.AlignVCenter
        items: list[Any] = [
            (check, 0, align_v),
            (num_badge, 0, align_v),
            (title_label, 1, align_v),
            (meta_label, 0, align_v),
        ]
        if not in_target and current_group != DIMENSION_UNGROUPED:
            other_label = CaptionLabel(f"当前：{current_group}", card)
            apply_muted_text_color(other_label)
            items.append((other_label, 0, align_v))

        hbox(card, margins=(12, 8, 12, 8), spacing=10, items=tuple(items))
        return card

    def _build_overview_question_card(
        self, row: dict[str, Any], group_choices: Sequence[str]
    ) -> CardWidget:
        card = CardWidget(self.question_container)
        q_num = to_int(row.get("question_num"), 0)
        entry_index = to_int(row.get("entry_index"), -1)
        title = str(row.get("title") or f"第{q_num}题")
        type_label = str(row.get("type_label") or "")
        bias_text = str(row.get("bias_text") or "")
        current_group = str(row.get("group_name") or DIMENSION_UNGROUPED)

        num_badge = InfoBadge.info(f"Q{q_num}", parent=card)

        title_label = BodyLabel(title, card)
        title_label.setToolTip(title)
        title_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        title_label.setMinimumWidth(80)

        meta_text = f"{type_label} / {bias_text}" if bias_text else type_label
        meta_label = CaptionLabel(meta_text, card)
        apply_muted_text_color(meta_label, subtle=True)

        align_v = Qt.AlignmentFlag.AlignVCenter
        if self._dimension_groups:
            group_combo = ComboBox(card)
            group_combo.setFixedWidth(138)
            for name in group_choices:
                group_combo.addItem(name, userData=name)
            if (found := group_combo.findData(current_group)) >= 0:
                group_combo.setCurrentIndex(found)
            group_combo.currentIndexChanged.connect(
                lambda _idx, idx=entry_index, combo=group_combo: self._on_row_group_changed(
                    idx, combo
                )
            )
            right_widget: QWidget = group_combo
        else:
            right_label = CaptionLabel(DIMENSION_UNGROUPED, card)
            apply_muted_text_color(right_label, subtle=True)
            right_widget = right_label

        hbox(
            card,
            margins=(12, 8, 12, 8),
            spacing=10,
            items=(
                (num_badge, 0, align_v),
                (title_label, 1, align_v),
                (meta_label, 0, align_v),
                (right_widget, 0, align_v),
            ),
        )
        return card

    def _on_question_toggled(self, entry_index: int, target_group: str, checked: bool) -> None:
        self._apply_entries_to_dimension([entry_index], target_group if checked else None)

    def _on_row_group_changed(self, entry_index: int, combo: ComboBox) -> None:
        target = str(combo.currentData() or DIMENSION_UNGROUPED).strip()
        self._apply_entries_to_dimension(
            [entry_index], None if target == DIMENSION_UNGROUPED else target
        )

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
                    "question_num": info.display_num or question_num,
                    "title": self._resolve_entry_title(entry, info, idx),
                    "type_label": self._resolve_entry_type_label(entry, info),
                    "bias_text": summarize_bias(entry),
                }
            )
        return sorted(rows, key=lambda item: int(item["question_num"]))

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
        if not normalized or normalized == _GROUP_ALL:
            self._toast("维度名称不能为空，也不能叫“未分组”", "warning")
            return None
        if old_name and normalized == old_name:
            return normalized
        if normalized in set(self._dimension_groups):
            self._toast(f"维度「{normalized}」已存在", "warning")
            return None
        return normalized

    def _on_add_dimension(self) -> None:
        raw_name = self.name_edit.text().strip()
        if not raw_name:
            self._toast("请先输入维度名称", "warning")
            return
        normalized = self._validate_new_dimension_name(raw_name)
        if not normalized:
            return
        self.name_edit.clear()
        self._dimension_groups.append(normalized)
        self._active_group = normalized
        self._commit_dimension_change()

    def _on_rename_dimension(self) -> None:
        current_name = self._active_group
        if not self._is_custom_group(current_name):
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
        self._active_group = new_name
        self._commit_dimension_change()

    def _on_delete_dimension(self) -> None:
        current_name = self._active_group
        if not self._is_custom_group(current_name):
            return
        assigned_count = sum(
            1
            for entry in self._entries
            if normalize_dimension_name(getattr(entry, "dimension", None)) == current_name
        )
        box = MessageBox(
            "确认删除维度",
            f"删除后，当前维度下的 {assigned_count} 道题会回到“未分组”。",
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
        self._active_group = _GROUP_ALL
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
