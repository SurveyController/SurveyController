from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ExpandGroupSettingCard,
    FluentIcon,
    LineEdit,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    ScrollArea,
    SettingCard,
    SettingCardGroup,
    SubtitleLabel,
    SwitchButton,
    TransparentToolButton,
)
from qfluentwidgets.components.widgets.switch_button import IndicatorPosition

from software.core.engine.constants import HTTP_MAX_THREADS
from software.ui.helpers.theme_style import (
    apply_transparent_scroll_area,
    apply_transparent_surface,
)
from software.ui.pages.workbench.runtime_panel.ai import RuntimeAISection
from software.ui.pages.workbench.runtime_panel.datetime_window_card import (
    AnswerDateTimeWindowSettingCard,
)
from software.ui.pages.workbench.runtime_panel.duration_cards import DurationTimePicker
from software.ui.pages.workbench.runtime_panel.random_ip_card import RandomIPSettingCard
from software.ui.widgets.no_wheel import NoWheelSpinBox
from software.ui.widgets.ratio_slider import RatioSlider
from software.ui.widgets.setting_cards import SliderSettingCard


def build_run_setup_ui(panel: Any) -> None:
    root = QVBoxLayout(panel)
    root.setContentsMargins(20, 12, 20, 16)
    root.setSpacing(12)

    header_row = QHBoxLayout()
    header_row.setContentsMargins(0, 0, 0, 0)
    header_row.setSpacing(10)

    panel.back_btn = TransparentToolButton(FluentIcon.RETURN, panel)
    panel.back_btn.setFixedSize(34, 34)
    panel.back_btn.setToolTip("返回修改题目配置")
    header_row.addWidget(panel.back_btn)

    panel.title_label = SubtitleLabel("运行设置", panel)
    header_row.addWidget(panel.title_label)

    panel.summary_label = CaptionLabel("", panel)
    header_row.addWidget(panel.summary_label)
    header_row.addStretch(1)
    root.addLayout(header_row)

    scroll = ScrollArea(panel)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    content_host = QWidget(scroll)
    apply_transparent_surface(content_host)
    scroll.setWidget(content_host)
    apply_transparent_scroll_area(scroll)

    host_layout = QHBoxLayout(content_host)
    host_layout.setContentsMargins(0, 4, 0, 12)
    host_layout.addStretch(1)

    container = QWidget(content_host)
    apply_transparent_surface(container)
    container.setMaximumWidth(860)
    container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    container_layout = QVBoxLayout(container)
    container_layout.setContentsMargins(0, 0, 0, 0)
    container_layout.setSpacing(18)

    _build_scale_group(panel, container, container_layout)
    _build_proxy_group(panel, container, container_layout)
    _build_quality_group(panel, container, container_layout)
    _build_ai_group(panel, container, container_layout)

    container_layout.addStretch(1)
    host_layout.addWidget(container, 1000)
    host_layout.addStretch(1)
    root.addWidget(scroll, 1)

    footer_row = QHBoxLayout()
    footer_row.setContentsMargins(0, 4, 0, 0)
    footer_row.setSpacing(12)
    footer_row.addStretch(1)
    panel.save_cfg_btn = PushButton(FluentIcon.SAVE, "保存配置", panel)
    panel.save_cfg_btn.setFixedHeight(38)
    footer_row.addWidget(panel.save_cfg_btn)
    panel.start_btn = PrimaryPushButton(FluentIcon.PLAY, "开始执行", panel)
    panel.start_btn.setFixedHeight(38)
    footer_row.addWidget(panel.start_btn)
    root.addLayout(footer_row)


