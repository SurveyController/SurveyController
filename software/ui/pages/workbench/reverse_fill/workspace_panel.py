from __future__ import annotations

import os

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QSizePolicy,
    QStackedWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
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
    TransparentToolButton,
    VerticalSeparator,
)
from shiboken6 import isValid
from surveycore.core.reverse_fill.schema import ReverseFillSpec, reverse_fill_format_label

from software.app.config import HTTP_MAX_THREADS
from software.ui.helpers.qfluent_compat import QFluentCompat
from software.ui.pages.workbench.reverse_fill.logic import (
    FORMAT_CHOICES,
    ReverseFillPlanItem,
    ReverseFillSummary,
    build_plan_items,
    build_spec_summary,
)
from software.ui.pages.workbench.shared.table_helpers import set_table_text
from software.ui.widgets.no_wheel import NoWheelSpinBox
from software.ui.widgets.setting_cards import SliderSettingCard, set_widget_enabled_with_opacity


def _make_badge(level: str, parent: QWidget) -> IconInfoBadge:
    normalized = str(level or "").strip().lower()
    if normalized == "success":
        return IconInfoBadge.success(FluentIcon.ACCEPT_MEDIUM, parent=parent)
    if normalized == "warning":
        return IconInfoBadge.warning(FluentIcon.INFO, parent=parent)
    if normalized == "error":
        return IconInfoBadge.error(FluentIcon.CANCEL_MEDIUM, parent=parent)
    return IconInfoBadge.info(FluentIcon.INFO, parent=parent)


