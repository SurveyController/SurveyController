from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import QSignalBlocker, QTime, Signal
from PySide6.QtWidgets import QWidget

from software.core.config.schema import RuntimeConfig
from software.network.config import PROXY_SOURCE_CUSTOM
from software.network.proxy.policy.source import normalize_proxy_source
from software.ui.helpers.theme_style import apply_transparent_surface
from software.ui.pages.workbench.dashboard.run_setup_sections import build_run_setup_ui
from software.ui.pages.workbench.dashboard.run_setup_sync import (
    apply_config_to_panel,
    apply_user_agent_config,
    refresh_conditional_sections,
    refresh_quota_subtitle,
)
from software.ui.pages.workbench.runtime_panel.ai import RuntimeAISection
from software.ui.widgets.setting_cards import set_widget_enabled_with_opacity

if TYPE_CHECKING:
    from qfluentwidgets import (
        CaptionLabel,
        ExpandGroupSettingCard,
        LineEdit,
        PrimaryPushButton,
        ProgressBar,
        PushButton,
        SettingCard,
        SubtitleLabel,
        SwitchButton,
        TransparentToolButton,
    )

    from software.ui.pages.workbench.runtime_panel.datetime_window_card import (
        AnswerDateTimeWindowSettingCard,
    )
    from software.ui.pages.workbench.runtime_panel.duration_cards import DurationTimePicker
    from software.ui.pages.workbench.runtime_panel.random_ip_card import RandomIPSettingCard
    from software.ui.pages.workbench.runtime_panel.scheduled_ai_review_card import (
        ScheduledAIReviewSettingCard,
    )
    from software.ui.widgets.no_wheel import NoWheelSpinBox
    from software.ui.widgets.ratio_slider import RatioSlider
    from software.ui.widgets.setting_cards import SliderSettingCard