def _build_scale_group(panel: Any, container: QWidget, container_layout: QVBoxLayout) -> None:
    scale_group = SettingCardGroup("执行控制", container)
    panel.target_card = SettingCard(
        FluentIcon.DOCUMENT,
        "目标份数",
        "设置本次要提交的问卷数量",
        scale_group,
    )
    panel.target_spin = NoWheelSpinBox(panel.target_card)
    panel.target_spin.setRange(1, 9999)
    panel.target_spin.setValue(10)
    panel.target_spin.setMinimumWidth(140)
    panel.target_card.hBoxLayout.addWidget(panel.target_spin, 0, Qt.AlignmentFlag.AlignRight)
    panel.target_card.hBoxLayout.addSpacing(16)
    panel.thread_card = SliderSettingCard(
        FluentIcon.APPLICATION,
        "并发数",
        "控制同时运行的独立 HTTP 会话数量",
        min_val=1,
        max_val=HTTP_MAX_THREADS,
        default=2,
        parent=scale_group,
    )
    scale_group.addSettingCard(panel.target_card)
    scale_group.addSettingCard(panel.thread_card)

    panel.timing_card = ExpandGroupSettingCard(
        FluentIcon.HISTORY,
        "时间与节奏",
        "配置提交间隔与单份问卷作答时长",
        scale_group,
    )
    timing_detail = QWidget(panel.timing_card)
    timing_layout = QVBoxLayout(timing_detail)
    timing_layout.setContentsMargins(48, 12, 48, 14)
    timing_layout.setSpacing(12)

    panel.interval_row_widget = QWidget(timing_detail)
    interval_row = QHBoxLayout(panel.interval_row_widget)
    interval_row.setContentsMargins(0, 0, 0, 0)
    interval_row.setSpacing(10)
    interval_label = BodyLabel("提交间隔", panel.interval_row_widget)
    interval_label.setFixedWidth(72)
    panel.interval_start_picker = DurationTimePicker(
        panel.interval_row_widget, max_seconds=300, column_width=88
    )
    panel.interval_end_picker = DurationTimePicker(
        panel.interval_row_widget, max_seconds=300, column_width=88
    )
    interval_row.addWidget(interval_label)
    interval_row.addStretch(1)
    interval_row.addWidget(panel.interval_start_picker)
    interval_row.addWidget(CaptionLabel("至", panel.interval_row_widget))
    interval_row.addWidget(panel.interval_end_picker)
    timing_layout.addWidget(panel.interval_row_widget)

    duration_row = QHBoxLayout()
    duration_row.setContentsMargins(0, 0, 0, 0)
    duration_row.setSpacing(10)
    duration_label = BodyLabel("作答时长", timing_detail)
    duration_label.setFixedWidth(72)
    panel.duration_start_picker = DurationTimePicker(
        timing_detail, max_seconds=86399, column_width=88
    )
    panel.duration_end_picker = DurationTimePicker(
        timing_detail, max_seconds=86399, column_width=88
    )
    duration_row.addWidget(duration_label)
    duration_row.addStretch(1)
    duration_row.addWidget(panel.duration_start_picker)
    duration_row.addWidget(CaptionLabel("至", timing_detail))
    duration_row.addWidget(panel.duration_end_picker)
    timing_layout.addLayout(duration_row)

    panel.timing_card.addGroupWidget(timing_detail)
    panel.timing_card.setExpand(False)
    scale_group.addSettingCard(panel.timing_card)

    panel.scheduled_manual_card = SettingCard(
        FluentIcon.EDIT,
        "未匹配题目等待手动补全",
        "问卷开放瞬间若有题目未命中预填规则或存在歧义，暂停提交并弹出快速补全窗口",
        scale_group,
    )
    panel.scheduled_manual_switch = SwitchButton(
        panel.scheduled_manual_card, IndicatorPosition.RIGHT
    )
    panel.scheduled_manual_switch.setOnText("开")
    panel.scheduled_manual_switch.setOffText("关")
    panel.scheduled_manual_switch.setChecked(True)
    panel.scheduled_manual_card.hBoxLayout.addWidget(
        panel.scheduled_manual_switch, 0, Qt.AlignmentFlag.AlignRight
    )
    panel.scheduled_manual_card.hBoxLayout.addSpacing(16)
    panel.scheduled_manual_card.setVisible(False)
    scale_group.addSettingCard(panel.scheduled_manual_card)

    panel.answer_datetime_card = AnswerDateTimeWindowSettingCard(
        FluentIcon.DATE_TIME,
        "提交时间",
        "设置见数的提交日期时间范围",
        max_seconds=30 * 60,
        parent=scale_group,
    )
    panel.answer_datetime_card.setVisible(False)
    scale_group.addSettingCard(panel.answer_datetime_card)
    container_layout.addWidget(scale_group)


