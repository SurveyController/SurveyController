from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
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
    IndicatorPosition,
    LargeTitleLabel,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    ScrollArea,
    SegmentedWidget,
    SettingCard,
    SettingCardGroup,
    StrongBodyLabel,
    SubtitleLabel,
    SwitchButton,
    TableWidget,
    VerticalSeparator,
)

from software.app.config import HTTP_MAX_THREADS
from software.ui.helpers.theme_style import (
    apply_transparent_scroll_area,
    apply_transparent_surface,
)
from software.ui.pages.workbench.reverse_fill.logic import FORMAT_CHOICES
from software.ui.widgets.no_wheel import NoWheelSpinBox
from software.ui.widgets.setting_cards import SliderSettingCard


def make_status_badge(level: str, parent: QWidget) -> IconInfoBadge:
    normalized = str(level or "").strip().lower()
    if normalized == "success":
        return IconInfoBadge.success(FluentIcon.ACCEPT_MEDIUM, parent=parent)
    if normalized == "warning":
        return IconInfoBadge.warning(FluentIcon.INFO, parent=parent)
    if normalized == "error":
        return IconInfoBadge.error(FluentIcon.CANCEL_MEDIUM, parent=parent)
    return IconInfoBadge.info(FluentIcon.INFO, parent=parent)


def build_empty_view(panel: Any) -> None:
    panel.empty_view = QWidget(panel.body_stack)
    apply_transparent_surface(panel.empty_view)
    outer = QVBoxLayout(panel.empty_view)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.addStretch(1)

    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.addStretch(1)

    panel.drop_card = CardWidget(panel.empty_view)
    panel.drop_card.setAcceptDrops(True)
    panel.drop_card.setMaximumWidth(560)
    panel.drop_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    card_layout = QVBoxLayout(panel.drop_card)
    card_layout.setContentsMargins(40, 44, 40, 44)
    card_layout.setSpacing(16)

    icon = IconWidget(FluentIcon.DOCUMENT, panel.drop_card)
    icon.setFixedSize(44, 44)
    icon_row = QHBoxLayout()
    icon_row.addStretch(1)
    icon_row.addWidget(icon)
    icon_row.addStretch(1)
    card_layout.addLayout(icon_row)

    drop_title = SubtitleLabel("拖入或选择 Excel 文件", panel.drop_card)
    drop_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
    card_layout.addWidget(drop_title)

    drop_desc = CaptionLabel("仅支持问卷星导出的 .xlsx 数据文件", panel.drop_card)
    drop_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
    card_layout.addWidget(drop_desc)

    btn_row = QHBoxLayout()
    btn_row.addStretch(1)
    panel.select_file_btn = PrimaryPushButton(
        FluentIcon.FOLDER_ADD, "选择 Excel 文件", panel.drop_card
    )
    panel.select_file_btn.setFixedHeight(40)
    btn_row.addWidget(panel.select_file_btn)
    btn_row.addStretch(1)
    card_layout.addLayout(btn_row)

    row.addWidget(panel.drop_card, 8)
    row.addStretch(1)
    outer.addLayout(row)
    outer.addStretch(1)