class DashboardRunSetupPanel(QWidget):
    backRequested = Signal()
    saveConfigRequested = Signal()
    startRequested = Signal()

    back_btn: TransparentToolButton
    title_label: SubtitleLabel
    summary_label: CaptionLabel
    target_card: SettingCard
    target_spin: NoWheelSpinBox
    thread_card: SliderSettingCard
    timing_card: ExpandGroupSettingCard
    interval_row_widget: QWidget
    interval_start_picker: DurationTimePicker
    interval_end_picker: DurationTimePicker
    duration_start_picker: DurationTimePicker
    duration_end_picker: DurationTimePicker
    scheduled_ai_review_card: ScheduledAIReviewSettingCard
    answer_datetime_card: AnswerDateTimeWindowSettingCard
    random_ip_card: RandomIPSettingCard
    random_ip_switch: SwitchButton
    quota_ratio_label: CaptionLabel
    get_quota_btn: PushButton
    quota_progress_bar: ProgressBar
    quality_group: QWidget
    ua_card: ExpandGroupSettingCard
    ua_switch: SwitchButton
    ua_container: QWidget
    ua_ratio_slider: RatioSlider
    reliability_card: ExpandGroupSettingCard
    reliability_switch: SwitchButton
    reliability_container: QWidget
    alpha_edit: LineEdit
    ai_section_container: QWidget
    ai_section: RuntimeAISection
    save_cfg_btn: PushButton
    start_btn: PrimaryPushButton

    def __init__(self, dashboard: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.dashboard = dashboard
        self._reverse_fill_mode = False
        self._scheduled_mode = False
        self.ai_section: RuntimeAISection
        apply_transparent_surface(self)
        self._build_ui()
        self._bind_events()
        self.dashboard.workbench_state.configChanged.connect(self._on_draft_config_changed)
        self.apply_config(self.dashboard.workbench_state.snapshot())
        ai_config = RuntimeConfig()
        self.ai_section.update_config(ai_config)
        self.dashboard.workbench_state.update_settings(
            ai_mode=ai_config.ai_mode,
            ai_config_mode=ai_config.ai_config_mode,
            ai_provider=ai_config.ai_provider,
            ai_api_key=ai_config.ai_api_key,
            ai_base_url=ai_config.ai_base_url,
            ai_api_protocol=ai_config.ai_api_protocol,
            ai_model=ai_config.ai_model,
            ai_system_prompt=ai_config.ai_system_prompt,
        )

    def _build_ui(self) -> None:
        build_run_setup_ui(self)

    def _bind_events(self) -> None:
        self.back_btn.clicked.connect(self.backRequested.emit)
        self.save_cfg_btn.clicked.connect(self.saveConfigRequested.emit)
        self.start_btn.clicked.connect(self.startRequested.emit)

        self.get_quota_btn.clicked.connect(self._on_get_quota_clicked)
        self.random_ip_switch.checkedChanged.connect(self._on_random_ip_toggled)
        self.random_ip_card.proxyCombo.currentIndexChanged.connect(self._on_proxy_source_changed)
        self.random_ip_card.provinceCombo.currentIndexChanged.connect(self._on_area_changed)
        self.random_ip_card.cityCombo.currentIndexChanged.connect(self._on_area_changed)
        self.random_ip_card.customApiEdit.editingFinished.connect(self._on_custom_api_finished)

        self.target_spin.valueChanged.connect(self._on_target_changed)
        self.thread_card.slider.valueChanged.connect(self._on_threads_changed)
        self.interval_start_picker.timeChanged.connect(self._on_interval_changed)
        self.interval_end_picker.timeChanged.connect(self._on_interval_changed)
        self.duration_start_picker.timeChanged.connect(self._on_duration_changed)
        self.duration_end_picker.timeChanged.connect(self._on_duration_changed)
        self.scheduled_ai_review_card.modeChanged.connect(
            self._on_scheduled_completion_mode_changed
        )
        self.answer_datetime_card.datetimeWindowChanged.connect(self._on_answer_datetime_changed)

        self.ua_switch.checkedChanged.connect(self._on_ua_switch_changed)
        self.ua_ratio_slider.valueChanged.connect(self._on_ua_ratio_changed)
        self.reliability_switch.checkedChanged.connect(self._on_reliability_toggled)
        self.alpha_edit.editingFinished.connect(self._on_alpha_finished)
        self.ai_section.configurationChanged.connect(
            lambda changes: self.dashboard.workbench_state.update_settings(**changes)
        )
        self.scheduled_ai_review_card.configurationChanged.connect(
            lambda changes: self.dashboard.workbench_state.update_settings(**changes)
        )

    def set_survey_summary(self, title: str, question_count: int) -> None:
        _ = title
        if self._scheduled_mode:
            self.summary_label.setText(
                f"定时抢填模式，已配置 {max(0, int(question_count or 0))} 条预填规则"
            )
            return
        self.summary_label.setText(f"共 {max(0, int(question_count or 0))} 题")

    def _refresh_conditional_sections(self) -> None:
        refresh_conditional_sections(self)

    def apply_runtime_snapshot(self, snapshot: dict[str, Any]) -> None:
        settings = dict((snapshot or {}).get("settings") or {})
        random_ip = (snapshot or {}).get("random_ip") or {}
        if "random_ip_enabled" in settings:
            enabled = bool(settings["random_ip_enabled"])
            with QSignalBlocker(self.random_ip_switch):
                self.random_ip_switch.setChecked(enabled)
            self.random_ip_card._sync_ip_enabled(enabled)
        running = bool(
            (snapshot or {}).get("running")
            or (snapshot or {}).get("initialization", {}).get("active")
        )
        self.thread_card.setEnabled(not running)
        self._refresh_quota_subtitle()
        loading = bool(random_ip.get("loading"))
        self.start_btn.setEnabled(not loading)
        self.random_ip_card.setLoading(loading, str(random_ip.get("loading_message") or ""))
        self._refresh_conditional_sections()

    def render_runtime_snapshot(self, snapshot: dict[str, Any]) -> None:
        self.apply_runtime_snapshot(snapshot)

    def _refresh_quota_subtitle(self) -> None:
        refresh_quota_subtitle(self)

    def _on_get_quota_clicked(self) -> None:
        future = cast(Any, self.window())._open_quota_redeem_dialog_async()
        future.add_done_callback(lambda _future: self._refresh_quota_subtitle())

    def _on_random_ip_toggled(self, checked: bool) -> None:
        controller = self.dashboard.controller
        controller.request_toggle_random_ip(bool(checked))
        self.apply_runtime_snapshot(controller.get_runtime_snapshot())

    def _on_proxy_source_changed(self) -> None:
        source = self.random_ip_card._get_selected_source()
        state = self.dashboard.workbench_state
        previous_source = state.proxy_source
        state.update_settings(
            proxy_source=source,
            proxy_area_code=self.random_ip_card.get_area_code(),
            custom_proxy_api=self.random_ip_card.customApiEdit.text().strip(),
        )
        if (
            previous_source == PROXY_SOURCE_CUSTOM
            and source != PROXY_SOURCE_CUSTOM
            and self.random_ip_switch.isChecked()
        ):
            self._on_random_ip_toggled(True)

    def _on_area_changed(self) -> None:
        self.dashboard.workbench_state.update_settings(
            proxy_area_code=self.random_ip_card.get_area_code(),
        )

    def _on_custom_api_finished(self) -> None:
        self.dashboard.workbench_state.update_settings(
            custom_proxy_api=self.random_ip_card.customApiEdit.text().strip(),
        )

    def _on_target_changed(self, value: int) -> None:
        self.dashboard.workbench_state.update_settings(target=int(value))

    def set_scheduled_mode(self, enabled: bool) -> None:
        self._scheduled_mode = bool(enabled)
        if self._scheduled_mode:
            self._reverse_fill_mode = False
            self.target_card.setVisible(False)
            self.thread_card.setVisible(False)
            self.interval_row_widget.setVisible(False)
            self.timing_card.card.setContent("配置单份问卷的作答时长（可设为 0 秒立即提交）")
            self.timing_card.setExpand(True)
            self.scheduled_ai_review_card.setVisible(True)
            self.scheduled_ai_review_card.apply_config(self.dashboard.workbench_state.snapshot())
            self.answer_datetime_card.setVisible(False)
            self.quality_group.setVisible(False)
            self.ai_section_container.setVisible(False)
            self.back_btn.setToolTip("返回修改定时预填规则")
            self.start_btn.setText("开始定时等待并自动提交")
        else:
            self.target_card.setVisible(True)
            self.thread_card.setVisible(True)
            self.interval_row_widget.setVisible(True)
            self.timing_card.card.setContent("配置提交间隔与单份问卷作答时长")
            self.scheduled_ai_review_card.setVisible(False)
            self.quality_group.setVisible(True)
            self.back_btn.setToolTip("返回修改题目配置")
            self.start_btn.setText("开始执行")
            self._refresh_conditional_sections()

    def _on_scheduled_completion_mode_changed(self, mode: str) -> None:
        is_ai = mode == "ai"
        self.dashboard.workbench_state.update_settings(
            scheduled_ai_review_enabled=is_ai,
            scheduled_wait_manual_completion=not is_ai,
        )

    def set_reverse_fill_mode(self, enabled: bool, target_num: int = 0) -> None:
        if self._scheduled_mode:
            self._reverse_fill_mode = False
            return
        self._reverse_fill_mode = bool(enabled)
        if self._reverse_fill_mode:
            effective = max(1, int(target_num or 1))
            with QSignalBlocker(self.target_spin):
                self.target_spin.setValue(effective)
            self.target_spin.setEnabled(False)
            self.target_card.setContent("由 Excel 有效样本数自动决定")
            self.reliability_card.setVisible(False)
        else:
            self.target_spin.setEnabled(True)
            self.target_card.setContent("设置本次要提交的问卷数量")
            self.reliability_card.setVisible(True)

    def _on_threads_changed(self, value: int) -> None:
        threads_val = int(value)
        self.dashboard.workbench_state.update_settings(
            threads=threads_val,
            reverse_fill_threads=threads_val,
        )

    def _on_interval_changed(self, _time: QTime) -> None:
        low = self.interval_start_picker.getDurationSeconds()
        high = self.interval_end_picker.getDurationSeconds()
        if high < low:
            high = low
            with QSignalBlocker(self.interval_end_picker):
                self.interval_end_picker.setDurationSeconds(high)
        self.dashboard.workbench_state.update_settings(submit_interval=(low, high))

    def _on_duration_changed(self, _time: QTime) -> None:
        low = self.duration_start_picker.getDurationSeconds()
        high = self.duration_end_picker.getDurationSeconds()
        if high < low:
            high = low
            with QSignalBlocker(self.duration_end_picker):
                self.duration_end_picker.setDurationSeconds(high)
        self.dashboard.workbench_state.update_settings(answer_duration=(low, high))

    def _on_answer_datetime_changed(self, window: tuple[str, str]) -> None:
        self.dashboard.workbench_state.update_settings(answer_datetime_window=tuple(window))

    def _on_ua_switch_changed(self, checked: bool) -> None:
        state = self.dashboard.workbench_state
        if state.weixin_only:
            state.update_settings(weixin_random_ua_enabled=checked)
        else:
            state.update_settings(random_ua_enabled=checked)

    def _on_ua_ratio_changed(self, ratios: dict[str, int]) -> None:
        state = self.dashboard.workbench_state
        if state.weixin_only:
            state.update_settings(weixin_random_ua_ratios=ratios)
        else:
            state.update_settings(random_ua_ratios=ratios)

    def _on_reliability_toggled(self, checked: bool) -> None:
        set_widget_enabled_with_opacity(self.reliability_container, bool(checked))
        self.dashboard.workbench_state.update_settings(reliability_mode_enabled=bool(checked))

    def _current_alpha_value(self) -> float:
        try:
            val = float(self.alpha_edit.text().strip() or "0.85")
        except ValueError:
            val = 0.85
        return max(0.50, min(0.99, val))

    def _on_alpha_finished(self) -> None:
        alpha = self._current_alpha_value()
        self.alpha_edit.setText(f"{alpha:.2f}")
        self.dashboard.workbench_state.update_settings(psycho_target_alpha=alpha)

    def set_proxy_source(
        self,
        source: str,
        custom_api_url: str | None = None,
        *,
        emit_state: bool = True,
        show_tip: bool = True,
    ) -> str:
        _ = show_tip
        normalized = normalize_proxy_source(source)
        index = self.random_ip_card.proxyCombo.findData(normalized)
        if index < 0:
            index = self.random_ip_card.proxyCombo.findData("default")
            normalized = "default"
        with QSignalBlocker(self.random_ip_card.proxyCombo):
            self.random_ip_card.proxyCombo.setCurrentIndex(index)
        if custom_api_url is not None:
            with QSignalBlocker(self.random_ip_card.customApiEdit):
                self.random_ip_card.customApiEdit.setText(str(custom_api_url or ""))
        self.random_ip_card._on_source_changed()
        if emit_state:
            self.dashboard.workbench_state.update_settings(
                proxy_source=normalized,
                custom_proxy_api=self.random_ip_card.customApiEdit.text().strip(),
                proxy_area_code=self.random_ip_card.get_area_code(),
            )
        return normalized

    def apply_config(self, cfg: Any) -> None:
        apply_config_to_panel(self, cfg)

    def _on_draft_config_changed(self, cfg: RuntimeConfig, changed_fields: frozenset[str]) -> None:
        if changed_fields & {
            "allow_weixin",
            "survey_provider",
            "random_ua_enabled",
            "random_ua_ratios",
            "weixin_random_ua_enabled",
            "weixin_random_ua_ratios",
        }:
            apply_user_agent_config(self, cfg)

    def get_reliability_mode_enabled(self) -> bool:
        return bool(self.reliability_switch.isChecked())
