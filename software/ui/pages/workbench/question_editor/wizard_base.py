from __future__ import annotations

from typing import Any, cast

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLayout,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CardWidget,
    FluentStyleSheet,
    LineEdit,
    PopUpAniStackedWidget,
    PrimaryPushButton,
    PushButton,
    ScrollArea,
    SearchLineEdit,
    TreeWidget,
)
from surveycore.core.questions.config import QuestionEntry
from surveycore.models import OptionFillText
from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.config.codec import clone_question_entries
from software.ui.helpers.theme_style import (
    apply_font,
    apply_splitter_handle_style,
    apply_transparent_scroll_area,
)
from software.ui.widgets.no_wheel import NoWheelSlider

from . import wizard_result_builder
from .multilevel_editor import MultilevelDropdownEditor
from .question_media_preview import MediaFetcher
from .utils import _apply_label_color, build_entry_info_list
from .wizard_cards import WizardCardsMixin
from .wizard_logic_tree import build_logic_tree_state
from .wizard_search import WizardSearchMixin
from .wizard_sections import WizardSectionsMixin
from .wizard_tree import _VIEW_LOGIC, _VIEW_SEQUENTIAL, WizardTreeMixin

_LEFT_PANEL_MIN_WIDTH = 240
_LEFT_PANEL_MAX_WIDTH = 520
_RIGHT_PANEL_MIN_WIDTH = 420
_RIGHT_CONTENT_MIN_WIDTH = 320


class _CurrentPagePopUpStackedWidget(PopUpAniStackedWidget):
    def hasHeightForWidth(self) -> bool:
        current = self.currentWidget()
        if current is not None:
            return current.hasHeightForWidth()
        return super().hasHeightForWidth()

    def heightForWidth(self, width: int) -> int:
        current = self.currentWidget()
        if current is not None and current.hasHeightForWidth():
            return current.heightForWidth(width)
        return super().heightForWidth(width)

    def sizeHint(self) -> QSize:
        current = self.currentWidget()
        if current is not None:
            return current.sizeHint()
        return super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        current = self.currentWidget()
        if current is not None:
            return current.minimumSizeHint()
        return super().minimumSizeHint()

    def setCurrentIndex(self, *args, **kwargs) -> None:
        super().setCurrentIndex(*args, **kwargs)
        self.updateGeometry()

    def setCurrentWidget(self, *args, **kwargs) -> None:
        super().setCurrentWidget(*args, **kwargs)
        self.updateGeometry()

    def addWidgetFast(self, widget: QWidget) -> int:
        return QStackedWidget.addWidget(self, widget)

    def setCurrentWidgetFast(self, widget: QWidget) -> None:
        idx = self.indexOf(widget)
        if idx >= 0:
            QStackedWidget.setCurrentIndex(self, idx)
        self.updateGeometry()