def build_loading_view(panel: Any) -> None:
    panel.loading_view = QWidget(panel.body_stack)
    apply_transparent_surface(panel.loading_view)
    outer = QVBoxLayout(panel.loading_view)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.addStretch(1)

    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.addStretch(1)

    box = QWidget(panel.loading_view)
    apply_transparent_surface(box)
    box.setMaximumWidth(480)
    box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    box_layout = QVBoxLayout(box)
    box_layout.setContentsMargins(0, 0, 0, 0)
    box_layout.setSpacing(16)

    ring_row = QHBoxLayout()
    ring_row.addStretch(1)
    panel.loading_ring = IndeterminateProgressRing(box, start=False)
    panel.loading_ring.setFixedSize(48, 48)
    panel.loading_ring.setStrokeWidth(4)
    ring_row.addWidget(panel.loading_ring)
    ring_row.addStretch(1)
    box_layout.addLayout(ring_row)

    panel.loading_stage_label = StrongBodyLabel("正在读取 Excel 文件", box)
    panel.loading_stage_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    box_layout.addWidget(panel.loading_stage_label)

    panel.loading_progress_bar = ProgressBar(box)
    panel.loading_progress_bar.setRange(0, 100)
    panel.loading_progress_bar.setValue(0)
    panel.loading_progress_bar.hide()
    box_layout.addWidget(panel.loading_progress_bar)

    panel.loading_file_label = CaptionLabel("", box)
    panel.loading_file_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    panel.loading_file_label.setWordWrap(True)
    box_layout.addWidget(panel.loading_file_label)

    cancel_row = QHBoxLayout()
    cancel_row.addStretch(1)
    panel.cancel_preview_btn = PushButton(FluentIcon.CANCEL_MEDIUM, "取消预检", box)
    cancel_row.addWidget(panel.cancel_preview_btn)
    cancel_row.addStretch(1)
    box_layout.addLayout(cancel_row)

    row.addWidget(box, 8)
    row.addStretch(1)
    outer.addLayout(row)
    outer.addStretch(1)


def build_result_view(panel: Any) -> None:
    panel.result_scroll = ScrollArea(panel.body_stack)
    panel.result_scroll.setWidgetResizable(True)
    panel.result_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    content_host = QWidget(panel.result_scroll)
    apply_transparent_surface(content_host)
    panel.result_scroll.setWidget(content_host)
    apply_transparent_scroll_area(panel.result_scroll)

    host_layout = QHBoxLayout(content_host)
    host_layout.setContentsMargins(0, 4, 0, 16)
    host_layout.addStretch(1)

    container = QWidget(content_host)
    apply_transparent_surface(container)
    container.setMaximumWidth(860)
    container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    container_layout = QVBoxLayout(container)
    container_layout.setContentsMargins(0, 0, 0, 0)
    container_layout.setSpacing(20)

    _build_result_hero(panel, container, container_layout)
    _build_result_settings(panel, container, container_layout)
    _build_result_mapping(panel, container, container_layout)

    container_layout.addStretch(1)
    host_layout.addWidget(container, 1000)
    host_layout.addStretch(1)


def _build_result_hero(panel: Any, container: QWidget, container_layout: QVBoxLayout) -> None:
    hero_widget = QWidget(container)
    apply_transparent_surface(hero_widget)
    hero_layout = QHBoxLayout(hero_widget)
    hero_layout.setContentsMargins(4, 6, 4, 6)
    hero_layout.setSpacing(16)

    hero_left = QVBoxLayout()
    hero_left.setContentsMargins(0, 0, 0, 0)
    hero_left.setSpacing(8)

    hero_top = QHBoxLayout()
    hero_top.setContentsMargins(0, 0, 0, 0)
    hero_top.setSpacing(12)
    panel.hero_metric_label = LargeTitleLabel("0 份", hero_widget)
    hero_top.addWidget(panel.hero_metric_label)

    panel.hero_badge_slot = QWidget(hero_widget)
    apply_transparent_surface(panel.hero_badge_slot)
    panel.hero_badge_layout = QHBoxLayout(panel.hero_badge_slot)
    panel.hero_badge_layout.setContentsMargins(0, 0, 0, 0)
    panel.hero_badge_layout.setSpacing(0)
    hero_top.addWidget(panel.hero_badge_slot)

    panel.hero_status_label = StrongBodyLabel("", hero_widget)
    hero_top.addWidget(panel.hero_status_label)
    hero_top.addStretch(1)
    hero_left.addLayout(hero_top)

    meta_row = QHBoxLayout()
    meta_row.setContentsMargins(0, 0, 0, 0)
    meta_row.setSpacing(10)
    panel.file_meta_label = CaptionLabel("", hero_widget)
    panel.format_meta_label = CaptionLabel("", hero_widget)
    panel.match_meta_label = CaptionLabel("", hero_widget)
    panel.meta_sep_1 = VerticalSeparator(hero_widget)
    panel.meta_sep_2 = VerticalSeparator(hero_widget)
    meta_row.addWidget(panel.file_meta_label)
    meta_row.addWidget(panel.meta_sep_1)
    meta_row.addWidget(panel.format_meta_label)
    meta_row.addWidget(panel.meta_sep_2)
    meta_row.addWidget(panel.match_meta_label)
    meta_row.addStretch(1)
    hero_left.addLayout(meta_row)

    panel.error_detail_label = BodyLabel("", hero_widget)
    panel.error_detail_label.setWordWrap(True)
    panel.error_detail_label.hide()
    hero_left.addWidget(panel.error_detail_label)
    hero_layout.addLayout(hero_left, 1)

    hero_actions = QVBoxLayout()
    hero_actions.setContentsMargins(0, 0, 0, 0)
    hero_actions.setSpacing(8)
    hero_actions.addStretch(1)
    panel.open_wizard_btn = PrimaryPushButton(FluentIcon.EDIT, "处理异常题目", hero_widget)
    panel.open_wizard_btn.hide()
    panel.retry_file_btn = PrimaryPushButton(FluentIcon.FOLDER_ADD, "重新选择文件", hero_widget)
    panel.retry_file_btn.hide()
    hero_actions.addWidget(panel.open_wizard_btn)
    hero_actions.addWidget(panel.retry_file_btn)
    hero_actions.addStretch(1)
    hero_layout.addLayout(hero_actions)

    container_layout.addWidget(hero_widget)
    container_layout.addWidget(HorizontalSeparator(container))


