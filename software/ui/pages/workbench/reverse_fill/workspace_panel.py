from __future__ import annotations

import os
from collections.abc import Mapping
from typing import TYPE_CHECKING

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QStackedWidget, QWidget
from qfluentwidgets import CaptionLabel, FluentIcon, IconInfoBadge, PrimaryPushButton, PushButton
from shiboken6 import isValid
from surveycore.core.reverse_fill.schema import ReverseFillSpec, reverse_fill_format_label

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
from software.ui.pages.workbench.shared.layout_helpers import hbox, make_button, vbox

if TYPE_CHECKING:
    from PySide6.QtWidgets import QHBoxLayout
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
        SettingCardGroup,
        StrongBodyLabel,
        TableWidget,
        VerticalSeparator,
    )

    from software.ui.widgets.no_wheel import NoWheelSpinBox

_LOADING_STAGE_LABELS = {
    "preparing": "正在准备样本",
    "questions": "正在检查题目映射",
    "samples": "正在校验样本",
    "assembling": "正在整理校验结果",
}


class ReverseFillWorkspacePanel(QWidget):
    browseFileRequested = Signal()
    cancelPreviewRequested = Signal()
    openWizardRequested = Signal()
    proceedRequested = Signal()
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
    options_card: ExpandGroupSettingCard
    format_combo: ComboBox
    start_row_spin: NoWheelSpinBox
    mapping_section: QWidget
    filter_segmented: SegmentedWidget
    mapping_table: TableWidget

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._plan_items: list[ReverseFillPlanItem] = []
        self._filter_mode = "all"
        self._hero_badge: IconInfoBadge | None = None
        apply_transparent_surface(self)
        self._build_ui()
        self._bind_events()

    def _build_ui(self) -> None:
        self.change_file_btn = make_button("更换文件", self, icon=FluentIcon.FOLDER_ADD)
        self.change_file_btn.hide()

        self.body_stack = QStackedWidget(self)
        apply_transparent_stacked_widget(self.body_stack)
        build_empty_view(self)
        build_loading_view(self)
        build_result_view(self)
        for view in (self.empty_view, self.loading_view, self.result_scroll):
            self.body_stack.addWidget(view)
        self.body_stack.setCurrentWidget(self.empty_view)

        self.footer_hint_label = CaptionLabel("", self)
        self.start_btn = make_button(
            "下一步", self, icon=FluentIcon.RIGHT_ARROW, cls=PrimaryPushButton
        )
        self.start_btn.setFixedHeight(38)
        self.start_btn.setEnabled(False)

        vbox(
            self,
            margins=(20, 12, 20, 16),
            spacing=12,
            items=(
                hbox(margins=0, spacing=10, items=(None, self.change_file_btn)),
                (self.body_stack, 1),
                hbox(
                    margins=(0, 4, 0, 0),
                    spacing=12,
                    items=(self.footer_hint_label, None, self.start_btn),
                ),
            ),
        )

    def _bind_events(self) -> None:
        for btn in (self.change_file_btn, self.select_file_btn, self.retry_file_btn):
            btn.clicked.connect(self.browseFileRequested.emit)
        self.cancel_preview_btn.clicked.connect(self.cancelPreviewRequested.emit)
        self.open_wizard_btn.clicked.connect(self.openWizardRequested.emit)
        self.start_btn.clicked.connect(self.proceedRequested.emit)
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
        label = reverse_fill_format_label(str(self.format_combo.currentData() or "auto"))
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
        self._hero_badge = make_status_badge(level, self.hero_badge_slot)
        self.hero_badge_layout.addWidget(self._hero_badge)

    def _set_error_detail(self, text: str) -> None:
        clean = str(text or "").strip()
        self.error_detail_label.setText(clean)
        self.error_detail_label.setVisible(bool(clean))

    def show_empty_state(self) -> None:
        QFluentCompat.set_indeterminate_progress_active(self.loading_ring, False)
        for btn in (self.change_file_btn, self.open_wizard_btn, self.retry_file_btn):
            btn.hide()
        self._plan_items = []
        self.mapping_table.setRowCount(0)
        self.footer_hint_label.setText("请选择问卷星导出的 Excel 文件")
        self.body_stack.setCurrentWidget(self.empty_view)

    def show_loading_state(self, source_path: str) -> None:
        for btn in (self.change_file_btn, self.open_wizard_btn, self.retry_file_btn):
            btn.hide()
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
        if label := _LOADING_STAGE_LABELS.get(stage):
            self.loading_stage_label.setText(f"{label} ({current}/{total})")
        if int(total or 0) > 0:
            pct = max(0, min(100, int((int(current or 0) / max(int(total or 0), 1)) * 100)))
            self.loading_progress_bar.setValue(pct)
            self.loading_progress_bar.show()
        else:
            self.loading_progress_bar.hide()

    def set_cancelling_state(self, stage: str) -> None:
        self.cancel_preview_btn.setEnabled(False)
        self.cancel_preview_btn.setText("正在取消...")
        self.loading_stage_label.setText(
            "正在等待当前文件读取结束" if stage == "reading" else "正在停止预检"
        )

    def show_result_state(
        self,
        spec: ReverseFillSpec,
        source_path: str,
        *,
        display_numbers: Mapping[int, int] | None = None,
    ) -> ReverseFillSummary:
        QFluentCompat.set_indeterminate_progress_active(self.loading_ring, False)
        items = build_plan_items(spec, display_numbers=display_numbers)
        summary = build_spec_summary(spec, items)
        self._plan_items = items

        self.change_file_btn.show()
        self.settings_group.show()
        self.retry_file_btn.hide()
        self.hero_metric_label.setText(f"{summary.target_num} 份")
        self._set_hero_badge(summary.status_level)
        self.hero_status_label.setText(summary.status_title)

        full_path = str(source_path or spec.source_path or "").strip()
        self.file_meta_label.setText(os.path.basename(full_path) or "未命名文件")
        self.file_meta_label.setToolTip(full_path)
        self.format_meta_label.setText(summary.format_label)

        parts = [f"正常 {summary.normal_count} 题"]
        if summary.fallback_count > 0:
            parts.append(f"回退 {summary.fallback_count} 题")
        if summary.blocked_count > 0:
            parts.append(f"阻塞 {summary.blocked_count} 题")
        self.match_meta_label.setText("，".join(parts))
        for w in (self.meta_sep_1, self.meta_sep_2, self.format_meta_label, self.match_meta_label):
            w.show()

        self._set_error_detail(summary.status_detail)
        self.open_wizard_btn.setVisible(bool(summary.actionable_issue_nums))

        if items:
            self.mapping_section.show()
            if summary.issue_count > 0:
                if (all_item := self.filter_segmented.widget("all")) is not None:
                    all_item.setText(f"全部 ({len(items)})")
                if (issue_item := self.filter_segmented.widget("issues")) is not None:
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
        self, title: str, detail: str, source_path: str = "", *, cancelled: bool = False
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

        full_path = str(source_path or "").strip()
        self.file_meta_label.setText(os.path.basename(full_path) or "未选择文件")
        self.file_meta_label.setToolTip(full_path)
        for w in (self.meta_sep_1, self.meta_sep_2, self.format_meta_label, self.match_meta_label):
            w.hide()

        self._set_error_detail(detail)
        self.footer_hint_label.setText(
            "已取消当前预检" if cancelled else "请重新选择有效的 Excel 文件"
        )
        self.body_stack.setCurrentWidget(self.result_scroll)

    def _render_table_rows(self) -> None:
        render_mapping_table_rows(
            self.mapping_table, self._plan_items, filter_mode=self._filter_mode
        )

    def set_format_value(self, fmt: str) -> None:
        idx = self.format_combo.findData(str(fmt or "auto"))
        with QSignalBlocker(self.format_combo):
            self.format_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._sync_options_subtitle()

    def set_start_row_value(self, row: int) -> None:
        with QSignalBlocker(self.start_row_spin):
            self.start_row_spin.setValue(max(1, int(row or 1)))
        self._sync_options_subtitle()

    def set_running_state(self, running: bool) -> None:
        self.change_file_btn.setEnabled(not running)
        self.options_card.setEnabled(not running)
        self.start_btn.setText("执行中..." if running else "下一步")

    def stop_animations(self) -> None:
        QFluentCompat.set_indeterminate_progress_active(self.loading_ring, False)

    def drop_widgets(self) -> tuple[QWidget, ...]:
        widgets: list[QWidget] = [self, self.empty_view, self.drop_card, self.result_scroll]
        if (viewport := self.result_scroll.viewport()) is not None:
            widgets.append(viewport)
        return tuple(widgets)
