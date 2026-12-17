from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QTreeWidgetItem, QWidget
from qfluentwidgets import BodyLabel, TreeWidget

from software.ui.helpers.theme_style import apply_font
from software.ui.pages.workbench.shared.layout_helpers import hbox

from .constants import _get_entry_type_label
from .utils import _shorten_text, resolve_config_question_num

if TYPE_CHECKING:
    from qfluentwidgets import InfoBadge
    from surveycore.core.questions.config import QuestionEntry
    from surveycore.providers.contracts import SurveyQuestionMeta

    from ..shared.layout_helpers import LayoutItem
    from .wizard_logic_tree import LogicRelation, LogicTreeState

_VIEW_LOGIC = "logic"
_VIEW_SEQUENTIAL = "sequential"
_TREE_INDEX_ROLE = int(Qt.ItemDataRole.UserRole) + 101
_TREE_RELATION_TARGET_ROLE = _TREE_INDEX_ROLE + 1
_TREE_IMMEDIATE_WIDGET_LIMIT = 24
_REL_BADGE_MAP = {
    "jump": ("跳题", "#b45309", "#fbbf24"),
    "display": ("条件", "#166534", "#4ade80"),
}


class WizardTreeMixin:
    if TYPE_CHECKING:
        entries: list[QuestionEntry]
        _logic_tree_state: LogicTreeState
        _visible_indices: list[int]
        _visible_index_pos: dict[int, int]
        _tree_question_items: dict[int, QTreeWidgetItem]
        _current_question_idx: int
        _current_view_mode: str
        _tree_widget: TreeWidget | None

        def _get_entry_info(self, idx: int) -> SurveyQuestionMeta: ...
        @staticmethod
        def _make_badge(text: str, light: str, dark: str, parent: QWidget) -> InfoBadge: ...
        def _select_question(self, idx: int) -> None: ...

    def _visible_indices_for_mode(self) -> list[int]:
        return list(range(len(self.entries)))

    def _build_tree_question_widget(self, idx: int, parent: QWidget) -> QWidget:
        info = self._get_entry_info(idx)
        qnum = resolve_config_question_num(info, idx + 1) or idx + 1
        title = str(info.title or "").strip() or "未命名题目"

        row = QWidget(parent)
        num_lbl = BodyLabel(f"{qnum}.", row)
        apply_font(num_lbl, px=13, weight=QFont.Weight.DemiBold)
        badge = self._make_badge(
            _get_entry_type_label(self.entries[idx]), "#0f6cbd", "#63b3ff", row
        )
        title_lbl = BodyLabel(_shorten_text(title, 12), row)
        apply_font(title_lbl, px=13)
        full_tip = f"{qnum}. [{_get_entry_type_label(self.entries[idx])}] {title}"
        row.setToolTip(full_tip)
        title_lbl.setToolTip(full_tip)
        align_l = Qt.AlignmentFlag.AlignLeft
        hbox(
            row,
            margins=0,
            spacing=6,
            items=((num_lbl, 0, align_l), (badge, 0, align_l), (title_lbl, 1)),
        )
        return row

    def _build_tree_relation_widget(self, relation: LogicRelation, parent: QWidget) -> QWidget:
        row = QWidget(parent)
        items: list[LayoutItem] = []
        kind = str(getattr(relation, "kind", "") or "").strip().lower()
        if spec := _REL_BADGE_MAP.get(kind):
            items.append((self._make_badge(*spec, row), 0, Qt.AlignmentFlag.AlignLeft))
        full_rel_text = str(getattr(relation, "label", "") or "")
        label = BodyLabel(_shorten_text(full_rel_text, 24), row)
        apply_font(label, px=12)
        if full_rel_text:
            row.setToolTip(full_rel_text)
            label.setToolTip(full_rel_text)
        items.append((label, 1))
        hbox(row, margins=0, spacing=6, items=items)
        return row

    def _ensure_tree_item_widget(self, idx: int) -> None:
        tree = self._tree_widget
        deferred = getattr(self, "_deferred_tree_items", None)
        if tree is None or not deferred or (item := deferred.pop(idx, None)) is None:
            return
        item.setText(0, "")
        tree.setItemWidget(item, 0, self._build_tree_question_widget(idx, tree))
        if deferred_rels := getattr(self, "_deferred_tree_relations", None):
            for rel_item, relation in deferred_rels.pop(idx, ()):
                rel_item.setText(0, "")
                tree.setItemWidget(rel_item, 0, self._build_tree_relation_widget(relation, tree))

    def _populate_tree(self) -> None:
        tree = self._tree_widget
        if tree is None:
            return
        self._visible_indices = self._visible_indices_for_mode()
        self._visible_index_pos = {idx: pos for pos, idx in enumerate(self._visible_indices)}
        self._tree_question_items = {}
        self._deferred_tree_items: dict[int, QTreeWidgetItem] = {}
        self._deferred_tree_relations: dict[int, list[tuple[QTreeWidgetItem, LogicRelation]]] = {}

        show_logic = (
            self._current_view_mode == _VIEW_LOGIC and not self._logic_tree_state.has_unknown_logic
        )
        question_size, relation_size = QSize(0, 34), QSize(0, 30)
        prev_updates, prev_signals = tree.updatesEnabled(), tree.blockSignals(True)
        tree.setUpdatesEnabled(False)
        try:
            tree.clear()
            mounted_count = 0
            for page_num in sorted(self._logic_tree_state.page_map):
                page_indices = [
                    idx
                    for idx in self._logic_tree_state.page_map[page_num]
                    if idx in self._visible_index_pos
                ]
                if not page_indices:
                    continue
                page_item = QTreeWidgetItem([f"第 {page_num} 页"])
                page_item.setFlags(page_item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                tree.addTopLevelItem(page_item)

                for idx in page_indices:
                    mount_now = mounted_count < _TREE_IMMEDIATE_WIDGET_LIMIT
                    info = self._get_entry_info(idx)
                    qnum = resolve_config_question_num(info, idx + 1) or idx + 1
                    title = str(info.title or "").strip() or "未命名题目"
                    type_label = _get_entry_type_label(self.entries[idx])
                    if mount_now:
                        item = QTreeWidgetItem([""])
                    else:
                        item = QTreeWidgetItem(
                            [f"{qnum}. [{type_label}] {_shorten_text(title, 14)}"]
                        )
                    item.setToolTip(0, f"{qnum}. [{type_label}] {title}")
                    item.setSizeHint(0, question_size)
                    item.setData(0, _TREE_INDEX_ROLE, idx)
                    page_item.addChild(item)
                    self._tree_question_items[idx] = item
                    if mount_now:
                        tree.setItemWidget(item, 0, self._build_tree_question_widget(idx, tree))
                    else:
                        self._deferred_tree_items[idx] = item
                    mounted_count += 1

                    if show_logic and (relations := self._logic_tree_state.relations.get(idx)):
                        deferred_rels: list[tuple[QTreeWidgetItem, LogicRelation]] = []
                        for relation in relations:
                            full_rel_label = str(getattr(relation, "label", "") or "")
                            if mount_now:
                                rel_item = QTreeWidgetItem([""])
                            else:
                                kind = str(getattr(relation, "kind", "") or "").strip().lower()
                                prefix = _REL_BADGE_MAP[kind][0] if kind in _REL_BADGE_MAP else ""
                                rel_text = _shorten_text(full_rel_label, 24)
                                rel_item = QTreeWidgetItem(
                                    [f"[{prefix}] {rel_text}" if prefix else rel_text]
                                )
                            if full_rel_label:
                                rel_item.setToolTip(0, full_rel_label)
                            rel_item.setSizeHint(0, relation_size)
                            rel_item.setData(0, _TREE_INDEX_ROLE, idx)
                            rel_item.setData(
                                0,
                                _TREE_RELATION_TARGET_ROLE,
                                relation.target_index if relation.selectable else None,
                            )
                            item.addChild(rel_item)
                            if mount_now:
                                tree.setItemWidget(
                                    rel_item, 0, self._build_tree_relation_widget(relation, tree)
                                )
                            else:
                                deferred_rels.append((rel_item, relation))
                        if deferred_rels:
                            self._deferred_tree_relations[idx] = deferred_rels
                        item.setExpanded(True)
                page_item.setExpanded(True)
        finally:
            tree.blockSignals(prev_signals)
            tree.setUpdatesEnabled(prev_updates)

    def _sync_tree_selection(self) -> None:
        if self._tree_widget is None:
            return
        self._ensure_tree_item_widget(self._current_question_idx)
        if (item := self._tree_question_items.get(self._current_question_idx)) is not None:
            if self._tree_widget.currentItem() is not item:
                self._tree_widget.setCurrentItem(item)
            return
        for candidate in self._iter_tree_items():
            if candidate.data(0, _TREE_INDEX_ROLE) == self._current_question_idx:
                self._tree_widget.setCurrentItem(candidate)
                return

    def _iter_tree_items(self) -> list[QTreeWidgetItem]:
        if self._tree_widget is None:
            return []
        items: list[QTreeWidgetItem] = []
        for i in range(self._tree_widget.topLevelItemCount()):
            if (top_item := self._tree_widget.topLevelItem(i)) is not None:
                items.extend(self._collect_tree_children(top_item))
        return items

    def _collect_tree_children(self, item: QTreeWidgetItem) -> list[QTreeWidgetItem]:
        items = [item]
        for i in range(item.childCount()):
            if (child := item.child(i)) is not None:
                items.extend(self._collect_tree_children(child))
        return items

    def _on_tree_item_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        target_idx = item.data(0, _TREE_RELATION_TARGET_ROLE)
        if isinstance(target_idx, int) and target_idx in self._visible_index_pos:
            self._select_question(target_idx)
            return
        if isinstance(q_idx := item.data(0, _TREE_INDEX_ROLE), int):
            self._select_question(q_idx)