def _build_result_settings(panel: Any, container: QWidget, container_layout: QVBoxLayout) -> None:
    panel.settings_group = SettingCardGroup("运行设置", container)
    panel.threads_card = SliderSettingCard(
        FluentIcon.APPLICATION,
        "反填并发数",
        "同时运行的独立 HTTP 会话数量",
        min_val=1,
        max_val=HTTP_MAX_THREADS,
        default=1,
        parent=panel.settings_group,
    )
    panel.settings_group.addSettingCard(panel.threads_card)

    panel.random_ip_card = SettingCard(
        FluentIcon.GLOBE,
        "随机 IP",
        "使用代理 IP 模拟不同地区访问，并绕过智能验证",
        panel.settings_group,
    )
    panel.random_ip_loading_ring = IndeterminateProgressRing(panel.random_ip_card, start=False)
    panel.random_ip_loading_ring.setFixedSize(18, 18)
    panel.random_ip_loading_ring.setStrokeWidth(2)
    panel.random_ip_loading_ring.hide()
    panel.random_ip_loading_label = CaptionLabel("", panel.random_ip_card)
    panel.random_ip_loading_label.hide()
    panel.random_ip_switch = SwitchButton(panel.random_ip_card, IndicatorPosition.RIGHT)
    panel.random_ip_switch.setOnText("开")
    panel.random_ip_switch.setOffText("关")
    panel.random_ip_card.hBoxLayout.addWidget(
        panel.random_ip_loading_ring, 0, Qt.AlignmentFlag.AlignRight
    )
    panel.random_ip_card.hBoxLayout.addSpacing(8)
    panel.random_ip_card.hBoxLayout.addWidget(
        panel.random_ip_loading_label, 0, Qt.AlignmentFlag.AlignRight
    )
    panel.random_ip_card.hBoxLayout.addSpacing(8)
    panel.random_ip_card.hBoxLayout.addWidget(
        panel.random_ip_switch, 0, Qt.AlignmentFlag.AlignRight
    )
    panel.random_ip_card.hBoxLayout.addSpacing(16)
    panel.settings_group.addSettingCard(panel.random_ip_card)

    panel.options_card = ExpandGroupSettingCard(
        FluentIcon.SETTING,
        "Excel 读取选项",
        "自动识别，从第 1 行开始",
        panel.settings_group,
    )
    options_detail = QWidget(panel.options_card)
    options_layout = QVBoxLayout(options_detail)
    options_layout.setContentsMargins(48, 12, 48, 14)
    options_layout.setSpacing(12)

    format_row = QHBoxLayout()
    format_row.setContentsMargins(0, 0, 0, 0)
    format_row.setSpacing(10)
    format_row.addWidget(BodyLabel("导出格式", options_detail))
    format_row.addStretch(1)
    panel.format_combo = ComboBox(options_detail)
    for value, label in FORMAT_CHOICES:
        panel.format_combo.addItem(label, userData=value)
    panel.format_combo.setMinimumWidth(180)
    format_row.addWidget(panel.format_combo)
    options_layout.addLayout(format_row)

    start_row = QHBoxLayout()
    start_row.setContentsMargins(0, 0, 0, 0)
    start_row.setSpacing(10)
    start_row.addWidget(BodyLabel("起始数据行", options_detail))
    start_row.addStretch(1)
    panel.start_row_spin = NoWheelSpinBox(options_detail)
    panel.start_row_spin.setRange(1, 999999)
    panel.start_row_spin.setValue(1)
    panel.start_row_spin.setMinimumWidth(140)
    start_row.addWidget(panel.start_row_spin)
    options_layout.addLayout(start_row)

    panel.options_card.addGroupWidget(options_detail)
    panel.options_card.setExpand(False)
    panel.settings_group.addSettingCard(panel.options_card)
    container_layout.addWidget(panel.settings_group)


