from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ExpandGroupSettingCard,
    FluentIcon,
    PrimaryPushButton,
    ProgressBar,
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
from software.ui.pages.workbench.runtime_panel.scheduled_ai_review_card import (
    ScheduledAIReviewSettingCard,
)
from software.ui.pages.workbench.shared.layout_helpers import (
    attach_setting_card,
    hbox,
    make_button,
    make_label,
    make_line_edit,
    vbox,
)
from software.ui.widgets.no_wheel import NoWheelSpinBox
from software.ui.widgets.ratio_slider import RatioSlider
from software.ui.widgets.setting_cards import SliderSettingCard

if TYPE_CHECKING:
    from PySide6.QtWidgets import QHBoxLayout

    from software.ui.pages.workbench.dashboard.run_setup_panel import DashboardRunSetupPanel


def _make_switch(parent: QWidget) -> SwitchButton:
    sw = SwitchButton(parent, IndicatorPosition.RIGHT)
    sw.setOnText("开")
    sw.setOffText("关")
    return sw


def _build_duration_pair(
    parent: QWidget, label_text: str, max_seconds: int
) -> tuple[DurationTimePicker, DurationTimePicker, QHBoxLayout]:
    start = DurationTimePicker(parent, max_seconds=max_seconds, column_width=88)
    end = DurationTimePicker(parent, max_seconds=max_seconds, column_width=88)
    row = hbox(
        margins=0,
        spacing=10,
        items=(
            make_label(label_text, parent, fixed_width=72),
            None,
            start,
            CaptionLabel("至", parent),
            end,
        ),
    )
    return start, end, row


def build_run_setup_ui(panel: DashboardRunSetupPanel) -> None:
    panel.back_btn = TransparentToolButton(FluentIcon.RETURN, panel)
    panel.back_btn.setFixedSize(34, 34)
    panel.back_btn.setToolTip("返回修改题目配置")
    panel.title_label = SubtitleLabel("运行设置", panel)
    panel.summary_label = CaptionLabel("", panel)

    scroll = ScrollArea(panel)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    content_host = QWidget(scroll)
    apply_transparent_surface(content_host)
    scroll.setWidget(content_host)
    apply_transparent_scroll_area(scroll)

    container = QWidget(content_host)
    apply_transparent_surface(container)
    container.setMaximumWidth(860)
    container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    container_layout = vbox(container, margins=0, spacing=18)

    _build_scale_group(panel, container, container_layout)
    _build_proxy_group(panel, container, container_layout)
    _build_quality_group(panel, container, container_layout)
    _build_ai_group(panel, container, container_layout)

    container_layout.addStretch(1)
    hbox(content_host, margins=(0, 4, 0, 12), items=(None, (container, 1000), None))

    panel.save_cfg_btn = make_button("保存配置", panel, icon=FluentIcon.SAVE)
    panel.save_cfg_btn.setFixedHeight(38)
    panel.start_btn = make_button("开始执行", panel, icon=FluentIcon.PLAY, cls=PrimaryPushButton)
    panel.start_btn.setFixedHeight(38)

    vbox(
        panel,
        margins=(20, 12, 20, 16),
        spacing=12,
        items=(
            hbox(
                margins=0,
                spacing=10,
                items=(panel.back_btn, panel.title_label, panel.summary_label, None),
            ),
            (scroll, 1),
            hbox(
                margins=(0, 4, 0, 0), spacing=12, items=(None, panel.save_cfg_btn, panel.start_btn)
            ),
        ),
    )


def _build_scale_group(
    panel: DashboardRunSetupPanel, container: QWidget, container_layout: QVBoxLayout
) -> None:
    scale_group = SettingCardGroup("执行控制", container)
    panel.target_card = SettingCard(
        FluentIcon.DOCUMENT, "目标份数", "设置本次要提交的问卷数量", scale_group
    )
    panel.target_spin = NoWheelSpinBox(panel.target_card)
    panel.target_spin.setRange(1, 9999)
    panel.target_spin.setValue(10)
    panel.target_spin.setMinimumWidth(140)
    attach_setting_card(scale_group, panel.target_card, panel.target_spin)

    panel.thread_card = SliderSettingCard(
        FluentIcon.APPLICATION,
        "并发数",
        "控制同时运行的独立 HTTP 会话数量",
        min_val=1,
        max_val=HTTP_MAX_THREADS,
        default=2,
        parent=scale_group,
    )
    scale_group.addSettingCard(panel.thread_card)

    panel.timing_card = ExpandGroupSettingCard(
        FluentIcon.HISTORY, "时间与节奏", "配置提交间隔与单份问卷作答时长", scale_group
    )
    timing_detail = QWidget(panel.timing_card)
    panel.interval_row_widget = QWidget(timing_detail)
    panel.interval_start_picker, panel.interval_end_picker, iv_row = _build_duration_pair(
        panel.interval_row_widget, "提交间隔", 300
    )
    panel.interval_row_widget.setLayout(iv_row)
    panel.duration_start_picker, panel.duration_end_picker, dur_row = _build_duration_pair(
        timing_detail, "作答时长", 86399
    )
    vbox(
        timing_detail,
        margins=(48, 12, 48, 14),
        spacing=12,
        items=(panel.interval_row_widget, dur_row),
    )
    panel.timing_card.addGroupWidget(timing_detail)
    panel.timing_card.setExpand(False)
    scale_group.addSettingCard(panel.timing_card)

    panel.scheduled_ai_review_card = ScheduledAIReviewSettingCard(
        panel.dashboard,
        ai_settings=panel.dashboard.controller.ai_settings,
        parent=scale_group,
    )
    panel.scheduled_ai_review_card.setVisible(False)
    scale_group.addSettingCard(panel.scheduled_ai_review_card)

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


