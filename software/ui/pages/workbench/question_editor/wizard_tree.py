from __future__ import annotations

from typing import TYPE_CHECKING, Any, List

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHBoxLayout, QTreeWidgetItem, QWidget
from qfluentwidgets import BodyLabel, TreeWidget

from software.ui.helpers.theme_style import apply_font

from .constants import _get_entry_type_label
from .utils import _shorten_text, resolve_config_question_num

_VIEW_LOGIC = "logic"
_VIEW_SEQUENTIAL = "sequential"
_TREE_INDEX_ROLE = int(Qt.ItemDataRole.UserRole) + 101
_TREE_RELATION_TARGET_ROLE = _TREE_INDEX_ROLE + 1


class WizardTreeMixin:
    if TYPE_CHECKING:
        entries: List[Any]
        _logic_tree_state: Any
        _visible_indices: List[int]
        _current_question_idx: int
        _current_view_mode: str
        _tree_widget: TreeWidget | None

        def _get_entry_info(self, idx: int) -> Any: ...
        @staticmethod
        def _make_badge(text: str, light: str, dark: str, parent: QWidget) -> Any: ...
        def _select_question(self, idx: int) -> None: ...

    def _visible_indices_for_mode(self) -> List[int]:
        return list(range(len(self.entries)))

    def _build_tree_question_widget(self, idx: int, parent: QWidget) -> QWidget:
        info = self._get_entry_info(idx)
        entry = self.entries[idx]
        qnum = resolve_config_question_num(info, idx + 1) or idx + 1
        title = str(info.title or "").strip() or "未命名题目"

        row = QWidget(parent)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(6)

        number_label = BodyLabel(f"{qnum}.", row)
        apply_font(number_label, px=13, weight=QFont.Weight.DemiBold)
        row_layout.addWidget(number_label, 0, Qt.AlignmentFlag.AlignLeft)

        type_badge = self._make_badge(_get_entry_type_label(entry), "#0f6cbd", "#63b3ff", row)
        row_layout.addWidget(type_badge, 0, Qt.AlignmentFlag.AlignLeft)

        title_label = BodyLabel(_shorten_text(title, 12), row)
        apply_font(title_label, px=13)
        row_layout.addWidget(title_label, 1)
        return row

    def _build_tree_relation_widget(self, relation: Any, parent: QWidget) -> QWidget:
        row = QWidget(parent)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(6)

        relation_kind = str(getattr(relation, "kind", "") or "").strip().lower()
        if relation_kind == "jump":
            badge = self._make_badge("跳题", "#b45309", "#fbbf24", row)
            row_layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignLeft)
        elif relation_kind == "display":
            badge = self._make_badge("条件", "#166534", "#4ade80", row)
            row_layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignLeft)

        label = BodyLabel(_shorten_text(str(getattr(relation, "label", "") or ""), 24), row)
        apply_font(label, px=12)
        row_layout.addWidget(label, 1)
        return row

    def _populate_tree(self) -> None:
        if self._tree_widget is None:
            return
        self._tree_widget.clear()
        self._visible_indices = self._visible_indices_for_mode()

        page_map = self._logic_tree_state.page_map
        for page_num in sorted(page_map):
            page_indices = [idx for idx in page_map[page_num] if idx in self._visible_indices]
            if not page_indices:
                continue
            page_item = QTreeWidgetItem([f"第 {page_num} 页"])
            page_item.setFlags(page_item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            self._tree_widget.addTopLevelItem(page_item)

            for idx in page_indices:
                item = QTreeWidgetItem([""])
                item.setSizeHint(0, QSize(0, 34))
                item.setData(0, _TREE_INDEX_ROLE, idx)
                page_item.addChild(item)
                self._tree_widget.setItemWidget(
                    item, 0, self._build_tree_question_widget(idx, self._tree_widget)
                )

                if (
                    self._current_view_mode == _VIEW_LOGIC
                    and not self._logic_tree_state.has_unknown_logic
                ):
                    for relation in self._logic_tree_state.relations.get(idx, []):
                        relation_item = QTreeWidgetItem([""])
                        relation_item.setSizeHint(0, QSize(0, 30))
                        relation_item.setData(0, _TREE_INDEX_ROLE, idx)
                        relation_item.setData(
                            0,
                            _TREE_RELATION_TARGET_ROLE,
                            relation.target_index if relation.selectable else None,
                        )
                        item.addChild(relation_item)
                        self._tree_widget.setItemWidget(
                            relation_item,
                            0,
                            self._build_tree_relation_widget(relation, self._tree_widget),
                        )
                    if item.childCount() > 0:
                        item.setExpanded(True)
            page_item.setExpanded(True)

    def _sync_tree_selection(self) -> None:
        if self._tree_widget is None:
            return
        for item in self._iter_tree_items():
            item_idx = item.data(0, _TREE_INDEX_ROLE)
            if item_idx == self._current_question_idx:
                self._tree_widget.setCurrentItem(item)
                return

    def _iter_tree_items(self) -> List[QTreeWidgetItem]:
        if self._tree_widget is None:
            return []
        items: List[QTreeWidgetItem] = []
        for i in range(self._tree_widget.topLevelItemCount()):
            top_item = self._tree_widget.topLevelItem(i)
            if top_item is None:
                continue
            items.extend(self._collect_tree_children(top_item))
        return items

    def _collect_tree_children(self, item: QTreeWidgetItem) -> List[QTreeWidgetItem]:
        items = [item]
        for i in range(item.childCount()):
            child = item.child(i)
            if child is not None:
                items.extend(self._collect_tree_children(child))
        return items

    def _on_tree_item_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        target_idx = item.data(0, _TREE_RELATION_TARGET_ROLE)
        if isinstance(target_idx, int) and target_idx in self._visible_indices:
            self._select_question(target_idx)
            return
        question_idx = item.data(0, _TREE_INDEX_ROLE)
        if isinstance(question_idx, int):
            self._select_question(question_idx)
