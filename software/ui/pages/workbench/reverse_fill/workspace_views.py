from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    ComboBox,
    ExpandGroupSettingCard,
    FluentIcon,
    HorizontalSeparator,
    IconInfoBadge,
    IconWidget,
    IndeterminateProgressRing,
    LargeTitleLabel,
    PrimaryPushButton,
    ProgressBar,
    ScrollArea,
    SegmentedWidget,
    SettingCardGroup,
    StrongBodyLabel,
    SubtitleLabel,
    TableWidget,
    VerticalSeparator,
)

from software.ui.helpers.theme_style import (
    apply_transparent_scroll_area,
    apply_transparent_surface,
)
from software.ui.pages.workbench.reverse_fill.logic import FORMAT_CHOICES
from software.ui.pages.workbench.shared.layout_helpers import (
    hbox,
    make_button,
    populate_combo,
    vbox,
)
from software.ui.widgets.no_wheel import NoWheelSpinBox

if TYPE_CHECKING:
    from .workspace_panel import ReverseFillWorkspacePanel


def make_status_badge(level: str, parent: QWidget) -> IconInfoBadge:
    norm = str(level or "").strip().lower()
    if norm == "success":
        return IconInfoBadge.success(FluentIcon.ACCEPT_MEDIUM, parent=parent)
    if norm == "warning":
        return IconInfoBadge.warning(FluentIcon.INFO, parent=parent)
    if norm == "error":
        return IconInfoBadge.error(FluentIcon.CANCEL_MEDIUM, parent=parent)
    return IconInfoBadge.info(FluentIcon.INFO, parent=parent)


def _centered_view(parent: QWidget, content: QWidget) -> QWidget:
    view = QWidget(parent)
    apply_transparent_surface(view)
    content.setParent(view)
    vbox(view, margins=0, items=(None, hbox(margins=0, items=(None, (content, 8), None)), None))
    return view


def build_empty_view(panel: ReverseFillWorkspacePanel) -> None:
    panel.drop_card = CardWidget(panel.body_stack)
    panel.drop_card.setAcceptDrops(True)
    panel.drop_card.setMaximumWidth(560)
    panel.drop_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    icon = IconWidget(FluentIcon.DOCUMENT, panel.drop_card)
    icon.setFixedSize(44, 44)
    drop_title = SubtitleLabel("拖入或选择 Excel 文件", panel.drop_card)
    drop_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
    drop_desc = CaptionLabel("仅支持问卷星导出的 .xlsx 数据文件", panel.drop_card)
    drop_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
    panel.select_file_btn = make_button(
        "选择 Excel 文件", panel.drop_card, icon=FluentIcon.FOLDER_ADD, cls=PrimaryPushButton
    )
    panel.select_file_btn.setFixedHeight(40)

    vbox(
        panel.drop_card,
        margins=(40, 44, 40, 44),
        spacing=16,
        items=(
            hbox(items=(None, icon, None)),
            drop_title,
            drop_desc,
            hbox(items=(None, panel.select_file_btn, None)),
        ),
    )
    panel.empty_view = _centered_view(panel.body_stack, panel.drop_card)


def build_loading_view(panel: ReverseFillWorkspacePanel) -> None:
    box = QWidget(panel.body_stack)
    apply_transparent_surface(box)
    box.setMaximumWidth(480)
    box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    panel.loading_ring = IndeterminateProgressRing(box, start=False)
    panel.loading_ring.setFixedSize(48, 48)
    panel.loading_ring.setStrokeWidth(4)
    panel.loading_stage_label = StrongBodyLabel("正在读取 Excel 文件", box)
    panel.loading_stage_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    panel.loading_progress_bar = ProgressBar(box)
    panel.loading_progress_bar.setRange(0, 100)
    panel.loading_progress_bar.setValue(0)
    panel.loading_progress_bar.hide()
    panel.loading_file_label = CaptionLabel("", box)
    panel.loading_file_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    panel.loading_file_label.setWordWrap(True)
    panel.cancel_preview_btn = make_button("取消预检", box, icon=FluentIcon.CANCEL_MEDIUM)

    vbox(
        box,
        margins=0,
        spacing=16,
        items=(
            hbox(items=(None, panel.loading_ring, None)),
            panel.loading_stage_label,
            panel.loading_progress_bar,
            panel.loading_file_label,
            hbox(items=(None, panel.cancel_preview_btn, None)),
        ),
    )
    panel.loading_view = _centered_view(panel.body_stack, box)


def build_result_view(panel: ReverseFillWorkspacePanel) -> None:
    panel.result_scroll = ScrollArea(panel.body_stack)
    panel.result_scroll.setWidgetResizable(True)
    panel.result_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    content_host = QWidget(panel.result_scroll)
    apply_transparent_surface(content_host)
    panel.result_scroll.setWidget(content_host)
    apply_transparent_scroll_area(panel.result_scroll)

    container = QWidget(content_host)
    apply_transparent_surface(container)
    container.setMaximumWidth(860)
    container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    container_layout = vbox(container, margins=0, spacing=20)

    _build_result_hero(panel, container, container_layout)
    _build_result_settings(panel, container, container_layout)
    _build_result_mapping(panel, container, container_layout)

    container_layout.addStretch(1)
    hbox(content_host, margins=(0, 4, 0, 16), items=(None, (container, 1000), None))


