from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CardWidget, HorizontalSeparator, LineEdit, PushButton
from surveycore.core.questions.config import QuestionEntry
from surveycore.core.questions.utils import try_parse_random_int_range

from software.app.config import DEFAULT_FILL_TEXT
from software.ui.helpers.theme_style import apply_font
from software.ui.pages.workbench.shared.layout_helpers import hbox, make_button, vbox

from .fill_mode_selector import (
    FILL_MODE_AI,
    FILL_MODE_ID_CARD,
    FILL_MODE_INTEGER,
    FILL_MODE_MOBILE,
    FILL_MODE_NAME,
    FILL_MODE_NONE,
    FillModeSelector,
)
from .utils import _apply_label_color
from .wizard_sections_common import (
    _TEXT_RANDOM_NONE,
    WizardSectionsCommonMixin,
    make_index_label,
    make_transparent_widget,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from qfluentwidgets import CheckBox

    from ..shared.layout_helpers import LayoutItem
    from .editor_types import TextEditsValue
    from .fill_mode_selector import _AiFlagProxy, _ModeGroupProxy

_MODE_PLACEHOLDERS = {
    FILL_MODE_NONE: DEFAULT_FILL_TEXT,
    FILL_MODE_AI: "AI 生成",
    FILL_MODE_NAME: "随机姓名",
    FILL_MODE_MOBILE: "随机手机号",
    FILL_MODE_ID_CARD: "随机身份证",
    FILL_MODE_INTEGER: "随机整数",
}


def _pad_list[T](raw: list[T] | None, length: int, default_factory: Callable[[], T]) -> list[T]:
    result = list(raw) if isinstance(raw, list) else []
    while len(result) < length:
        result.append(default_factory())
    return result


class WizardSectionsTextMixin(WizardSectionsCommonMixin if TYPE_CHECKING else object):
    if TYPE_CHECKING:
        text_container_map: dict[int, QWidget]
        text_add_btn_map: dict[int, PushButton]
        text_random_mode_map: dict[int, str]
        text_random_int_min_edit_map: dict[int, LineEdit]
        text_random_int_max_edit_map: dict[int, LineEdit]
        ai_check_map: dict[int, CheckBox]
        text_edit_map: dict[int, TextEditsValue]
        multi_text_blank_integer_range_edits: dict[int, list[tuple[LineEdit, LineEdit]]]
        multi_text_blank_radio_groups: dict[int, list[_ModeGroupProxy]]
        multi_text_blank_ai_checkboxes: dict[int, list[_AiFlagProxy]]

    def _build_text_section(
        self, idx: int, entry: QuestionEntry, card: CardWidget, card_layout: QVBoxLayout
    ) -> None:
        info_entry = self._get_entry_info(idx)
        if info_entry.get("is_multi_text", False) or entry.question_type == "multi_text":
            self._build_multi_text_matrix_input(
                idx, entry, card, card_layout, max(1, info_entry.get("text_inputs", 0))
            )
            return

        random_mode = self._resolve_text_random_mode(entry)
        random_int_min, random_int_max = self._resolve_text_random_int_range(entry)
        ai_enabled = bool(getattr(entry, "ai_enabled", False)) and random_mode == _TEXT_RANDOM_NONE
        selector, add_btn, text_rows_container, _symbolic_edit, edits = (
            self._build_single_fill_list_editor(
                card,
                card_layout,
                list_label="答案列表",
                initial_mode=FILL_MODE_AI if ai_enabled else random_mode,
                min_value=random_int_min,
                max_value=random_int_max,
                initial_texts=list(entry.texts or [DEFAULT_FILL_TEXT]),
                placeholder_text=DEFAULT_FILL_TEXT,
                symbolic_placeholders=_MODE_PLACEHOLDERS,
                strip_default_text=DEFAULT_FILL_TEXT,
            )
        )
        selector.modeChanged.connect(
            lambda _mode, _sel=selector: self.text_random_mode_map.__setitem__(
                idx, _sel.random_mode()
            )
        )
        self.text_container_map[idx] = text_rows_container
        self.text_add_btn_map[idx] = add_btn
        self.text_random_mode_map[idx] = selector.random_mode()
        self.text_random_int_min_edit_map[idx] = selector.min_edit
        self.text_random_int_max_edit_map[idx] = selector.max_edit
        self._bind_text_ai(idx, [selector])
        self.text_edit_map[idx] = edits

    def _bind_text_ai(self, idx: int, selectors: list[FillModeSelector]) -> None:
        check = self.ai_check_map[idx]
        previous = [selector.random_mode() for selector in selectors]
        enabled = check.isChecked() or all(
            selector.ai_proxy().isChecked() for selector in selectors
        )
        for selector in selectors:
            if enabled or selector.current_mode() != FILL_MODE_AI:
                selector.combo.removeItem(selector.combo.findData(FILL_MODE_AI))

        def toggle(enabled: bool) -> None:
            for index, selector in enumerate(selectors):
                if enabled:
                    previous[index] = selector.current_mode()
                selector.set_mode(FILL_MODE_AI if enabled else previous[index], emit=True)
                selector.setVisible(not enabled)

        check.setChecked(enabled)
        check.toggled.connect(toggle)
        if enabled:
            for selector in selectors:
                selector.set_mode(selector.random_mode())
            toggle(True)

    def _build_multi_text_matrix_input(
        self,
        idx: int,
        entry: QuestionEntry,
        card: CardWidget,
        card_layout: QVBoxLayout,
        blank_count: int,
    ) -> None:
        from surveycore.core.questions.text_shared import MULTI_TEXT_DELIMITER

        saved_modes = _pad_list(
            getattr(entry, "multi_text_blank_modes", None), blank_count, lambda: _TEXT_RANDOM_NONE
        )
        saved_ai_flags = _pad_list(
            getattr(entry, "multi_text_blank_ai_flags", None), blank_count, lambda: False
        )
        saved_int_ranges = _pad_list(
            getattr(entry, "multi_text_blank_int_ranges", None), blank_count, list
        )

        selectors_container = make_transparent_widget(card)
        selectors_layout = vbox(selectors_container, margins=0, spacing=6)
        blank_selectors: list[FillModeSelector] = []
        for blank_idx in range(blank_count):
            range_min, range_max = try_parse_random_int_range(saved_int_ranges[blank_idx]) or (
                None,
                None,
            )
            current_mode = str(saved_modes[blank_idx] or _TEXT_RANDOM_NONE).strip().lower()
            ai_flag = bool(saved_ai_flags[blank_idx])
            selector = FillModeSelector(
                selectors_container,
                leading_label=f"填空{blank_idx + 1}",
                leading_width=48,
                list_label="答案列表",
                min_value=range_min,
                max_value=range_max,
            )
            selector.set_mode(
                FILL_MODE_AI if ai_flag and current_mode == _TEXT_RANDOM_NONE else current_mode,
                emit=False,
            )
            selectors_layout.addWidget(selector)
            blank_selectors.append(selector)
        card_layout.addWidget(selectors_container)

        matrix_panel = make_transparent_widget(card)
        matrix_layout = vbox(
            matrix_panel,
            margins=(0, 4, 0, 0),
            spacing=4,
            items=(HorizontalSeparator(matrix_panel),),
        )

        header_widget = make_transparent_widget(matrix_panel)
        num_spacer, del_spacer = QWidget(header_widget), QWidget(header_widget)
        num_spacer.setFixedWidth(24)
        del_spacer.setFixedWidth(32)
        header_items: list[LayoutItem] = [num_spacer]
        for i in range(blank_count):
            col_label = BodyLabel(f"填空{i + 1}", header_widget)
            apply_font(col_label, px=11, bold=True)
            _apply_label_color(col_label, "#888888", "#a6a6a6")
            header_items.append((col_label, 1))
        header_items.append(del_spacer)
        hbox(header_widget, margins=(0, 4, 0, 2), spacing=8, items=header_items)
        matrix_layout.addWidget(header_widget)

        rows_container = make_transparent_widget(matrix_panel)
        rows_layout = vbox(rows_container, margins=0, spacing=4)
        matrix_layout.addWidget(rows_container)

        row_edits: list[list[LineEdit]] = []

        def sync_column_states() -> None:
            matrix_panel.setVisible(
                any(s.current_mode() == FILL_MODE_NONE for s in blank_selectors)
            )
            for col_idx, sel in enumerate(blank_selectors):
                mode = sel.current_mode()
                use_list = mode == FILL_MODE_NONE
                placeholder = _MODE_PLACEHOLDERS.get(mode, DEFAULT_FILL_TEXT)
                for row in row_edits:
                    if col_idx < len(row):
                        row[col_idx].setEnabled(use_list)
                        row[col_idx].setPlaceholderText(placeholder)

        def add_row(initial_values: list[str] | None = None) -> None:
            values = initial_values if initial_values is not None else [""] * blank_count
            row_widget = make_transparent_widget(rows_container)
            edits_in_row: list[LineEdit] = []
            row_items: list[LayoutItem] = [make_index_label(len(row_edits) + 1, row_widget)]
            for i in range(blank_count):
                edit = LineEdit(row_widget)
                val = str(values[i] if i < len(values) else "").strip()
                edit.setText("" if val == DEFAULT_FILL_TEXT else val)
                edit.setPlaceholderText(DEFAULT_FILL_TEXT)
                edit.setMinimumWidth(72)
                edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                row_items.append((edit, 1))
                edits_in_row.append(edit)
            del_btn = make_button("×", row_widget, fixed_width=32)
            row_items.append(del_btn)
            hbox(row_widget, margins=(0, 2, 0, 2), spacing=8, items=row_items)
            rows_layout.addWidget(row_widget)
            row_edits.append(edits_in_row)

            def remove_row() -> None:
                if len(row_edits) > 1:
                    row_edits.remove(edits_in_row)
                    row_widget.deleteLater()
                    QTimer.singleShot(0, lambda: self._renumber_rows(rows_layout))

            del_btn.clicked.connect(remove_row)
            sync_column_states()

        for text in list(entry.texts or [DEFAULT_FILL_TEXT]):
            parts = text.split(MULTI_TEXT_DELIMITER) if MULTI_TEXT_DELIMITER in text else [text]
            add_row((parts + [""] * blank_count)[:blank_count])

        add_btn = make_button(
            "+ 添加答案组", matrix_panel, fixed_width=120, on_click=lambda _c=False: add_row(None)
        )
        matrix_layout.addLayout(hbox(spacing=8, items=(add_btn, None)))
        card_layout.addWidget(matrix_panel)

        for sel in blank_selectors:
            sel.modeChanged.connect(lambda _mode: sync_column_states())
        self._bind_text_ai(idx, blank_selectors)
        sync_column_states()

        for attr in (
            "multi_text_blank_radio_groups",
            "multi_text_blank_ai_checkboxes",
            "multi_text_blank_integer_range_edits",
        ):
            if not hasattr(self, attr):
                setattr(self, attr, {})

        self.text_edit_map[idx] = row_edits
        self.text_container_map[idx] = rows_container
        self.text_add_btn_map[idx] = add_btn
        self.multi_text_blank_radio_groups[idx] = [sel.group_proxy() for sel in blank_selectors]
        self.multi_text_blank_ai_checkboxes[idx] = [sel.ai_proxy() for sel in blank_selectors]
        self.multi_text_blank_integer_range_edits[idx] = [
            (sel.min_edit, sel.max_edit) for sel in blank_selectors
        ]