def _build_proxy_group(panel: Any, container: QWidget, container_layout: QVBoxLayout) -> None:
    proxy_group = SettingCardGroup("随机 IP 与代理", container)
    panel.random_ip_card = RandomIPSettingCard(parent=proxy_group)
    panel.random_ip_switch = panel.random_ip_card.switchButton

    quota_detail = QWidget(panel.random_ip_card)
    quota_layout = QVBoxLayout(quota_detail)
    quota_layout.setContentsMargins(48, 12, 48, 12)
    quota_layout.setSpacing(8)
    quota_header = QHBoxLayout()
    quota_header.setContentsMargins(0, 0, 0, 0)
    quota_header.setSpacing(10)
    quota_header.addWidget(BodyLabel("剩余额度", quota_detail))
    quota_header.addStretch(1)
    panel.quota_ratio_label = CaptionLabel("--/--", quota_detail)
    quota_header.addWidget(panel.quota_ratio_label)
    panel.get_quota_btn = PushButton(FluentIcon.SHOPPING_CART, "获取额度", quota_detail)
    quota_header.addWidget(panel.get_quota_btn)
    quota_layout.addLayout(quota_header)
    panel.quota_progress_bar = ProgressBar(quota_detail)
    panel.quota_progress_bar.setRange(0, 100)
    panel.quota_progress_bar.setValue(0)
    quota_layout.addWidget(panel.quota_progress_bar)
    panel.random_ip_card.addGroupWidget(quota_detail)
    proxy_group.addSettingCard(panel.random_ip_card)
    container_layout.addWidget(proxy_group)


def _build_quality_group(panel: Any, container: QWidget, container_layout: QVBoxLayout) -> None:
    quality_group = SettingCardGroup("其他设置", container)
    panel.quality_group = quality_group
    panel.ua_card = ExpandGroupSettingCard(
        FluentIcon.ROBOT,
        "随机 UA",
        "模拟微信、手机浏览器或桌面浏览器访问环境",
        quality_group,
    )
    panel.ua_switch = SwitchButton(panel.ua_card, IndicatorPosition.RIGHT)
    panel.ua_switch.setOnText("开")
    panel.ua_switch.setOffText("关")
    panel.ua_card.addWidget(panel.ua_switch)

    panel.ua_container = QWidget(panel.ua_card)
    ua_layout = QVBoxLayout(panel.ua_container)
    ua_layout.setContentsMargins(48, 12, 48, 12)
    ua_layout.setSpacing(12)
    ua_hint = CaptionLabel("配置不同设备类型的访问占比", panel.ua_container)
    ua_layout.addWidget(ua_hint)
    panel.ua_ratio_slider = RatioSlider(
        labels={
            "wechat": "微信访问占比",
            "mobile": "手机访问占比",
            "pc": "链接访问占比",
        },
        parent=panel.ua_container,
    )
    ua_layout.addWidget(panel.ua_ratio_slider)
    panel.ua_card.addGroupWidget(panel.ua_container)
    panel.ua_card.setExpand(True)
    quality_group.addSettingCard(panel.ua_card)

    panel.reliability_card = ExpandGroupSettingCard(
        FluentIcon.CHECKBOX,
        "提升问卷信度",
        "通过隐含态度模型调控量表与单选的一致性",
        quality_group,
    )
    panel.reliability_switch = SwitchButton(panel.reliability_card, IndicatorPosition.RIGHT)
    panel.reliability_switch.setOnText("开")
    panel.reliability_switch.setOffText("关")
    panel.reliability_card.addWidget(panel.reliability_switch)

    panel.reliability_container = QWidget(panel.reliability_card)
    reliability_layout = QHBoxLayout(panel.reliability_container)
    reliability_layout.setContentsMargins(48, 12, 48, 12)
    reliability_layout.setSpacing(10)
    reliability_layout.addWidget(BodyLabel("目标 α 系数", panel.reliability_container))
    reliability_layout.addStretch(1)
    panel.alpha_edit = LineEdit(panel.reliability_container)
    panel.alpha_edit.setFixedWidth(100)
    panel.alpha_edit.setPlaceholderText("0.85")
    validator = QDoubleValidator(0.50, 0.99, 2, panel.alpha_edit)
    validator.setNotation(QDoubleValidator.Notation.StandardNotation)
    panel.alpha_edit.setValidator(validator)
    reliability_layout.addWidget(panel.alpha_edit)
    panel.reliability_card.addGroupWidget(panel.reliability_container)
    panel.reliability_card.setExpand(True)
    quality_group.addSettingCard(panel.reliability_card)
    container_layout.addWidget(quality_group)


def _build_ai_group(panel: Any, container: QWidget, container_layout: QVBoxLayout) -> None:
    panel.ai_section_container = QWidget(container)
    apply_transparent_surface(panel.ai_section_container)
    ai_container_layout = QVBoxLayout(panel.ai_section_container)
    ai_container_layout.setContentsMargins(0, 0, 0, 0)
    ai_container_layout.setSpacing(0)
    panel.ai_section = RuntimeAISection(
        panel.ai_section_container,
        panel.dashboard,
        ai_settings=panel.dashboard.controller.ai_settings,
    )
    ai_container_layout.addWidget(panel.ai_section.group)
    panel.ai_section_container.setVisible(False)
    container_layout.addWidget(panel.ai_section_container)