def _build_result_hero(
    panel: ReverseFillWorkspacePanel, container: QWidget, container_layout: QVBoxLayout
) -> None:
    hero = QWidget(container)
    apply_transparent_surface(hero)
    panel.hero_metric_label = LargeTitleLabel("0 份", hero)
    panel.hero_badge_slot = QWidget(hero)
    apply_transparent_surface(panel.hero_badge_slot)
    panel.hero_badge_layout = hbox(panel.hero_badge_slot, margins=0, spacing=0)
    panel.hero_status_label = StrongBodyLabel("", hero)

    panel.file_meta_label = CaptionLabel("", hero)
    panel.format_meta_label = CaptionLabel("", hero)
    panel.match_meta_label = CaptionLabel("", hero)
    panel.meta_sep_1 = VerticalSeparator(hero)
    panel.meta_sep_2 = VerticalSeparator(hero)

    panel.error_detail_label = BodyLabel("", hero)
    panel.error_detail_label.setWordWrap(True)
    panel.error_detail_label.hide()

    panel.open_wizard_btn = make_button(
        "处理异常题目", hero, icon=FluentIcon.EDIT, cls=PrimaryPushButton
    )
    panel.open_wizard_btn.hide()
    panel.retry_file_btn = make_button(
        "重新选择文件", hero, icon=FluentIcon.FOLDER_ADD, cls=PrimaryPushButton
    )
    panel.retry_file_btn.hide()

    hero_left = vbox(
        margins=0,
        spacing=8,
        items=(
            hbox(
                margins=0,
                spacing=12,
                items=(
                    panel.hero_metric_label,
                    panel.hero_badge_slot,
                    panel.hero_status_label,
                    None,
                ),
            ),
            hbox(
                margins=0,
                spacing=10,
                items=(
                    panel.file_meta_label,
                    panel.meta_sep_1,
                    panel.format_meta_label,
                    panel.meta_sep_2,
                    panel.match_meta_label,
                    None,
                ),
            ),
            panel.error_detail_label,
        ),
    )
    hero_actions = vbox(
        margins=0, spacing=8, items=(None, panel.open_wizard_btn, panel.retry_file_btn, None)
    )
    hbox(hero, margins=(4, 6, 4, 6), spacing=16, items=((hero_left, 1), hero_actions))
    container_layout.addWidget(hero)
    container_layout.addWidget(HorizontalSeparator(container))


def _build_result_settings(
    panel: ReverseFillWorkspacePanel, container: QWidget, container_layout: QVBoxLayout
) -> None:
    panel.settings_group = SettingCardGroup("运行设置", container)
    panel.options_card = ExpandGroupSettingCard(
        FluentIcon.SETTING, "Excel 读取选项", "自动识别，从第 1 行开始", panel.settings_group
    )
    detail = QWidget(panel.options_card)
    panel.format_combo = populate_combo(
        ComboBox(detail), ((label, val) for val, label in FORMAT_CHOICES), min_width=180
    )
    panel.start_row_spin = NoWheelSpinBox(detail)
    panel.start_row_spin.setRange(1, 999999)
    panel.start_row_spin.setValue(1)
    panel.start_row_spin.setMinimumWidth(140)
    vbox(
        detail,
        margins=(48, 12, 48, 14),
        spacing=12,
        items=(
            hbox(
                margins=0,
                spacing=10,
                items=(BodyLabel("导出格式", detail), None, panel.format_combo),
            ),
            hbox(
                margins=0,
                spacing=10,
                items=(BodyLabel("起始数据行", detail), None, panel.start_row_spin),
            ),
        ),
    )
    panel.options_card.addGroupWidget(detail)
    panel.options_card.setExpand(False)
    panel.settings_group.addSettingCard(panel.options_card)
    container_layout.addWidget(panel.settings_group)


def _build_result_mapping(
    panel: ReverseFillWorkspacePanel, container: QWidget, container_layout: QVBoxLayout
) -> None:
    panel.mapping_section = QWidget(container)
    apply_transparent_surface(panel.mapping_section)
    panel.filter_segmented = SegmentedWidget(panel.mapping_section)
    panel.filter_segmented.addItem("all", "全部")
    panel.filter_segmented.addItem("issues", "仅异常")
    panel.filter_segmented.setCurrentItem("all")
    panel.filter_segmented.hide()

    panel.mapping_table = TableWidget(panel.mapping_section)
    panel.mapping_table.setColumnCount(5)
    panel.mapping_table.setHorizontalHeaderLabels(["题目", "题型", "状态", "对应列", "说明与建议"])
    panel.mapping_table.verticalHeader().setVisible(False)
    panel.mapping_table.setSelectionBehavior(TableWidget.SelectionBehavior.SelectRows)
    panel.mapping_table.setEditTriggers(TableWidget.EditTrigger.NoEditTriggers)
    panel.mapping_table.setAlternatingRowColors(True)
    panel.mapping_table.setWordWrap(True)
    panel.mapping_table.setMinimumHeight(280)
    header = panel.mapping_table.horizontalHeader()
    for col, mode in enumerate(
        (
            header.ResizeMode.ResizeToContents,
            header.ResizeMode.ResizeToContents,
            header.ResizeMode.ResizeToContents,
            header.ResizeMode.Stretch,
            header.ResizeMode.Stretch,
        )
    ):
        header.setSectionResizeMode(col, mode)

    vbox(
        panel.mapping_section,
        margins=0,
        spacing=14,
        items=(
            HorizontalSeparator(panel.mapping_section),
            hbox(
                margins=0,
                spacing=12,
                items=(
                    StrongBodyLabel("题目匹配详情", panel.mapping_section),
                    None,
                    panel.filter_segmented,
                ),
            ),
            panel.mapping_table,
        ),
    )
    container_layout.addWidget(panel.mapping_section)