def _build_proxy_group(
    panel: DashboardRunSetupPanel, container: QWidget, container_layout: QVBoxLayout
) -> None:
    proxy_group = SettingCardGroup("随机 IP 与代理", container)
    panel.random_ip_card = RandomIPSettingCard(parent=proxy_group)
    panel.random_ip_switch = panel.random_ip_card.switchButton

    quota_detail = QWidget(panel.random_ip_card)
    panel.quota_ratio_label = CaptionLabel("--/--", quota_detail)
    panel.get_quota_btn = make_button("获取额度", quota_detail, icon=FluentIcon.SHOPPING_CART)
    panel.quota_progress_bar = ProgressBar(quota_detail)
    panel.quota_progress_bar.setRange(0, 100)
    panel.quota_progress_bar.setValue(0)
    vbox(
        quota_detail,
        margins=(48, 12, 48, 12),
        spacing=8,
        items=(
            hbox(
                margins=0,
                spacing=10,
                items=(
                    BodyLabel("剩余额度", quota_detail),
                    None,
                    panel.quota_ratio_label,
                    panel.get_quota_btn,
                ),
            ),
            panel.quota_progress_bar,
        ),
    )
    panel.random_ip_card.addGroupWidget(quota_detail)
    proxy_group.addSettingCard(panel.random_ip_card)
    container_layout.addWidget(proxy_group)


def _build_quality_group(
    panel: DashboardRunSetupPanel, container: QWidget, container_layout: QVBoxLayout
) -> None:
    quality_group = SettingCardGroup("其他设置", container)
    panel.quality_group = quality_group

    panel.ua_card = ExpandGroupSettingCard(
        FluentIcon.ROBOT, "随机 UA", "模拟微信、手机浏览器或桌面浏览器访问环境", quality_group
    )
    panel.ua_switch = _make_switch(panel.ua_card)
    panel.ua_card.addWidget(panel.ua_switch)
    panel.ua_container = QWidget(panel.ua_card)
    panel.ua_ratio_slider = RatioSlider(
        labels={"wechat": "微信访问占比", "mobile": "手机访问占比", "pc": "链接访问占比"},
        parent=panel.ua_container,
    )
    vbox(
        panel.ua_container,
        margins=(48, 12, 48, 12),
        spacing=12,
        items=(
            CaptionLabel("配置不同设备类型的访问占比", panel.ua_container),
            panel.ua_ratio_slider,
        ),
    )
    panel.ua_card.addGroupWidget(panel.ua_container)
    panel.ua_card.setExpand(True)
    quality_group.addSettingCard(panel.ua_card)

    panel.reliability_card = ExpandGroupSettingCard(
        FluentIcon.CHECKBOX, "提升问卷信度", "通过隐含态度模型调控量表与单选的一致性", quality_group
    )
    panel.reliability_switch = _make_switch(panel.reliability_card)
    panel.reliability_card.addWidget(panel.reliability_switch)
    panel.reliability_container = QWidget(panel.reliability_card)
    panel.alpha_edit = make_line_edit(
        panel.reliability_container, placeholder="0.85", fixed_width=100
    )
    validator = QDoubleValidator(0.50, 0.99, 2, panel.alpha_edit)
    validator.setNotation(QDoubleValidator.Notation.StandardNotation)
    panel.alpha_edit.setValidator(validator)
    hbox(
        panel.reliability_container,
        margins=(48, 12, 48, 12),
        spacing=10,
        items=(BodyLabel("目标 α 系数", panel.reliability_container), None, panel.alpha_edit),
    )
    panel.reliability_card.addGroupWidget(panel.reliability_container)
    panel.reliability_card.setExpand(True)
    quality_group.addSettingCard(panel.reliability_card)
    container_layout.addWidget(quality_group)


def _build_ai_group(
    panel: DashboardRunSetupPanel, container: QWidget, container_layout: QVBoxLayout
) -> None:
    panel.ai_section_container = QWidget(container)
    apply_transparent_surface(panel.ai_section_container)
    panel.ai_section = RuntimeAISection(
        panel.ai_section_container,
        panel.dashboard,
        ai_settings=panel.dashboard.controller.ai_settings,
    )
    vbox(panel.ai_section_container, margins=0, spacing=0, items=(panel.ai_section.group,))
    panel.ai_section_container.setVisible(False)
    container_layout.addWidget(panel.ai_section_container)
