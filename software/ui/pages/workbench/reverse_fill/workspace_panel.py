from __future__ import annotations

import os
from typing import TYPE_CHECKING

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    IconInfoBadge,
    PrimaryPushButton,
    PushButton,
    SubtitleLabel,
    TransparentToolButton,
)
from shiboken6 import isValid
from surveycore.core.reverse_fill.schema import ReverseFillSpec, reverse_fill_format_label

from software.app.config import HTTP_MAX_THREADS
from software.ui.helpers.qfluent_compat import QFluentCompat
from software.ui.helpers.theme_style import (
    apply_transparent_stacked_widget,
    apply_transparent_surface,
)
from software.ui.pages.workbench.reverse_fill.logic import (
    ReverseFillPlanItem,
    ReverseFillSummary,
    build_plan_items,
    build_spec_summary,
)
from software.ui.pages.workbench.reverse_fill.workspace_table import render_mapping_table_rows
from software.ui.pages.workbench.reverse_fill.workspace_views import (
    build_empty_view,
    build_loading_view,
    build_result_view,
    make_status_badge,
)
from software.ui.widgets.setting_cards import set_widget_enabled_with_opacity

if TYPE_CHECKING:
    from qfluentwidgets import (
        BodyLabel,
        CardWidget,
        ComboBox,
        ExpandGroupSettingCard,
        IndeterminateProgressRing,
        LargeTitleLabel,
        ProgressBar,
        ScrollArea,
        SegmentedWidget,
        SettingCard,
        SettingCardGroup,
        StrongBodyLabel,
        SwitchButton,
        TableWidget,
        VerticalSeparator,
    )

    from software.ui.widgets.no_wheel import NoWheelSpinBox
    from software.ui.widgets.setting_cards import SliderSettingCard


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

    empty_view: QWidget
    drop_card: CardWidget
    select_file_btn: PrimaryPushButton
    loading_view: QWidget
    loading_ring: IndeterminateProgressRing
    loading_stage_label: StrongBodyLabel
    loading_progress_bar: ProgressBar
    loading_file_label: CaptionLabel
    cancel_preview_btn: PushButton
    result_scroll: ScrollArea
    hero_metric_label: LargeTitleLabel
    hero_badge_slot: QWidget
    hero_badge_layout: QHBoxLayout
    hero_status_label: StrongBodyLabel
    file_meta_label: CaptionLabel
    format_meta_label: CaptionLabel
    match_meta_label: CaptionLabel
    meta_sep_1: VerticalSeparator
    meta_sep_2: VerticalSeparator
    error_detail_label: BodyLabel
    open_wizard_btn: PrimaryPushButton
    retry_file_btn: PrimaryPushButton
    settings_group: SettingCardGroup
    threads_card: SliderSettingCard
    random_ip_card: SettingCard
    random_ip_loading_ring: IndeterminateProgressRing
    random_ip_loading_label: CaptionLabel
    random_ip_switch: SwitchButton
    options_card: ExpandGroupSettingCard
    format_combo: ComboBox
    start_row_spin: NoWheelSpinBox
    mapping_section: QWidget
    filter_segmented: SegmentedWidget
    mapping_table: TableWidget

    def __init__(self, parent: QWidget | None = None, *, embedded: bool = False) -> None:
        super().__init__(parent)
        self._embedded = bool(embedded)
        self._plan_items: list[ReverseFillPlanItem] = []
        self._filter_mode = "all"
        self._hero_badge: IconInfoBadge | None = None
        apply_transparent_surface(self)
        self._build_ui()
        self._bind_events()
        if self._embedded:
            self._apply_embedded_mode()

    def _apply_embedded_mode(self) -> None:
        self.back_btn.hide()
        self.title_label.hide()
        self.question_count_label.hide()
        self.threads_card.hide()
        self.random_ip_card.hide()
        self.start_btn.setIcon(FluentIcon.RIGHT_ARROW)
        self.start_btn.setText("下一步")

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
        apply_transparent_stacked_widget(self.body_stack)

        build_empty_view(self)
        build_loading_view(self)
        build_result_view(self)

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
        badge = make_status_badge(level, self.hero_badge_slot)
        self._hero_badge = badge
        self.hero_badge_layout.addWidget(badge)

    def set_survey_info(self, title: str, question_count: int) -> None:
        if self._embedded:
            return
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
        render_mapping_table_rows(
            self.mapping_table,
            self._plan_items,
            filter_mode=self._filter_mode,
        )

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
        if self._embedded:
            self.start_btn.setIcon(FluentIcon.RIGHT_ARROW)
            self.start_btn.setText("下一步")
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