class ReverseFillWorkspacePanel(QWidget):
    backRequested = Signal()
    browseFileRequested = Signal()
    cancelPreviewRequested = Signal()
    openWizardRequested = Signal()
    startRequested = Signal()
    threadsChanged = Signal(int)
    randomIpToggled = Signal(bool)
    formatChanged = Signal(str)
    startRowChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._plan_items: list[ReverseFillPlanItem] = []
        self._filter_mode = "all"
        self._hero_badge: IconInfoBadge | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)
        self._build_ui()
        self._bind_events()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 12, 20, 16)
        root.setSpacing(12)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(10)

        self.back_btn = TransparentToolButton(FluentIcon.RETURN, self)
        self.back_btn.setFixedSize(34, 34)
        self.back_btn.setToolTip("返回修改问卷链接")
        header_row.addWidget(self.back_btn)

        self.title_label = SubtitleLabel("Excel 反填", self)
        header_row.addWidget(self.title_label)

        self.question_count_label = CaptionLabel("", self)
        header_row.addWidget(self.question_count_label)
        header_row.addStretch(1)

        self.change_file_btn = PushButton(FluentIcon.FOLDER_ADD, "更换文件", self)
        self.change_file_btn.hide()
        header_row.addWidget(self.change_file_btn)
        root.addLayout(header_row)

        self.body_stack = QStackedWidget(self)
        self.body_stack.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.body_stack.setAutoFillBackground(False)
        self.body_stack.setStyleSheet("QStackedWidget { background: transparent; border: none; }")

        self._build_empty_view()
        self._build_loading_view()
        self._build_result_view()

        self.body_stack.addWidget(self.empty_view)
        self.body_stack.addWidget(self.loading_view)
        self.body_stack.addWidget(self.result_scroll)
        self.body_stack.setCurrentWidget(self.empty_view)
        root.addWidget(self.body_stack, 1)

        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 4, 0, 0)
        footer_row.setSpacing(12)
        self.footer_hint_label = CaptionLabel("", self)
        footer_row.addWidget(self.footer_hint_label)
        footer_row.addStretch(1)
        self.start_btn = PrimaryPushButton(FluentIcon.PLAY, "开始执行", self)
        self.start_btn.setFixedHeight(38)
        self.start_btn.setEnabled(False)
        footer_row.addWidget(self.start_btn)
        root.addLayout(footer_row)

    def _build_empty_view(self) -> None:
        self.empty_view = QWidget(self.body_stack)
        self.empty_view.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.empty_view.setAutoFillBackground(False)
        outer = QVBoxLayout(self.empty_view)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addStretch(1)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)

        self.drop_card = CardWidget(self.empty_view)
        self.drop_card.setAcceptDrops(True)
        self.drop_card.setMaximumWidth(560)
        self.drop_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        card_layout = QVBoxLayout(self.drop_card)
        card_layout.setContentsMargins(40, 44, 40, 44)
        card_layout.setSpacing(16)

        icon = IconWidget(FluentIcon.DOCUMENT, self.drop_card)
        icon.setFixedSize(44, 44)
        icon_row = QHBoxLayout()
        icon_row.addStretch(1)
        icon_row.addWidget(icon)
        icon_row.addStretch(1)
        card_layout.addLayout(icon_row)

        drop_title = SubtitleLabel("拖入或选择 Excel 文件", self.drop_card)
        drop_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(drop_title)

        drop_desc = CaptionLabel("仅支持问卷星导出的 .xlsx 数据文件", self.drop_card)
        drop_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(drop_desc)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.select_file_btn = PrimaryPushButton(
            FluentIcon.FOLDER_ADD, "选择 Excel 文件", self.drop_card
        )
        self.select_file_btn.setFixedHeight(40)
        btn_row.addWidget(self.select_file_btn)
        btn_row.addStretch(1)
        card_layout.addLayout(btn_row)

        row.addWidget(self.drop_card, 8)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(1)

    def _build_loading_view(self) -> None:
        self.loading_view = QWidget(self.body_stack)
        self.loading_view.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.loading_view.setAutoFillBackground(False)
        outer = QVBoxLayout(self.loading_view)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addStretch(1)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)

        box = QWidget(self.loading_view)
        box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        box.setAutoFillBackground(False)
        box.setMaximumWidth(480)
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(0, 0, 0, 0)
        box_layout.setSpacing(16)

        ring_row = QHBoxLayout()
        ring_row.addStretch(1)
        self.loading_ring = IndeterminateProgressRing(box, start=False)
        self.loading_ring.setFixedSize(48, 48)
        self.loading_ring.setStrokeWidth(4)
        ring_row.addWidget(self.loading_ring)
        ring_row.addStretch(1)
        box_layout.addLayout(ring_row)

        self.loading_stage_label = StrongBodyLabel("正在读取 Excel 文件", box)
        self.loading_stage_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box_layout.addWidget(self.loading_stage_label)

        self.loading_progress_bar = ProgressBar(box)
        self.loading_progress_bar.setRange(0, 100)
        self.loading_progress_bar.setValue(0)
        self.loading_progress_bar.hide()
        box_layout.addWidget(self.loading_progress_bar)

        self.loading_file_label = CaptionLabel("", box)
        self.loading_file_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.loading_file_label.setWordWrap(True)
        box_layout.addWidget(self.loading_file_label)

        cancel_row = QHBoxLayout()
        cancel_row.addStretch(1)
        self.cancel_preview_btn = PushButton(FluentIcon.CANCEL_MEDIUM, "取消预检", box)
        cancel_row.addWidget(self.cancel_preview_btn)
        cancel_row.addStretch(1)
        box_layout.addLayout(cancel_row)

        row.addWidget(box, 8)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(1)

    def _build_result_view(self) -> None:
        self.result_scroll = ScrollArea(self.body_stack)
        self.result_scroll.setWidgetResizable(True)
        self.result_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content_host = QWidget(self.result_scroll)
        content_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        content_host.setAutoFillBackground(False)
        self.result_scroll.setWidget(content_host)
        self.result_scroll.enableTransparentBackground()
        viewport = self.result_scroll.viewport()
        if viewport is not None:
            viewport.setAutoFillBackground(False)
            viewport.setStyleSheet("background: transparent;")

        host_layout = QHBoxLayout(content_host)
        host_layout.setContentsMargins(0, 4, 0, 16)
        host_layout.addStretch(1)

        container = QWidget(content_host)
        container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        container.setAutoFillBackground(False)
        container.setMaximumWidth(860)
        container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(20)

        hero_widget = QWidget(container)
        hero_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        hero_widget.setAutoFillBackground(False)
        hero_layout = QHBoxLayout(hero_widget)
        hero_layout.setContentsMargins(4, 6, 4, 6)
        hero_layout.setSpacing(16)

        hero_left = QVBoxLayout()
        hero_left.setContentsMargins(0, 0, 0, 0)
        hero_left.setSpacing(8)

        hero_top = QHBoxLayout()
        hero_top.setContentsMargins(0, 0, 0, 0)
        hero_top.setSpacing(12)
        self.hero_metric_label = LargeTitleLabel("0 份", hero_widget)
        hero_top.addWidget(self.hero_metric_label)

        self.hero_badge_slot = QWidget(hero_widget)
        self.hero_badge_slot.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.hero_badge_slot.setAutoFillBackground(False)
        self.hero_badge_layout = QHBoxLayout(self.hero_badge_slot)
        self.hero_badge_layout.setContentsMargins(0, 0, 0, 0)
        self.hero_badge_layout.setSpacing(0)
        hero_top.addWidget(self.hero_badge_slot)

        self.hero_status_label = StrongBodyLabel("", hero_widget)
        hero_top.addWidget(self.hero_status_label)
        hero_top.addStretch(1)
        hero_left.addLayout(hero_top)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(10)
        self.file_meta_label = CaptionLabel("", hero_widget)
        self.format_meta_label = CaptionLabel("", hero_widget)
        self.match_meta_label = CaptionLabel("", hero_widget)
        self.meta_sep_1 = VerticalSeparator(hero_widget)
        self.meta_sep_2 = VerticalSeparator(hero_widget)
        meta_row.addWidget(self.file_meta_label)
        meta_row.addWidget(self.meta_sep_1)
        meta_row.addWidget(self.format_meta_label)
        meta_row.addWidget(self.meta_sep_2)
        meta_row.addWidget(self.match_meta_label)
        meta_row.addStretch(1)
        hero_left.addLayout(meta_row)

        self.error_detail_label = BodyLabel("", hero_widget)
        self.error_detail_label.setWordWrap(True)
        self.error_detail_label.hide()
        hero_left.addWidget(self.error_detail_label)

        hero_layout.addLayout(hero_left, 1)

        hero_actions = QVBoxLayout()
        hero_actions.setContentsMargins(0, 0, 0, 0)
        hero_actions.setSpacing(8)
        hero_actions.addStretch(1)
        self.open_wizard_btn = PrimaryPushButton(FluentIcon.EDIT, "处理异常题目", hero_widget)
        self.open_wizard_btn.hide()
        self.retry_file_btn = PrimaryPushButton(FluentIcon.FOLDER_ADD, "重新选择文件", hero_widget)
        self.retry_file_btn.hide()
        hero_actions.addWidget(self.open_wizard_btn)
        hero_actions.addWidget(self.retry_file_btn)
        hero_actions.addStretch(1)
        hero_layout.addLayout(hero_actions)

        container_layout.addWidget(hero_widget)
        container_layout.addWidget(HorizontalSeparator(container))

        self.settings_group = SettingCardGroup("运行设置", container)
        self.threads_card = SliderSettingCard(
            FluentIcon.APPLICATION,
            "反填并发数",
            "同时运行的独立 HTTP 会话数量",
            min_val=1,
            max_val=HTTP_MAX_THREADS,
            default=1,
            parent=self.settings_group,
        )
        self.settings_group.addSettingCard(self.threads_card)

        self.random_ip_card = SettingCard(
            FluentIcon.GLOBE,
            "随机 IP",
            "使用代理 IP 模拟不同地区访问，并绕过智能验证",
            self.settings_group,
        )
        self.random_ip_loading_ring = IndeterminateProgressRing(self.random_ip_card, start=False)
        self.random_ip_loading_ring.setFixedSize(18, 18)
        self.random_ip_loading_ring.setStrokeWidth(2)
        self.random_ip_loading_ring.hide()
        self.random_ip_loading_label = CaptionLabel("", self.random_ip_card)
        self.random_ip_loading_label.hide()
        self.random_ip_switch = SwitchButton(self.random_ip_card, IndicatorPosition.RIGHT)
        self.random_ip_switch.setOnText("开")
        self.random_ip_switch.setOffText("关")
        self.random_ip_card.hBoxLayout.addWidget(
            self.random_ip_loading_ring, 0, Qt.AlignmentFlag.AlignRight
        )
        self.random_ip_card.hBoxLayout.addSpacing(8)
        self.random_ip_card.hBoxLayout.addWidget(
            self.random_ip_loading_label, 0, Qt.AlignmentFlag.AlignRight
        )
        self.random_ip_card.hBoxLayout.addSpacing(8)
        self.random_ip_card.hBoxLayout.addWidget(
            self.random_ip_switch, 0, Qt.AlignmentFlag.AlignRight
        )
        self.random_ip_card.hBoxLayout.addSpacing(16)
        self.settings_group.addSettingCard(self.random_ip_card)

        self.options_card = ExpandGroupSettingCard(
            FluentIcon.SETTING,
            "Excel 读取选项",
            "自动识别，从第 1 行开始",
            self.settings_group,
        )
        options_detail = QWidget(self.options_card)
        options_layout = QVBoxLayout(options_detail)
        options_layout.setContentsMargins(48, 12, 48, 14)
        options_layout.setSpacing(12)

        format_row = QHBoxLayout()
        format_row.setContentsMargins(0, 0, 0, 0)
        format_row.setSpacing(10)
        format_row.addWidget(BodyLabel("导出格式", options_detail))
        format_row.addStretch(1)
        self.format_combo = ComboBox(options_detail)
        for value, label in FORMAT_CHOICES:
            self.format_combo.addItem(label, userData=value)
        self.format_combo.setMinimumWidth(180)
        format_row.addWidget(self.format_combo)
        options_layout.addLayout(format_row)

        start_row = QHBoxLayout()
        start_row.setContentsMargins(0, 0, 0, 0)
        start_row.setSpacing(10)
        start_row.addWidget(BodyLabel("起始数据行", options_detail))
        start_row.addStretch(1)
        self.start_row_spin = NoWheelSpinBox(options_detail)
        self.start_row_spin.setRange(1, 999999)
        self.start_row_spin.setValue(1)
        self.start_row_spin.setMinimumWidth(140)
        start_row.addWidget(self.start_row_spin)
        options_layout.addLayout(start_row)

        self.options_card.addGroupWidget(options_detail)
        self.options_card.setExpand(False)
        self.settings_group.addSettingCard(self.options_card)
        container_layout.addWidget(self.settings_group)

        self.mapping_section = QWidget(container)
        self.mapping_section.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.mapping_section.setAutoFillBackground(False)
        mapping_layout = QVBoxLayout(self.mapping_section)
        mapping_layout.setContentsMargins(0, 0, 0, 0)
        mapping_layout.setSpacing(14)
        mapping_layout.addWidget(HorizontalSeparator(self.mapping_section))

        mapping_header = QHBoxLayout()
        mapping_header.setContentsMargins(0, 0, 0, 0)
        mapping_header.setSpacing(12)
        mapping_header.addWidget(StrongBodyLabel("题目匹配详情", self.mapping_section))
        mapping_header.addStretch(1)
        self.filter_segmented = SegmentedWidget(self.mapping_section)
        self.filter_segmented.addItem("all", "全部")
        self.filter_segmented.addItem("issues", "仅异常")
        self.filter_segmented.setCurrentItem("all")
        self.filter_segmented.hide()
        mapping_header.addWidget(self.filter_segmented)
        mapping_layout.addLayout(mapping_header)

        self.mapping_table = TableWidget(self.mapping_section)
        self.mapping_table.setColumnCount(5)
        self.mapping_table.setHorizontalHeaderLabels(
            ["题目", "题型", "状态", "对应列", "说明与建议"]
        )
        self.mapping_table.verticalHeader().setVisible(False)
        self.mapping_table.setSelectionBehavior(TableWidget.SelectionBehavior.SelectRows)
        self.mapping_table.setEditTriggers(TableWidget.EditTrigger.NoEditTriggers)
        self.mapping_table.setAlternatingRowColors(True)
        self.mapping_table.setWordWrap(True)
        self.mapping_table.setMinimumHeight(280)
        table_header = self.mapping_table.horizontalHeader()
        table_header.setSectionResizeMode(0, table_header.ResizeMode.ResizeToContents)
        table_header.setSectionResizeMode(1, table_header.ResizeMode.ResizeToContents)
        table_header.setSectionResizeMode(2, table_header.ResizeMode.ResizeToContents)
        table_header.setSectionResizeMode(3, table_header.ResizeMode.Stretch)
        table_header.setSectionResizeMode(4, table_header.ResizeMode.Stretch)
        mapping_layout.addWidget(self.mapping_table)

        container_layout.addWidget(self.mapping_section)
        container_layout.addStretch(1)

        host_layout.addWidget(container, 1000)
        host_layout.addStretch(1)

    def _bind_events(self) -> None:
        self.back_btn.clicked.connect(self.backRequested.emit)
        self.change_file_btn.clicked.connect(self.browseFileRequested.emit)
        self.select_file_btn.clicked.connect(self.browseFileRequested.emit)
        self.retry_file_btn.clicked.connect(self.browseFileRequested.emit)
        self.cancel_preview_btn.clicked.connect(self.cancelPreviewRequested.emit)
        self.open_wizard_btn.clicked.connect(self.openWizardRequested.emit)
        self.start_btn.clicked.connect(self.startRequested.emit)
        self.threads_card.slider.valueChanged.connect(self.threadsChanged.emit)
        self.random_ip_switch.checkedChanged.connect(self.randomIpToggled.emit)
        self.format_combo.currentIndexChanged.connect(self._on_format_combo_changed)
        self.start_row_spin.valueChanged.connect(self.startRowChanged.emit)
        self.filter_segmented.currentItemChanged.connect(self._on_filter_changed)

    def _on_format_combo_changed(self) -> None:
        value = str(self.format_combo.currentData() or "auto")
        self._sync_options_subtitle()
        self.formatChanged.emit(value)

    def _on_filter_changed(self, route_key: str) -> None:
        self._filter_mode = "issues" if route_key == "issues" else "all"
        self._render_table_rows()

    def _sync_options_subtitle(self) -> None:
        fmt = str(self.format_combo.currentData() or "auto")
        label = reverse_fill_format_label(fmt)
        row = max(1, int(self.start_row_spin.value() or 1))
        self.options_card.card.setContent(f"{label}，从第 {row} 行开始")

    def _set_hero_badge(self, level: str) -> None:
        if self._hero_badge is not None:
            try:
                if isValid(self._hero_badge):
                    self.hero_badge_layout.removeWidget(self._hero_badge)
                    self._hero_badge.hide()
                    self._hero_badge.deleteLater()
            except Exception:
                pass
            self._hero_badge = None
        badge = _make_badge(level, self.hero_badge_slot)
        self._hero_badge = badge
        self.hero_badge_layout.addWidget(badge)

    def set_survey_info(self, title: str, question_count: int) -> None:
        clean_title = str(title or "").strip() or "Excel 反填"
        self.title_label.setText(clean_title)
        if question_count > 0:
            self.question_count_label.setText(f"共 {question_count} 题")
            self.question_count_label.show()
        else:
            self.question_count_label.setText("")
            self.question_count_label.hide()

    def show_empty_state(self) -> None:
        QFluentCompat.set_indeterminate_progress_active(self.loading_ring, False)
        self.change_file_btn.hide()
        self.open_wizard_btn.hide()
        self.retry_file_btn.hide()
        self._plan_items = []
        self.mapping_table.setRowCount(0)
        self.footer_hint_label.setText("请选择问卷星导出的 Excel 文件")
        self.body_stack.setCurrentWidget(self.empty_view)

    def show_loading_state(self, source_path: str) -> None:
        self.change_file_btn.hide()
        self.open_wizard_btn.hide()
        self.retry_file_btn.hide()
        self.cancel_preview_btn.setEnabled(True)
        self.cancel_preview_btn.setText("取消预检")
        self.loading_stage_label.setText("正在读取 Excel 文件")
        self.loading_progress_bar.hide()
        self.loading_progress_bar.setValue(0)
        self.loading_file_label.setText(os.path.basename(str(source_path or "").strip()))
        self.footer_hint_label.setText("正在校验 Excel 数据")
        self.body_stack.setCurrentWidget(self.loading_view)
        QFluentCompat.set_indeterminate_progress_active(self.loading_ring, True)

    def update_loading_progress(self, stage: str, current: int, total: int) -> None:
        if stage == "reading":
            self.loading_stage_label.setText("正在读取 Excel 文件")
            self.loading_progress_bar.hide()
            return
        if stage == "preparing":
            self.loading_stage_label.setText(f"正在准备样本 ({current}/{total})")
        elif stage == "questions":
            self.loading_stage_label.setText(f"正在检查题目映射 ({current}/{total})")
        elif stage == "samples":
            self.loading_stage_label.setText(f"正在校验样本 ({current}/{total})")
        elif stage == "assembling":
            self.loading_stage_label.setText(f"正在整理校验结果 ({current}/{total})")
        if int(total or 0) > 0:
            pct = max(0, min(100, int((int(current or 0) / max(int(total or 0), 1)) * 100)))
            self.loading_progress_bar.setValue(pct)
            self.loading_progress_bar.show()
        else:
            self.loading_progress_bar.hide()

    def set_cancelling_state(self, stage: str) -> None:
        self.cancel_preview_btn.setEnabled(False)
        self.cancel_preview_btn.setText("正在取消...")
        if stage == "reading":
            self.loading_stage_label.setText("正在等待当前文件读取结束")
        else:
            self.loading_stage_label.setText("正在停止预检")

    def show_result_state(
        self,
        spec: ReverseFillSpec,
        source_path: str,
    ) -> ReverseFillSummary:
        QFluentCompat.set_indeterminate_progress_active(self.loading_ring, False)
        items = build_plan_items(spec)
        summary = build_spec_summary(spec, items)
        self._plan_items = items

        self.change_file_btn.show()
        self.settings_group.show()
        self.retry_file_btn.hide()

        self.hero_metric_label.setText(f"{summary.target_num} 份")
        self._set_hero_badge(summary.status_level)
        self.hero_status_label.setText(summary.status_title)

        file_name = os.path.basename(str(source_path or spec.source_path or "").strip())
        self.file_meta_label.setText(file_name or "未命名文件")
        self.file_meta_label.setToolTip(str(source_path or spec.source_path or "").strip())
        self.format_meta_label.setText(summary.format_label)

        match_parts = [f"正常 {summary.normal_count} 题"]
        if summary.fallback_count > 0:
            match_parts.append(f"回退 {summary.fallback_count} 题")
        if summary.blocked_count > 0:
            match_parts.append(f"阻塞 {summary.blocked_count} 题")
        self.match_meta_label.setText("，".join(match_parts))
        self.meta_sep_1.show()
        self.meta_sep_2.show()
        self.format_meta_label.show()
        self.match_meta_label.show()

        if summary.status_detail:
            self.error_detail_label.setText(summary.status_detail)
            self.error_detail_label.show()
        else:
            self.error_detail_label.setText("")
            self.error_detail_label.hide()

        self.open_wizard_btn.setVisible(bool(summary.actionable_issue_nums))

        if items:
            self.mapping_section.show()
            if summary.issue_count > 0:
                all_item = self.filter_segmented.widget("all")
                issue_item = self.filter_segmented.widget("issues")
                if all_item is not None:
                    all_item.setText(f"全部 ({len(items)})")
                if issue_item is not None:
                    issue_item.setText(f"仅异常 ({summary.issue_count})")
                self.filter_segmented.show()
            else:
                self._filter_mode = "all"
                self.filter_segmented.setCurrentItem("all")
                self.filter_segmented.hide()
            self._render_table_rows()
        else:
            self.mapping_table.setRowCount(0)
            self.mapping_section.hide()

        self.body_stack.setCurrentWidget(self.result_scroll)
        return summary

    def show_error_state(
        self,
        title: str,
        detail: str,
        source_path: str = "",
        *,
        cancelled: bool = False,
    ) -> None:
        QFluentCompat.set_indeterminate_progress_active(self.loading_ring, False)
        self._plan_items = []
        self.mapping_table.setRowCount(0)
        self.change_file_btn.show()
        self.open_wizard_btn.hide()
        self.retry_file_btn.show()
        self.settings_group.hide()
        self.mapping_section.hide()

        self.hero_metric_label.setText("已取消" if cancelled else "无法导入")
        self._set_hero_badge("warning" if cancelled else "error")
        self.hero_status_label.setText(title)

        file_name = os.path.basename(str(source_path or "").strip())
        self.file_meta_label.setText(file_name or "未选择文件")
        self.file_meta_label.setToolTip(str(source_path or "").strip())
        self.meta_sep_1.hide()
        self.meta_sep_2.hide()
        self.format_meta_label.hide()
        self.match_meta_label.hide()

        clean_detail = str(detail or "").strip()
        if clean_detail:
            self.error_detail_label.setText(clean_detail)
            self.error_detail_label.show()
        else:
            self.error_detail_label.setText("")
            self.error_detail_label.hide()

        self.footer_hint_label.setText(
            "请重新选择有效的 Excel 文件" if not cancelled else "已取消当前预检"
        )
        self.body_stack.setCurrentWidget(self.result_scroll)

    def _render_table_rows(self) -> None:
        if self._filter_mode == "issues":
            visible_items = [item for item in self._plan_items if item.is_issue]
        else:
            visible_items = list(self._plan_items)

        self.mapping_table.setRowCount(len(visible_items))
        for row_index, item in enumerate(visible_items):
            set_table_text(self.mapping_table, row_index, 0, item.question_label)
            set_table_text(self.mapping_table, row_index, 1, item.question_type)
            self._set_status_cell(row_index, 2, item.status_label, item.badge_level)
            set_table_text(self.mapping_table, row_index, 3, item.columns_text)
            set_table_text(self.mapping_table, row_index, 4, item.detail_text)
        self.mapping_table.resizeRowsToContents()
        for row_index in range(len(visible_items)):
            if self.mapping_table.rowHeight(row_index) < 40:
                self.mapping_table.setRowHeight(row_index, 40)

    def _set_status_cell(self, row: int, column: int, label: str, badge_level: str) -> None:
        container = QWidget(self.mapping_table)
        container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        container.setAutoFillBackground(False)
        layout = QHBoxLayout(container)
        layout.setContentsMargins(8, 0, 8, 0)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(_make_badge(badge_level, container))
        layout.addWidget(BodyLabel(label, container))
        layout.addStretch(1)

        item = self.mapping_table.item(row, column)
        if item is None:
            item = QTableWidgetItem("")
            self.mapping_table.setItem(row, column, item)
        item.setData(Qt.ItemDataRole.UserRole, label)
        item.setToolTip(label)
        self.mapping_table.setCellWidget(row, column, container)

    def set_threads_value(self, value: int) -> None:
        normalized = max(1, min(HTTP_MAX_THREADS, int(value or 1)))
        with QSignalBlocker(self.threads_card.slider):
            self.threads_card.setValue(normalized)

    def set_format_value(self, fmt: str) -> None:
        index = self.format_combo.findData(str(fmt or "auto"))
        if index < 0:
            index = 0
        with QSignalBlocker(self.format_combo):
            self.format_combo.setCurrentIndex(index)
        self._sync_options_subtitle()

    def set_start_row_value(self, row: int) -> None:
        normalized = max(1, int(row or 1))
        with QSignalBlocker(self.start_row_spin):
            self.start_row_spin.setValue(normalized)
        self._sync_options_subtitle()

    def set_random_ip_checked(self, enabled: bool) -> None:
        with QSignalBlocker(self.random_ip_switch):
            self.random_ip_switch.setChecked(bool(enabled))

    def set_random_ip_loading(self, loading: bool, message: str = "") -> None:
        active = bool(loading)
        text = str(message or "正在处理...") if active else ""
        QFluentCompat.set_indeterminate_progress_active(self.random_ip_loading_ring, active)
        self.random_ip_loading_label.setVisible(active)
        self.random_ip_loading_label.setText(text)
        set_widget_enabled_with_opacity(self.random_ip_switch, not active)

    def set_running_state(self, running: bool, *, completed: bool = False) -> None:
        active = bool(running)
        self.back_btn.setEnabled(not active)
        self.change_file_btn.setEnabled(not active)
        self.threads_card.setEnabled(not active)
        self.options_card.setEnabled(not active)
        if active:
            self.start_btn.setText("执行中...")
            self.start_btn.setEnabled(False)
            return
        self.start_btn.setText("重新开始" if completed else "开始执行")

    def stop_animations(self) -> None:
        QFluentCompat.set_indeterminate_progress_active(self.loading_ring, False)
        QFluentCompat.set_indeterminate_progress_active(self.random_ip_loading_ring, False)

    def drop_widgets(self) -> tuple[QWidget, ...]:
        widgets: list[QWidget] = [self, self.empty_view, self.drop_card, self.result_scroll]
        viewport = self.result_scroll.viewport()
        if viewport is not None:
            widgets.append(viewport)
        return tuple(widgets)
