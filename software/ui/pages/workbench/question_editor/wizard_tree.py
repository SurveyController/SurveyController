from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHBoxLayout, QLabel, QTreeWidgetItem, QWidget
from qfluentwidgets import BodyLabel, TreeWidget, isDarkTheme

from .constants import _get_entry_type_label
from .utils import _shorten_text, resolve_config_question_num

_VIEW_LOGIC = "logic"
_VIEW_SEQUENTIAL = "sequential"
_TREE_INDEX_ROLE = int(Qt.ItemDataRole.UserRole) + 101
_TREE_RELATION_TARGET_ROLE = _TREE_INDEX_ROLE + 1

_TREE_BADGE_STYLES: dict[tuple[str, bool], str] = {}


def _tree_badge_style(bg: str, dark: bool) -> str:
    key = (bg, dark)
    cached = _TREE_BADGE_STYLES.get(key)
    if cached is not None:
        return cached
    fg = "#111827" if dark else "#ffffff"
    style = (
        f"background-color: {bg}; color: {fg}; border-radius: 9px;"
        " padding: 1px 6px; font-size: 11px; font-weight: 600;"
    )
    _TREE_BADGE_STYLES[key] = style
    return style


_TREE_IMMEDIATE_WIDGET_LIMIT = 24


class WizardTreeMixin:
    if TYPE_CHECKING:
        entries: list[Any]
        _logic_tree_state: Any
        _visible_indices: list[int]
        _visible_index_pos: dict[int, int]
        _tree_question_items: dict[int, QTreeWidgetItem]
        _current_question_idx: int
        _current_view_mode: str
        _tree_widget: TreeWidget | None

        def _get_entry_info(self, idx: int) -> Any: ...
        @staticmethod
        def _make_badge(text: str, light: str, dark: str, parent: QWidget) -> Any: ...
        def _select_question(self, idx: int) -> None: ...

    def _visible_indices_for_mode(self) -> list[int]:
        return list(range(len(self.entries)))

    def _make_tree_badge(
        self, text: str, light: str, dark: str, parent: QWidget, is_dark: bool
    ) -> QLabel:
        badge = QLabel(text, parent)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet(_tree_badge_style(dark if is_dark else light, is_dark))
        return badge

    def _build_tree_question_widget(
        self,
        idx: int,
        parent: QWidget,
        *,
        num_font: QFont,
        title_font: QFont,
        is_dark: bool,
        lightweight: bool = False,
    ) -> QWidget:
        info = self._get_entry_info(idx)
        entry = self.entries[idx]
        qnum = resolve_config_question_num(info, idx + 1) or idx + 1
        title = str(info.title or "").strip() or "未命名题目"

        row = QWidget(parent)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(6)

        label_cls = QLabel if lightweight else BodyLabel
        number_label = label_cls(f"{qnum}.", row)
        number_label.setFont(num_font)
        row_layout.addWidget(number_label, 0, Qt.AlignmentFlag.AlignLeft)

        type_badge = self._make_tree_badge(
            _get_entry_type_label(entry), "#0f6cbd", "#63b3ff", row, is_dark
        )
        row_layout.addWidget(type_badge, 0, Qt.AlignmentFlag.AlignLeft)

        title_label = label_cls(_shorten_text(title, 12), row)
        title_label.setFont(title_font)
        row_layout.addWidget(title_label, 1)
        return row

    def _build_tree_relation_widget(
        self,
        relation: Any,
        parent: QWidget,
        *,
        rel_font: QFont,
        is_dark: bool,
        lightweight: bool = False,
    ) -> QWidget:
        row = QWidget(parent)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(6)

        relation_kind = str(getattr(relation, "kind", "") or "").strip().lower()
        if relation_kind == "jump":
            badge = self._make_tree_badge("跳题", "#b45309", "#fbbf24", row, is_dark)
            row_layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignLeft)
        elif relation_kind == "display":
            badge = self._make_tree_badge("条件", "#166534", "#4ade80", row, is_dark)
            row_layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignLeft)

        label_cls = QLabel if lightweight else BodyLabel
        label = label_cls(_shorten_text(str(getattr(relation, "label", "") or ""), 24), row)
        label.setFont(rel_font)
        row_layout.addWidget(label, 1)
        return row

    def _ensure_tree_item_widget(self, idx: int) -> None:
        tree = self._tree_widget
        if tree is None:
            return
        deferred = getattr(self, "_deferred_tree_items", None)
        if not deferred or idx not in deferred:
            return
        item = deferred.pop(idx, None)
        if item is None:
            return
        num_font, title_font, rel_font, is_dark = self._tree_render_context
        item.setText(0, "")
        tree.setItemWidget(
            item,
            0,
            self._build_tree_question_widget(
                idx,
                tree,
                num_font=num_font,
                title_font=title_font,
                is_dark=is_dark,
                lightweight=True,
            ),
        )
        deferred_rels = getattr(self, "_deferred_tree_relations", None)
        if deferred_rels:
            for rel_item, relation in deferred_rels.pop(idx, ()):
                rel_item.setText(0, "")
                tree.setItemWidget(
                    rel_item,
                    0,
                    self._build_tree_relation_widget(
                        relation,
                        tree,
                        rel_font=rel_font,
                        is_dark=is_dark,
                        lightweight=True,
                    ),
                )

    def _populate_tree(self) -> None:
        tree = self._tree_widget
        if tree is None:
            return
        self._visible_indices = self._visible_indices_for_mode()
        self._visible_index_pos = {idx: pos for pos, idx in enumerate(self._visible_indices)}
        visible_set = self._visible_index_pos
        self._tree_question_items = {}
        self._deferred_tree_items: dict[int, QTreeWidgetItem] = {}
        self._deferred_tree_relations: dict[int, list[tuple[QTreeWidgetItem, Any]]] = {}

        base_font = tree.font()
        num_font = QFont(base_font)
        num_font.setPixelSize(13)
        num_font.setWeight(QFont.Weight.DemiBold)
        title_font = QFont(base_font)
        title_font.setPixelSize(13)
        rel_font = QFont(base_font)
        rel_font.setPixelSize(12)
        is_dark = isDarkTheme()
        self._tree_render_context = (num_font, title_font, rel_font, is_dark)
        show_logic = (
            self._current_view_mode == _VIEW_LOGIC and not self._logic_tree_state.has_unknown_logic
        )
        question_size = QSize(0, 34)
        relation_size = QSize(0, 30)

        prev_updates = tree.updatesEnabled()
        prev_signals = tree.blockSignals(True)
        tree.setUpdatesEnabled(False)
        try:
            tree.clear()
            page_map = self._logic_tree_state.page_map
            relations_map = self._logic_tree_state.relations
            mounted_count = 0
            for page_num in sorted(page_map):
                page_indices = [idx for idx in page_map[page_num] if idx in visible_set]
                if not page_indices:
                    continue
                page_item = QTreeWidgetItem([f"第 {page_num} 页"])
                page_item.setFlags(page_item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                tree.addTopLevelItem(page_item)

                for idx in page_indices:
                    mount_now = mounted_count < _TREE_IMMEDIATE_WIDGET_LIMIT
                    if mount_now:
                        item = QTreeWidgetItem([""])
                    else:
                        info = self._get_entry_info(idx)
                        entry = self.entries[idx]
                        qnum = resolve_config_question_num(info, idx + 1) or idx + 1
                        title = str(info.title or "").strip() or "未命名题目"
                        item = QTreeWidgetItem(
                            [f"{qnum}. [{_get_entry_type_label(entry)}] {_shorten_text(title, 14)}"]
                        )
                    item.setSizeHint(0, question_size)
                    item.setData(0, _TREE_INDEX_ROLE, idx)
                    page_item.addChild(item)
                    self._tree_question_items[idx] = item
                    if mount_now:
                        tree.setItemWidget(
                            item,
                            0,
                            self._build_tree_question_widget(
                                idx,
                                tree,
                                num_font=num_font,
                                title_font=title_font,
                                is_dark=is_dark,
                            ),
                        )
                    else:
                        self._deferred_tree_items[idx] = item
                    mounted_count += 1

                    if show_logic:
                        relations = relations_map.get(idx)
                        if relations:
                            deferred_rel_list: list[tuple[QTreeWidgetItem, Any]] = []
                            for relation in relations:
                                if mount_now:
                                    relation_item = QTreeWidgetItem([""])
                                else:
                                    rel_kind = (
                                        str(getattr(relation, "kind", "") or "").strip().lower()
                                    )
                                    prefix = (
                                        "跳题"
                                        if rel_kind == "jump"
                                        else "条件"
                                        if rel_kind == "display"
                                        else ""
                                    )
                                    rel_text = _shorten_text(
                                        str(getattr(relation, "label", "") or ""), 24
                                    )
                                    relation_item = QTreeWidgetItem(
                                        [f"[{prefix}] {rel_text}" if prefix else rel_text]
                                    )
                                relation_item.setSizeHint(0, relation_size)
                                relation_item.setData(0, _TREE_INDEX_ROLE, idx)
                                relation_item.setData(
                                    0,
                                    _TREE_RELATION_TARGET_ROLE,
                                    relation.target_index if relation.selectable else None,
                                )
                                item.addChild(relation_item)
                                if mount_now:
                                    tree.setItemWidget(
                                        relation_item,
                                        0,
                                        self._build_tree_relation_widget(
                                            relation,
                                            tree,
                                            rel_font=rel_font,
                                            is_dark=is_dark,
                                        ),
                                    )
                                else:
                                    deferred_rel_list.append((relation_item, relation))
                            if deferred_rel_list:
                                self._deferred_tree_relations[idx] = deferred_rel_list
                            item.setExpanded(True)
                page_item.setExpanded(True)
        finally:
            tree.blockSignals(prev_signals)
            tree.setUpdatesEnabled(prev_updates)

    def _sync_tree_selection(self) -> None:
        if self._tree_widget is None:
            return
        self._ensure_tree_item_widget(self._current_question_idx)
        item = self._tree_question_items.get(self._current_question_idx)
        if item is not None:
            if self._tree_widget.currentItem() is not item:
                self._tree_widget.setCurrentItem(item)
            return
        for candidate in self._iter_tree_items():
            item_idx = candidate.data(0, _TREE_INDEX_ROLE)
            if item_idx == self._current_question_idx:
                self._tree_widget.setCurrentItem(candidate)
                return

    def _iter_tree_items(self) -> list[QTreeWidgetItem]:
        if self._tree_widget is None:
            return []
        items: list[QTreeWidgetItem] = []
        for i in range(self._tree_widget.topLevelItemCount()):
            top_item = self._tree_widget.topLevelItem(i)
            if top_item is None:
                continue
            items.extend(self._collect_tree_children(top_item))
        return items

    def _collect_tree_children(self, item: QTreeWidgetItem) -> list[QTreeWidgetItem]:
        items = [item]
        for i in range(item.childCount()):
            child = item.child(i)
            if child is not None:
                items.extend(self._collect_tree_children(child))
        return items

    def _on_tree_item_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        target_idx = item.data(0, _TREE_RELATION_TARGET_ROLE)
        if isinstance(target_idx, int) and target_idx in self._visible_index_pos:
            self._select_question(target_idx)
            return
        question_idx = item.data(0, _TREE_INDEX_ROLE)
        if isinstance(question_idx, int):
            self._select_question(question_idx)
