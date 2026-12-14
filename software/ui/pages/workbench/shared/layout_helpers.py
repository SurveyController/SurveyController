from __future__ import annotations

from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from typing import overload

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QBoxLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    ComboBox,
    FluentIconBase,
    LineEdit,
    PushButton,
    SettingCard,
    SettingCardGroup,
)

type LayoutItem = (
    QWidget
    | QLayout
    | int
    | tuple[QLayout | QWidget, int]
    | tuple[QWidget, int, Qt.AlignmentFlag]
    | None
)


def apply_layout_style[L: QLayout](
    layout: L,
    *,
    margins: int | tuple[int, int, int, int] | None = None,
    spacing: int | None = None,
) -> L:
    if margins is not None:
        m = (margins, margins, margins, margins) if isinstance(margins, int) else margins
        layout.setContentsMargins(*m)
    if spacing is not None:
        layout.setSpacing(spacing)
    return layout


def add_layout_items[L: QBoxLayout](layout: L, items: Iterable[LayoutItem]) -> L:
    for item in items:
        if item is None:
            layout.addStretch(1)
        elif isinstance(item, int):
            layout.addSpacing(item)
        elif isinstance(item, QLayout):
            layout.addLayout(item)
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        elif isinstance(item, tuple):
            if len(item) == 3:
                layout.addWidget(*item)
            elif isinstance(item[0], QLayout):
                layout.addLayout(item[0], item[1])
            else:
                layout.addWidget(item[0], item[1])
    return layout


def vbox(
    parent: QWidget | None = None,
    *,
    margins: int | tuple[int, int, int, int] | None = None,
    spacing: int | None = None,
    items: Iterable[LayoutItem] = (),
) -> QVBoxLayout:
    layout = QVBoxLayout(parent) if parent is not None else QVBoxLayout()
    apply_layout_style(layout, margins=margins, spacing=spacing)
    return add_layout_items(layout, items)


def hbox(
    parent: QWidget | None = None,
    *,
    margins: int | tuple[int, int, int, int] | None = None,
    spacing: int | None = None,
    items: Iterable[LayoutItem] = (),
) -> QHBoxLayout:
    layout = QHBoxLayout(parent) if parent is not None else QHBoxLayout()
    apply_layout_style(layout, margins=margins, spacing=spacing)
    return add_layout_items(layout, items)


def attach_setting_card(
    group: SettingCardGroup,
    card: SettingCard,
    *widgets: QWidget,
    right_spacing: int = 16,
    between_spacing: int = 0,
) -> SettingCard:
    for idx, widget in enumerate(widgets):
        if idx > 0 and between_spacing > 0:
            card.hBoxLayout.addSpacing(between_spacing)
        card.hBoxLayout.addWidget(widget, 0, Qt.AlignmentFlag.AlignRight)
    if right_spacing > 0:
        card.hBoxLayout.addSpacing(right_spacing)
    group.addSettingCard(card)
    return card


def make_label(
    text: str = "",
    parent: QWidget | None = None,
    *,
    cls: type[QLabel] = BodyLabel,
    word_wrap: bool = False,
    style: str | None = None,
    min_width: int | None = None,
    fixed_width: int | None = None,
) -> QLabel:
    label = cls(text, parent) if parent is not None else cls(text)
    if word_wrap:
        label.setWordWrap(True)
    if style:
        label.setStyleSheet(style)
    if min_width is not None:
        label.setMinimumWidth(min_width)
    if fixed_width is not None:
        label.setFixedWidth(fixed_width)
    return label


def make_line_edit(
    parent: QWidget | None = None,
    *,
    text: str = "",
    placeholder: str = "",
    min_width: int | None = None,
    fixed_width: int | None = None,
    cls: type[LineEdit] = LineEdit,
) -> LineEdit:
    edit = cls(parent)
    if min_width is not None:
        edit.setMinimumWidth(min_width)
    if fixed_width is not None:
        edit.setFixedWidth(fixed_width)
    if placeholder:
        edit.setPlaceholderText(placeholder)
    if text:
        edit.setText(text)
    return edit


@overload
def make_button[B: PushButton](
    text: str,
    parent: QWidget | None = None,
    *,
    icon: QIcon | FluentIconBase | str | None = None,
    cls: type[B],
    on_click: Callable[..., None] | None = None,
    min_width: int | None = None,
    fixed_width: int | None = None,
    tooltip: str | None = None,
) -> B: ...


@overload
def make_button(
    text: str,
    parent: QWidget | None = None,
    *,
    icon: QIcon | FluentIconBase | str | None = None,
    on_click: Callable[..., None] | None = None,
    min_width: int | None = None,
    fixed_width: int | None = None,
    tooltip: str | None = None,
) -> PushButton: ...


def make_button(
    text: str,
    parent: QWidget | None = None,
    *,
    icon: QIcon | FluentIconBase | str | None = None,
    cls: type[PushButton] = PushButton,
    on_click: Callable[..., None] | None = None,
    min_width: int | None = None,
    fixed_width: int | None = None,
    tooltip: str | None = None,
) -> PushButton:
    btn = cls(text, parent) if parent is not None else cls(text)
    if icon is not None:
        btn.setIcon(icon)
    if min_width is not None:
        btn.setMinimumWidth(min_width)
    if fixed_width is not None:
        btn.setFixedWidth(fixed_width)
    if tooltip:
        btn.setToolTip(tooltip)
    if on_click is not None:
        btn.clicked.connect(on_click)
    return btn


def set_combo_by_data[T](combo: ComboBox, value: T, *, fallback_index: int = 0) -> None:
    idx = combo.findData(value)
    if idx >= 0:
        combo.setCurrentIndex(idx)
    elif fallback_index >= 0 and combo.count() > fallback_index:
        combo.setCurrentIndex(fallback_index)


def populate_combo[T](
    combo: ComboBox,
    items: Iterable[tuple[str, T]],
    *,
    current_data: T | None = None,
    min_width: int | None = None,
    fixed_width: int | None = None,
) -> ComboBox:
    if min_width is not None:
        combo.setMinimumWidth(min_width)
    if fixed_width is not None:
        combo.setFixedWidth(fixed_width)
    for label, data in items:
        combo.addItem(label, userData=data)
    if current_data is not None:
        set_combo_by_data(combo, current_data)
    return combo


@contextmanager
def block_signals(*widgets: QObject) -> Generator[None]:
    prev = [w.blockSignals(True) for w in widgets]
    try:
        yield
    finally:
        for w, state in zip(widgets, prev, strict=False):
            w.blockSignals(state)


__all__ = [
    "LayoutItem",
    "add_layout_items",
    "apply_layout_style",
    "attach_setting_card",
    "block_signals",
    "hbox",
    "make_button",
    "make_label",
    "make_line_edit",
    "populate_combo",
    "set_combo_by_data",
    "vbox",
]
