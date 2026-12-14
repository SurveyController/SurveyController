from __future__ import annotations

import html
from typing import TYPE_CHECKING, TypeGuard, cast

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QAbstractItemView, QListWidgetItem, QWidget
from qfluentwidgets import ListWidget, SearchLineEdit, isDarkTheme
from shiboken6 import isValid
from surveycore.providers.contracts import SurveyQuestionMeta

from .constants import _get_entry_type_label
from .utils import _apply_label_color, _shorten_text, resolve_config_question_num
from .wizard_search_popup import (
    SEARCH_RESULT_DETAIL_ROLE,
    SEARCH_RESULT_INDEX_ROLE,
    SEARCH_RESULT_TITLE_ROLE,
    QuestionSearchCompleterDelegate,
    apply_search_popup_style,
)

if TYPE_CHECKING:
    from qfluentwidgets import BodyLabel
    from surveycore.core.questions.config import QuestionEntry

    from .wizard_logic_tree import LogicTreeState


def _default_highlight_style() -> str:
    if isDarkTheme():
        return (
            "background-color: rgba(99, 179, 255, 0.30); "
            "color: #ffffff; border-radius: 3px; font-weight: 600;"
        )
    return (
        "background-color: rgba(15, 108, 189, 0.16); "
        "color: #0f6cbd; border-radius: 3px; font-weight: 600;"
    )