class QuestionWizardBase(
    WizardTreeMixin,
    WizardSearchMixin,
    WizardCardsMixin,
    WizardSectionsMixin,
):
    def _init_wizard_state(
        self,
        entries: list[QuestionEntry],
        info: list[SurveyQuestionMeta | dict[str, Any]],
        *,
        reliability_mode_enabled: bool = True,
        media_fetcher: MediaFetcher | None = None,
        embedded: bool = False,
    ) -> None:
        self._embedded = bool(embedded)
        self.entries = entries
        raw_info = list(info or [])
        self.info = build_entry_info_list(self.entries, raw_info)
        self._logic_tree_state = build_logic_tree_state(self.info)
        self.reliability_mode_enabled = reliability_mode_enabled
        self.media_fetcher = media_fetcher

        self.slider_map: dict[int, list[NoWheelSlider]] = {}
        self.multilevel_map: dict[int, MultilevelDropdownEditor] = {}
        self.matrix_row_slider_map: dict[int, list[list[NoWheelSlider]]] = {}
        self.text_edit_map: dict[int, wizard_result_builder.TextEditsValue] = {}
        self.ai_check_map: dict[int, Any] = {}
        self.text_container_map: dict[int, QWidget] = {}
        self.text_add_btn_map: dict[int, PushButton] = {}
        self.location_combo_map: dict[int, list[Any]] = {}
        self.text_random_mode_map: dict[int, str] = {}
        self.text_random_int_min_edit_map: dict[int, LineEdit] = {}
        self.text_random_int_max_edit_map: dict[int, LineEdit] = {}
        self.multi_text_blank_integer_range_edits: dict[int, list[tuple[LineEdit, LineEdit]]] = {}
        self.bias_preset_map: dict[int, Any] = {}
        self.attached_select_slider_map: dict[int, list[dict[str, Any]]] = {}
        self.option_fill_edit_map: dict[int, dict[int, list[LineEdit]]] = {}
        self.option_fill_state_map: dict[int, dict[int, dict[str, Any]]] = {}
        self.multi_text_blank_radio_groups: dict[int, list[Any]] = {}
        self.multi_text_blank_ai_checkboxes: dict[int, list[Any]] = {}
        self._entry_snapshots: list[QuestionEntry] = clone_question_entries(entries)
        self._question_cards: dict[int, QWidget] = {}
        self._visible_indices: list[int] = list(range(len(self.entries)))
        self._visible_index_pos: dict[int, int] = {
            idx: pos for pos, idx in enumerate(self._visible_indices)
        }
        self._question_search_cache: dict[int, str] = {}
        self._searchable_sections_cache: dict[int, list[tuple[str, str, str]]] = {}
        self._tree_question_items: dict[int, Any] = {}
        self._last_synced_content_width = 0
        self._page_synced_width: dict[int, int] = {}
        self._search_match_indices: list[int] = []
        self._last_search_keyword = ""
        self._last_search_match_cursor = -1
        self._current_question_idx = self._visible_indices[0] if self._visible_indices else 0
        self._current_view_mode = (
            _VIEW_SEQUENTIAL if self._logic_tree_state.has_unknown_logic else _VIEW_LOGIC
        )
        self._screen_change_bound = False
        self._validation_error_dialog = None

        self._search_edit: SearchLineEdit | None = None
        self._search_status_label: BodyLabel | None = None
        self._search_popup: Any | None = None
        self._tree_widget: TreeWidget | None = None
        self._detail_scroll: ScrollArea | None = None
        self._detail_stack: PopUpAniStackedWidget | None = None
        self._empty_page: QWidget | None = None
        self._content_splitter: QSplitter | None = None
        self._entry_card_widgets: dict[int, QWidget] = {}
        self._prev_button: PushButton | None = None
        self._next_button: PushButton | None = None
        self._splitter_guarding = False
        self._detail_sync_pending = False

        self._build_ui()
        self._populate_tree()
        if self._visible_indices:
            self._select_question(self._visible_indices[0])
        else:
            self._show_empty_state()

    def _build_ui(self) -> None:
        host = cast(Any, self)
        layout = QVBoxLayout(host)
        if self._embedded:
            layout.setContentsMargins(16, 4, 16, 12)
            layout.setSpacing(8)
        else:
            layout.setContentsMargins(20, 16, 20, 16)
            layout.setSpacing(12)

        search_edit = SearchLineEdit(host)
        search_edit.setPlaceholderText("搜索题号、题干、选项、逻辑摘要")
        search_edit.setFixedWidth(320 if self._embedded else 360)
        search_edit.setFixedHeight(32)
        search_edit.searchSignal.connect(self._handle_search)
        search_edit.textChanged.connect(self._on_search_text_changed)
        search_edit.returnPressed.connect(self._handle_search_return_pressed)
        self._search_edit = search_edit
        self._configure_search_popup(search_edit)

        if not self._embedded:
            top_row = QHBoxLayout()
            top_row.setContentsMargins(0, 0, 0, 0)
            top_row.setSpacing(12)
            top_row.addStretch(1)
            top_row.addWidget(search_edit)
            top_row.addStretch(1)
            layout.addLayout(top_row)

        status_label = BodyLabel("", host)
        apply_font(status_label, px=12)
        _apply_label_color(status_label, "#666666", "#bfbfbf")
        status_label.hide()
        self._search_status_label = status_label
        layout.addWidget(status_label)

        splitter = QSplitter(Qt.Orientation.Horizontal, host)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        apply_splitter_handle_style(splitter)
        self._content_splitter = splitter
        layout.addWidget(splitter, 1)

        left_card = CardWidget(host)
        left_layout = QVBoxLayout(left_card)
        left_layout.setContentsMargins(10, 10, 10, 10)
        left_layout.setSpacing(8)
        tree = TreeWidget(left_card)
        tree.setHeaderHidden(True)
        tree.itemClicked.connect(self._on_tree_item_clicked)
        tree.itemActivated.connect(self._on_tree_item_clicked)
        self._tree_widget = tree
        left_layout.addWidget(tree, 1)
        left_card.setMinimumWidth(_LEFT_PANEL_MIN_WIDTH)
        left_card.setMaximumWidth(_LEFT_PANEL_MAX_WIDTH)
        splitter.addWidget(left_card)

        right_card = CardWidget(host)
        right_layout = QVBoxLayout(right_card)
        right_layout.setContentsMargins(8, 8, 8, 8)
        right_layout.setSpacing(0)
        detail_scroll = ScrollArea(right_card)
        detail_scroll.setWidgetResizable(True)
        detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        detail_stack = _CurrentPagePopUpStackedWidget(right_card)
        FluentStyleSheet.LINE_EDIT.apply(detail_stack)
        cast(QLayout, detail_stack.layout()).setSizeConstraint(
            QLayout.SizeConstraint.SetNoConstraint
        )
        detail_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        detail_scroll.setWidget(detail_stack)
        detail_scroll.enableTransparentBackground()
        apply_transparent_scroll_area(detail_scroll)
        self._detail_scroll = detail_scroll
        self._detail_stack = detail_stack
        detail_scroll.viewport().installEventFilter(host)
        right_layout.addWidget(detail_scroll, 1)
        right_card.setMinimumWidth(_RIGHT_PANEL_MIN_WIDTH)
        splitter.addWidget(right_card)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([320, 820])
        splitter.splitterMoved.connect(self._clamp_splitter_sizes)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)
        btn_row.addStretch(1)
        prev_btn = PushButton("上一题", host)
        next_btn = PushButton("下一题", host)
        cancel_btn = PushButton("取消", host)
        ok_btn = PrimaryPushButton("保存", host)
        for btn in (prev_btn, next_btn, cancel_btn, ok_btn):
            btn.setFixedHeight(34)
        prev_btn.clicked.connect(self._go_prev)
        next_btn.clicked.connect(self._go_next)
        cancel_btn.clicked.connect(host.reject)
        ok_btn.clicked.connect(host.accept)
        self._prev_button = prev_btn
        self._next_button = next_btn
        btn_row.addWidget(prev_btn)
        btn_row.addWidget(next_btn)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        layout.addLayout(btn_row)

        self._set_search_status("")

    def _clamp_splitter_sizes(self, *_args) -> None:
        splitter = self._content_splitter
        if splitter is None or self._splitter_guarding:
            return
        sizes = splitter.sizes()
        if len(sizes) < 2:
            return
        total_width = sum(sizes)
        if total_width <= 0:
            return
        max_left = max(
            _LEFT_PANEL_MIN_WIDTH,
            min(_LEFT_PANEL_MAX_WIDTH, total_width - _RIGHT_PANEL_MIN_WIDTH),
        )
        left_width = max(_LEFT_PANEL_MIN_WIDTH, min(sizes[0], max_left))
        right_width = max(_RIGHT_PANEL_MIN_WIDTH, total_width - left_width)
        if [left_width, right_width] == sizes[:2]:
            return
        self._splitter_guarding = True
        try:
            splitter.setSizes([left_width, right_width])
        finally:
            self._splitter_guarding = False
        QTimer.singleShot(0, self._sync_detail_content_width)

    def _sync_detail_content_width(self) -> None:
        self._detail_sync_pending = False
        detail_scroll = self._detail_scroll
        detail_stack = self._detail_stack
        if detail_scroll is None or detail_stack is None:
            return

        viewport = detail_scroll.viewport()
        viewport_width = viewport.width() if viewport is not None else detail_scroll.width()
        if viewport_width <= 0:
            return
        content_width = max(_RIGHT_CONTENT_MIN_WIDTH, viewport_width)

        if self._last_synced_content_width != content_width:
            self._last_synced_content_width = content_width
            detail_stack.setMinimumWidth(content_width)
            detail_stack.setMaximumWidth(content_width)
            if self._empty_page is not None:
                self._empty_page.setMinimumWidth(content_width)
                self._empty_page.setMaximumWidth(content_width)

        current_page = detail_stack.currentWidget()
        if current_page is not None:
            page_id = id(current_page)
            if self._page_synced_width.get(page_id) != content_width:
                self._page_synced_width[page_id] = content_width
                current_page.setMinimumWidth(content_width)
                current_page.setMaximumWidth(content_width)
                current_card = self._entry_card_widgets.get(self._current_question_idx)
                if current_card is not None:
                    current_card.setMinimumWidth(content_width)
                    current_card.setMaximumWidth(content_width)
                current_page.updateGeometry()
            current_height = max(1, current_page.minimumSizeHint().height())
            if current_page.hasHeightForWidth():
                current_height = max(current_height, current_page.heightForWidth(content_width))
            if detail_stack.minimumHeight() != current_height:
                detail_stack.setMinimumHeight(current_height)
        detail_stack.updateGeometry()

    def eventFilter(self, watched, event) -> bool:
        viewport_resized = (
            event.type() == QEvent.Type.Resize
            and self._detail_scroll is not None
            and watched is self._detail_scroll.viewport()
        )
        current_page_changed = (
            event.type() == QEvent.Type.LayoutRequest
            and self._detail_stack is not None
            and watched is self._detail_stack.currentWidget()
        )
        if viewport_resized or current_page_changed:
            if not self._detail_sync_pending:
                self._detail_sync_pending = True
                QTimer.singleShot(0, self._sync_detail_content_width)
        return super().eventFilter(watched, event)

    def _reset_detail_scroll_position(self) -> None:
        if self._detail_scroll is None:
            return
        self._detail_scroll.verticalScrollBar().setValue(0)

    def resizeEvent(self, event: QResizeEvent) -> None:
        cast(Any, super()).resizeEvent(event)
        QTimer.singleShot(0, self._clamp_splitter_sizes)
        QTimer.singleShot(0, self._sync_detail_content_width)

    def showEvent(self, event: QShowEvent) -> None:
        cast(Any, super()).showEvent(event)
        QTimer.singleShot(0, self._clamp_splitter_sizes)
        QTimer.singleShot(0, self._sync_detail_content_width)

    def _show_empty_state(self) -> None:
        if self._detail_stack is None:
            return
        if self._empty_page is None:
            page = QWidget(self._detail_stack)
            page_layout = QVBoxLayout(page)
            page.installEventFilter(cast(Any, self))
            page_layout.setContentsMargins(0, 0, 0, 0)
            empty = BodyLabel("当前无题目需要配置", page)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            apply_font(empty, px=14)
            empty.setContentsMargins(40, 40, 40, 40)
            _apply_label_color(empty, "#888888", "#bfbfbf")
            page_layout.addWidget(empty)
            self._detail_stack.addWidget(page)
            self._empty_page = page
        self._detail_stack.setCurrentWidget(self._empty_page)
        if self._prev_button is not None:
            self._prev_button.setEnabled(False)
        if self._next_button is not None:
            self._next_button.setEnabled(False)

    def _navigate_to_question(self, question_idx: int, animate: bool = False) -> None:
        _ = animate
        self._select_question(question_idx)

    def _select_question(self, idx: int) -> None:
        if idx not in self._visible_index_pos:
            return
        self._current_question_idx = idx
        self._render_current_question()
        self._sync_tree_selection()
        self._update_nav_buttons()

    def _render_current_question(self) -> None:
        if self._detail_stack is None:
            return
        if not (0 <= self._current_question_idx < len(self.entries)):
            return
        page = self._question_cards.get(self._current_question_idx)
        if page is None:
            card = self._build_entry_card(
                self._current_question_idx,
                self.entries[self._current_question_idx],
                self._detail_stack,
            )
            card.installEventFilter(cast(Any, self))
            self._entry_card_widgets[self._current_question_idx] = card
            self._question_cards[self._current_question_idx] = card
            if hasattr(self._detail_stack, "addWidgetFast"):
                cast(_CurrentPagePopUpStackedWidget, self._detail_stack).addWidgetFast(card)
            else:
                self._detail_stack.addWidget(card)
            page = card
        if hasattr(self._detail_stack, "setCurrentWidgetFast"):
            cast(_CurrentPagePopUpStackedWidget, self._detail_stack).setCurrentWidgetFast(page)
        else:
            self._detail_stack.setCurrentWidget(page)
        if not self._detail_sync_pending:
            self._detail_sync_pending = True
            QTimer.singleShot(0, self._sync_detail_content_width)
        self._reset_detail_scroll_position()

    def _update_nav_buttons(self) -> None:
        if self._prev_button is None or self._next_button is None:
            return
        if not self._visible_indices:
            self._prev_button.setEnabled(False)
            self._next_button.setEnabled(False)
            return
        current_pos = self._visible_index_pos.get(self._current_question_idx, 0)
        self._prev_button.setEnabled(current_pos > 0)
        self._next_button.setEnabled(current_pos < len(self._visible_indices) - 1)

    def _go_prev(self) -> None:
        current_pos = self._visible_index_pos.get(self._current_question_idx)
        if current_pos is not None and current_pos > 0:
            self._select_question(self._visible_indices[current_pos - 1])

    def _go_next(self) -> None:
        current_pos = self._visible_index_pos.get(self._current_question_idx)
        if current_pos is not None and current_pos < len(self._visible_indices) - 1:
            self._select_question(self._visible_indices[current_pos + 1])

    def _handle_search(self, keyword: str) -> None:
        self._handle_question_search(keyword)

    def get_results(self) -> dict[int, Any]:
        return wizard_result_builder.get_results(self)

    def get_text_results(self) -> dict[int, list[str]]:
        return wizard_result_builder.get_text_results(self)

    def get_location_results(self) -> dict[int, list[str]]:
        return wizard_result_builder.get_location_results(self)

    def get_option_fill_results(self) -> dict[int, list[OptionFillText]]:
        return wizard_result_builder.get_option_fill_results(self)

    def get_text_random_modes(self) -> dict[int, str]:
        return wizard_result_builder.get_text_random_modes(self)

    def get_text_random_int_ranges(self) -> dict[int, list[int]]:
        return wizard_result_builder.get_text_random_int_ranges(self)

    def get_multi_text_blank_modes(self) -> dict[int, list[str]]:
        return wizard_result_builder.get_multi_text_blank_modes(self)

    def get_multi_text_blank_int_ranges(self) -> dict[int, list[list[int]]]:
        return wizard_result_builder.get_multi_text_blank_int_ranges(self)

    def get_multi_text_blank_ai_flags(self) -> dict[int, list[bool]]:
        return wizard_result_builder.get_multi_text_blank_ai_flags(self)

    def get_ai_flags(self) -> dict[int, bool]:
        return wizard_result_builder.get_ai_flags(self)

    def get_attached_select_results(self) -> dict[int, list[dict[str, Any]]]:
        return wizard_result_builder.get_attached_select_results(self)

    def get_bias_presets(self) -> dict[int, Any]:
        return wizard_result_builder.get_bias_presets(self)

    def get_dimensions(self) -> dict[int, str | None]:
        return wizard_result_builder.get_dimensions(self)