def _build_result_mapping(panel: Any, container: QWidget, container_layout: QVBoxLayout) -> None:
    panel.mapping_section = QWidget(container)
    apply_transparent_surface(panel.mapping_section)
    mapping_layout = QVBoxLayout(panel.mapping_section)
    mapping_layout.setContentsMargins(0, 0, 0, 0)
    mapping_layout.setSpacing(14)
    mapping_layout.addWidget(HorizontalSeparator(panel.mapping_section))

    mapping_header = QHBoxLayout()
    mapping_header.setContentsMargins(0, 0, 0, 0)
    mapping_header.setSpacing(12)
    mapping_header.addWidget(StrongBodyLabel("题目匹配详情", panel.mapping_section))
    mapping_header.addStretch(1)
    panel.filter_segmented = SegmentedWidget(panel.mapping_section)
    panel.filter_segmented.addItem("all", "全部")
    panel.filter_segmented.addItem("issues", "仅异常")
    panel.filter_segmented.setCurrentItem("all")
    panel.filter_segmented.hide()
    mapping_header.addWidget(panel.filter_segmented)
    mapping_layout.addLayout(mapping_header)

    panel.mapping_table = TableWidget(panel.mapping_section)
    panel.mapping_table.setColumnCount(5)
    panel.mapping_table.setHorizontalHeaderLabels(["题目", "题型", "状态", "对应列", "说明与建议"])
    panel.mapping_table.verticalHeader().setVisible(False)
    panel.mapping_table.setSelectionBehavior(TableWidget.SelectionBehavior.SelectRows)
    panel.mapping_table.setEditTriggers(TableWidget.EditTrigger.NoEditTriggers)
    panel.mapping_table.setAlternatingRowColors(True)
    panel.mapping_table.setWordWrap(True)
    panel.mapping_table.setMinimumHeight(280)
    table_header = panel.mapping_table.horizontalHeader()
    table_header.setSectionResizeMode(0, table_header.ResizeMode.ResizeToContents)
    table_header.setSectionResizeMode(1, table_header.ResizeMode.ResizeToContents)
    table_header.setSectionResizeMode(2, table_header.ResizeMode.ResizeToContents)
    table_header.setSectionResizeMode(3, table_header.ResizeMode.Stretch)
    table_header.setSectionResizeMode(4, table_header.ResizeMode.Stretch)
    mapping_layout.addWidget(panel.mapping_table)
    container_layout.addWidget(panel.mapping_section)