class WizardSearchMixin:
    if TYPE_CHECKING:
        entries: list[QuestionEntry]
        _question_search_cache: dict[int, str]
        _searchable_sections_cache: dict[int, list[tuple[str, str, str]]]
        _search_match_indices: list[int]
        _last_search_keyword: str
        _last_search_match_cursor: int
        _search_status_label: BodyLabel | None
        _search_popup: ListWidget | None
        _search_edit: SearchLineEdit | None
        _logic_tree_state: LogicTreeState

        def _get_entry_info(self, idx: int) -> SurveyQuestionMeta: ...
        def _navigate_to_question(self, question_idx: int, animate: bool) -> None: ...
        def isVisible(self) -> bool: ...

    @staticmethod
    def _normalize_search_text(text: str | None) -> str:
        try:
            return "".join(str(text or "").lower().split())
        except Exception:
            return ""

    @staticmethod
    def _build_search_highlight_html(
        text: str, keyword: str, *, highlight_style: str | None = None
    ) -> str:
        raw_text = str(text or "")
        raw_keyword = str(keyword or "").strip()
        if not raw_text:
            return ""
        if not raw_keyword:
            return html.escape(raw_text)
        lower_text, lower_keyword = raw_text.lower(), raw_keyword.lower()
        start = lower_text.find(lower_keyword)
        if start < 0:
            return html.escape(raw_text)

        style = _default_highlight_style() if highlight_style is None else highlight_style
        pieces: list[str] = []
        cursor, kw_len = 0, len(raw_keyword)
        while start >= 0:
            if start > cursor:
                pieces.append(html.escape(raw_text[cursor:start]))
            pieces.append(
                f'<span style="{style}">{html.escape(raw_text[start : start + kw_len])}</span>'
            )
            cursor = start + kw_len
            start = lower_text.find(lower_keyword, cursor)
        if cursor < len(raw_text):
            pieces.append(html.escape(raw_text[cursor:]))
        return "".join(pieces)

    def _iter_searchable_sections(self, idx: int) -> list[tuple[str, str]]:
        info = self._get_entry_info(idx)
        entry = self.entries[idx] if 0 <= idx < len(self.entries) else None
        sections: list[tuple[str, str]] = []

        if title_text := str(
            info.get("title") or getattr(entry, "question_title", "") or ""
        ).strip():
            sections.append(("题干", title_text))
        for key, label in (("option_texts", "选项"), ("row_texts", "矩阵行")):
            if isinstance(raw_values := info.get(key), list):
                sections.extend(
                    (label, text) for value in raw_values if (text := str(value or "").strip())
                )
        raw_attached = (
            getattr(entry, "attached_option_selects", None) if entry is not None else None
        )
        if isinstance(raw_attached, list):
            for item in raw_attached:
                if not isinstance(item, dict):
                    continue
                if opt_text := str(item.get("option_text") or "").strip():
                    sections.append(("嵌入式下拉", opt_text))
                if isinstance(opts := item.get("select_options"), list):
                    sections.extend(
                        ("嵌入式下拉", text) for o in opts if (text := str(o or "").strip())
                    )
        logic_state = getattr(self, "_logic_tree_state", None)
        for attr, label in (("inbound_summary", "显示逻辑"), ("outbound_summary", "跳转逻辑")):
            if isinstance(values := getattr(logic_state, attr, None), dict) and (
                text := str(values.get(idx) or "").strip()
            ):
                sections.append((label, text))
        return sections

    def _get_cached_searchable_sections(self, idx: int) -> list[tuple[str, str, str]]:
        cache = getattr(self, "_searchable_sections_cache", None)
        if cache is None:
            cache = {}
            self._searchable_sections_cache = cache
        if (cached := cache.get(idx)) is not None:
            return cached
        sections = [
            (label, text, self._normalize_search_text(text))
            for label, text in self._iter_searchable_sections(idx)
        ]
        cache[idx] = sections
        return sections

    def _build_question_search_text(self, idx: int) -> str:
        if (cached := self._question_search_cache.get(idx)) is not None:
            return cached
        info = self._get_entry_info(idx)
        chunks = [str(resolve_config_question_num(info, idx + 1) or idx + 1)]
        chunks.extend(norm for _label, _text, norm in self._get_cached_searchable_sections(idx))
        normalized = "".join(chunks)
        self._question_search_cache[idx] = normalized
        return normalized

    def _find_matching_question_indices(self, keyword: str) -> list[int]:
        norm = self._normalize_search_text(keyword)
        if not norm:
            return []
        return [
            idx for idx in range(len(self.entries)) if norm in self._build_question_search_text(idx)
        ]

    def _set_search_status(self, text: str, light: str = "#666666", dark: str = "#bfbfbf") -> None:
        if self._search_status_label is None:
            return
        clean = str(text or "").strip()
        self._search_status_label.setText(clean)
        self._search_status_label.setVisible(bool(clean))
        _apply_label_color(self._search_status_label, light, dark)

    @staticmethod
    def _is_alive_widget[T: QWidget](widget: T | None) -> TypeGuard[T]:
        if widget is None:
            return False
        try:
            return bool(isValid(widget))
        except Exception:
            return False

    def _configure_search_popup(self, search_edit: SearchLineEdit) -> None:
        popup = ListWidget(cast(QWidget, self))
        popup.setWindowFlag(Qt.WindowType.ToolTip, True)
        popup.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        popup.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        popup.setMouseTracking(True)
        popup.setAlternatingRowColors(False)
        popup.setUniformItemSizes(False)
        popup.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        popup.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        popup.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        popup.setItemDelegate(QuestionSearchCompleterDelegate(popup))
        popup.itemClicked.connect(self._activate_search_popup_item)
        popup.itemActivated.connect(self._activate_search_popup_item)
        apply_search_popup_style(popup)
        self._search_popup = popup
        search_edit.installEventFilter(cast(QObject, self))
        popup.installEventFilter(cast(QObject, self))

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        search_edit = getattr(self, "_search_edit", None)
        search_popup = getattr(self, "_search_popup", None)
        popup = search_popup if self._is_alive_widget(search_popup) else None

        if watched is search_edit:
            if event.type() == QEvent.Type.KeyPress and popup is not None and popup.isVisible():
                key = cast(QKeyEvent, event).key()
                if key == Qt.Key.Key_Down:
                    popup.setCurrentRow(min(popup.count() - 1, max(0, popup.currentRow() + 1)))
                    return True
                if key == Qt.Key.Key_Up:
                    popup.setCurrentRow(max(0, popup.currentRow() - 1))
                    return True
                if key == Qt.Key.Key_Escape:
                    self._hide_search_popup()
                    return True
            elif event.type() == QEvent.Type.FocusOut:
                QTimer.singleShot(0, self._hide_search_popup)
        elif watched is search_popup and event.type() == QEvent.Type.KeyPress:
            key = cast(QKeyEvent, event).key()
            if (
                key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and (item := search_popup.currentItem() if search_popup is not None else None)
                is not None
            ):
                self._activate_search_popup_item(item)
                return True
            if key == Qt.Key.Key_Escape:
                self._hide_search_popup()
                if search_edit is not None:
                    search_edit.setFocus()
                return True
        return QObject.eventFilter(cast(QObject, self), watched, event)

    def _build_search_result_item(
        self,
        idx: int,
        keyword: str,
        *,
        normalized_keyword: str | None = None,
        highlight_style: str | None = None,
    ) -> QListWidgetItem:
        info = self._get_entry_info(idx)
        entry = self.entries[idx] if 0 <= idx < len(self.entries) else None
        qnum = str(resolve_config_question_num(info, idx + 1) or idx + 1)
        type_text = _get_entry_type_label(entry) if entry is not None else "题目"
        title_text = str(info.get("title") or getattr(entry, "question_title", "") or "").strip()
        title_line = (
            f"第{qnum}题  [{type_text}] {_shorten_text(title_text or f'[{type_text}]', 48)}"
        )

        norm_kw = (
            self._normalize_search_text(keyword)
            if normalized_keyword is None
            else normalized_keyword
        )
        detail_line = f"题号：第{qnum}题"
        if norm_kw:
            for label, text, norm_text in self._get_cached_searchable_sections(idx):
                if norm_kw in norm_text:
                    detail_line = f"{label}：{_shorten_text(text, 80)}"
                    break

        item = QListWidgetItem(title_line)
        item.setData(SEARCH_RESULT_INDEX_ROLE, idx)
        item.setData(
            SEARCH_RESULT_TITLE_ROLE,
            self._build_search_highlight_html(title_line, keyword, highlight_style=highlight_style),
        )
        item.setData(
            SEARCH_RESULT_DETAIL_ROLE,
            self._build_search_highlight_html(
                detail_line, keyword, highlight_style=highlight_style
            ),
        )
        return item

    def _hide_search_popup(self) -> None:
        if self._is_alive_widget(self._search_popup):
            self._search_popup.hide()
        else:
            self._search_popup = None

    def _refresh_search_popup(self, raw_keyword: str, matches: list[int]) -> None:
        if not self._is_alive_widget(self._search_popup):
            self._search_popup = None
            return
        if not self._is_alive_widget(self._search_edit):
            return

        popup = self._search_popup
        raw_keyword = str(raw_keyword or "").strip()
        if not raw_keyword or not matches:
            popup.clear()
            self._hide_search_popup()
            return

        normalized_keyword = self._normalize_search_text(raw_keyword)
        highlight_style = _default_highlight_style()
        prev_updates = popup.updatesEnabled()
        popup.setUpdatesEnabled(False)
        try:
            popup.clear()
            for idx in matches[:30]:
                popup.addItem(
                    self._build_search_result_item(
                        idx,
                        raw_keyword,
                        normalized_keyword=normalized_keyword,
                        highlight_style=highlight_style,
                    )
                )
        finally:
            popup.setUpdatesEnabled(prev_updates)

        if not self.isVisible() or not self._search_edit.isVisible():
            self._hide_search_popup()
            return

        popup.setCurrentRow(-1)
        popup_width = max(520, self._search_edit.width())
        popup_height = min(320, popup.count() * 52 + popup.frameWidth() * 2 + 4)
        popup.resize(popup_width, max(52, popup_height))
        search_pos = self._search_edit.mapToGlobal(QPoint(0, self._search_edit.height() + 4))
        popup.move(
            search_pos.x() - max(0, (self._search_edit.width() - popup_width) // 2), search_pos.y()
        )
        popup.show()
        popup.raise_()

    def _jump_to_question_from_search(
        self, target_idx: int, matches: list[int], raw_keyword: str, match_cursor: int
    ) -> None:
        self._search_match_indices = matches
        self._last_search_keyword = self._normalize_search_text(raw_keyword)
        self._last_search_match_cursor = match_cursor
        qnum = str(
            resolve_config_question_num(self._get_entry_info(target_idx), target_idx + 1)
            or target_idx + 1
        )
        self._set_search_status(
            f"匹配 {len(matches)} 题，当前定位到第{qnum}题（{match_cursor + 1}/{len(matches)}）",
            "#0f6cbd",
            "#63b3ff",
        )
        self._navigate_to_question(target_idx, animate=True)

    def _activate_search_popup_item(self, item: QListWidgetItem) -> None:
        if item is None:
            return
        try:
            normalized_idx = int(item.data(SEARCH_RESULT_INDEX_ROLE))
        except Exception:
            return
        raw_keyword = self._search_edit.text().strip() if self._search_edit is not None else ""
        matches = self._find_matching_question_indices(raw_keyword)
        if not matches or normalized_idx not in matches:
            matches = [normalized_idx]
        self._hide_search_popup()
        self._jump_to_question_from_search(
            normalized_idx, matches, raw_keyword, matches.index(normalized_idx)
        )

    def _handle_search_return_pressed(self) -> None:
        popup = self._search_popup if self._is_alive_widget(self._search_popup) else None
        if popup is not None and popup.isVisible() and (item := popup.currentItem()) is not None:
            self._activate_search_popup_item(item)
            return
        if self._is_alive_widget(self._search_edit):
            self._handle_question_search(self._search_edit.text())

    def _reset_search_state(self, keyword: str = "") -> None:
        self._search_match_indices = []
        self._last_search_keyword = keyword
        self._last_search_match_cursor = -1

    def _on_search_text_changed(self, text: str) -> None:
        raw_text = str(text or "").strip()
        if not self._normalize_search_text(raw_text):
            self._clear_question_search()
            return
        self._reset_search_state()
        matches = self._find_matching_question_indices(raw_text)
        self._refresh_search_popup(raw_text, matches)
        if matches:
            self._set_search_status(f"匹配 {len(matches)} 题")
        else:
            self._set_search_status(f"未找到“{raw_text}”", "#c42b1c", "#ff99a4")

    def _clear_question_search(self) -> None:
        self._reset_search_state()
        if self._is_alive_widget(self._search_popup):
            self._search_popup.clear()
        else:
            self._search_popup = None
        self._hide_search_popup()
        self._set_search_status("")

    def _handle_question_search(self, keyword: str) -> None:
        raw_keyword = str(keyword or "").strip()
        norm_kw = self._normalize_search_text(raw_keyword)
        if not norm_kw:
            self._clear_question_search()
            return
        matches = self._find_matching_question_indices(norm_kw)
        self._refresh_search_popup(raw_keyword, matches)
        if not matches:
            self._reset_search_state(norm_kw)
            self._set_search_status(f"未找到“{raw_keyword}”", "#c42b1c", "#ff99a4")
            return
        is_same = norm_kw == self._last_search_keyword and matches == self._search_match_indices
        cursor = (
            (self._last_search_match_cursor + 1) % len(matches)
            if is_same and 0 <= self._last_search_match_cursor < len(matches)
            else 0
        )
        self._jump_to_question_from_search(matches[cursor], matches, raw_keyword, cursor)
