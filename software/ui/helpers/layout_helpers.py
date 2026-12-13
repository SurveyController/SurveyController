from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    CardWidget,
    ElevatedCardWidget,
    IconWidget,
    IndeterminateProgressRing,
    ScrollArea,
)

from software.ui.helpers.theme_style import (
    apply_transparent_scroll_area,
    apply_transparent_surface,
)

__all__ = [
    "make_card_layout",
    "make_hbox",
    "make_icon_row",
    "make_spinner",
    "make_vbox",
    "setup_centered_scroll_page",
    "setup_scroll_area",
]


def _configure_box(layout, margins: tuple[int, int, int, int], spacing: int, align):
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    if align is not None:
        layout.setAlignment(align)
    return layout


def make_vbox(parent=None, *, margins=(0, 0, 0, 0), spacing=0, align=None) -> QVBoxLayout:
    return _configure_box(
        QVBoxLayout(parent) if parent is not None else QVBoxLayout(), margins, spacing, align
    )


def make_hbox(parent=None, *, margins=(0, 0, 0, 0), spacing=0, align=None) -> QHBoxLayout:
    return _configure_box(
        QHBoxLayout(parent) if parent is not None else QHBoxLayout(), margins, spacing, align
    )


def setup_scroll_area(scroll: ScrollArea, *, view_name: str | None = None) -> QWidget:
    view = QWidget(scroll)
    if view_name:
        view.setObjectName(view_name)
    apply_transparent_surface(view)
    scroll.setWidget(view)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    apply_transparent_scroll_area(scroll)
    return view


def setup_centered_scroll_page(
    scroll: ScrollArea,
    *,
    max_width: int = 860,
    host_margins: tuple[int, int, int, int] = (20, 16, 20, 20),
    content_margins: tuple[int, int, int, int] = (0, 0, 0, 0),
    spacing: int = 16,
    align: Qt.AlignmentFlag | None = None,
    view_name: str | None = None,
    content_name: str | None = None,
) -> tuple[QWidget, QWidget, QVBoxLayout]:
    view = setup_scroll_area(scroll, view_name=view_name)
    host_layout = make_hbox(view, margins=host_margins)
    host_layout.addStretch(1)
    container = QWidget(view)
    if content_name:
        container.setObjectName(content_name)
    apply_transparent_surface(container)
    container.setMaximumWidth(max_width)
    container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    host_layout.addWidget(container, 1000)
    host_layout.addStretch(1)
    return (
        view,
        container,
        make_vbox(container, margins=content_margins, spacing=spacing, align=align),
    )


def make_card_layout(
    parent: QWidget, *, margins=(20, 16, 20, 16), spacing=8, align=None, elevated: bool = False
) -> tuple[CardWidget, QVBoxLayout]:
    card: CardWidget = ElevatedCardWidget(parent) if elevated else CardWidget(parent)
    return card, make_vbox(card, margins=margins, spacing=spacing, align=align)


def make_spinner(
    parent: QWidget, *, size: int = 16, hidden: bool = True
) -> IndeterminateProgressRing:
    spinner = IndeterminateProgressRing(parent, start=False)
    spinner.setFixedSize(size, size)
    spinner.setStrokeWidth(2)
    if hidden:
        spinner.hide()
    return spinner


def make_icon_row(
    parent: QWidget,
    icon,
    label: QWidget,
    *,
    icon_size: int = 16,
    spacing: int = 8,
    layout_parent=None,
) -> tuple[IconWidget, QHBoxLayout]:
    row = make_hbox(layout_parent, spacing=spacing)
    icon_w = IconWidget(icon, parent)
    icon_w.setFixedSize(icon_size, icon_size)
    row.addWidget(icon_w, 0, Qt.AlignmentFlag.AlignVCenter)
    row.addWidget(label, 0, Qt.AlignmentFlag.AlignVCenter)
    row.addStretch(1)
    return icon_w, row
