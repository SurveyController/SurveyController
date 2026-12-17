from __future__ import annotations

from concurrent.futures import Future
from typing import TYPE_CHECKING, cast

from PySide6.QtCore import QSignalBlocker, QTime, QUrl, Signal
from PySide6.QtWidgets import QLineEdit, QWidget
from surveycore.core.psychometrics.psychometric import normalize_target_alpha

from software.core.config.schema import DEFAULT_TARGET_ALPHA, RuntimeConfig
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
        PrimaryPushButton,
        PushButton,
        SettingCard,
        SubtitleLabel,
        SwitchButton,
        TransparentToolButton,
    )

    from software.ui.controller.presentation import RuntimeViewDict
    from software.ui.pages.workbench.dashboard.page import DashboardPage
    from software.ui.pages.workbench.runtime_panel.datetime_window_card import (
        AnswerDateTimeWindowSettingCard,
    )
    from software.ui.pages.workbench.runtime_panel.duration_cards import DurationTimePicker
    from software.ui.pages.workbench.runtime_panel.random_ip_card import RandomIPSettingCard
    from software.ui.pages.workbench.runtime_panel.scheduled_ai_review_card import (
        ScheduledAIReviewSettingCard,
    )
    from software.ui.shell.main_window import MainWindow
    from software.ui.widgets.no_wheel import NoWheelSpinBox
    from software.ui.widgets.ratio_slider import RatioSlider
    from software.ui.widgets.setting_cards import SliderSettingCard


_UA_SYNC_FIELDS = frozenset(
    {
        "allow_weixin",
        "survey_provider",
        "random_ua_enabled",
        "random_ua_ratios",
        "weixin_random_ua_enabled",
        "weixin_random_ua_ratios",
    }
)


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
    quality_group: QWidget
    ua_card: ExpandGroupSettingCard
    ua_switch: SwitchButton
    ua_container: QWidget
    ua_ratio_slider: RatioSlider
    reliability_card: ExpandGroupSettingCard
    reliability_switch: SwitchButton
    reliability_container: QWidget
    alpha_edit: QLineEdit
    ai_section_container: QWidget
    ai_section: RuntimeAISection
    save_cfg_btn: PushButton
    start_btn: PrimaryPushButton

    def __init__(self, dashboard: DashboardPage, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.dashboard = dashboard
        self._reverse_fill_mode = False
        self._scheduled_mode = False
        self._proxy_pending = False
        self._proxy_loading = False
        self._proxy_disabling = False
        apply_transparent_surface(self)
        build_run_setup_ui(self)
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

    def _bind_events(self) -> None:
        state = self.dashboard.workbench_state
        self.back_btn.clicked.connect(self.backRequested.emit)
        self.save_cfg_btn.clicked.connect(self.saveConfigRequested.emit)
        self.start_btn.clicked.connect(self.startRequested.emit)

        self.random_ip_card.paid.redeemButton.clicked.connect(self._on_get_quota_clicked)
        self.random_ip_switch.checkedChanged.connect(self._on_random_ip_toggled)
        self.random_ip_card.sourceChanged.connect(self._on_proxy_source_changed)
        self.random_ip_card.provinceCombo.currentIndexChanged.connect(self._on_area_changed)
        self.random_ip_card.cityCombo.currentIndexChanged.connect(self._on_area_changed)
        self.random_ip_card.customApiEdit.textChanged.connect(self._refresh_proxy_status)
        self.random_ip_card.addressChanged.connect(
            lambda address: state.update_settings(custom_proxy_api=address)
        )

        self.target_spin.valueChanged.connect(lambda v: state.update_settings(target=int(v)))
        self.thread_card.slider.valueChanged.connect(
            lambda v: state.update_settings(threads=int(v), reverse_fill_threads=int(v))
        )
        self.interval_start_picker.timeChanged.connect(self._on_interval_changed)
        self.interval_end_picker.timeChanged.connect(self._on_interval_changed)
        self.duration_start_picker.timeChanged.connect(self._on_duration_changed)
        self.duration_end_picker.timeChanged.connect(self._on_duration_changed)
        self.scheduled_ai_review_card.modeChanged.connect(
            lambda m: state.update_settings(
                scheduled_ai_review_enabled=(m == "ai"),
                scheduled_wait_manual_completion=(m != "ai"),
            )
        )
        self.answer_datetime_card.datetimeWindowChanged.connect(
            lambda w: state.update_settings(answer_datetime_window=tuple(w))
        )
        self.ua_switch.checkedChanged.connect(self._on_ua_switch_changed)
        self.ua_ratio_slider.valueChanged.connect(self._on_ua_ratio_changed)
        self.reliability_switch.checkedChanged.connect(self._on_reliability_toggled)
        self.alpha_edit.editingFinished.connect(self._on_alpha_finished)
        self.ai_section.configurationChanged.connect(lambda c: state.update_settings(**c))
        self.scheduled_ai_review_card.configurationChanged.connect(
            lambda c: state.update_settings(**c)
        )

    def set_survey_summary(self, title: str, question_count: int) -> None:
        _ = title
        count = max(0, int(question_count or 0))
        self.summary_label.setText(
            f"定时抢填模式，已配置 {count} 条预填规则" if self._scheduled_mode else f"共 {count} 题"
        )

    def _refresh_conditional_sections(self) -> None:
        refresh_conditional_sections(self)

    def apply_runtime_snapshot(self, snapshot: RuntimeViewDict) -> None:
        data = snapshot or {}
        settings = dict(data.get("settings") or {})
        random_ip = data.get("random_ip") or {}
        self._proxy_loading = bool(random_ip.get("loading"))
        if "random_ip_enabled" in settings:
            enabled = bool(settings["random_ip_enabled"])
            if not enabled:
                self._proxy_disabling = False
            elif (
                not (self._proxy_loading or self._proxy_disabling)
                and self.random_ip_card.modeSelector.currentRouteKey()
            ):
                self._proxy_pending = False
            visible = (enabled and not self._proxy_disabling) or self._proxy_pending
            if visible != self.random_ip_switch.isChecked():
                with QSignalBlocker(self.random_ip_switch):
                    self.random_ip_switch.setChecked(visible)
                self.random_ip_card._sync_ip_enabled(visible)
        running = bool(data.get("running") or data.get("initialization", {}).get("active"))
        self.thread_card.setEnabled(not running)
        self._refresh_quota_subtitle()
        self._refresh_proxy_status()
        self.random_ip_card.setLoading(
            self._proxy_loading or self._proxy_disabling,
            str(random_ip.get("loading_message") or ""),
        )
        self._refresh_conditional_sections()

    def reset_proxy_setup(self) -> None:
        self._proxy_pending = False
        self._proxy_disabling = False
        self._refresh_proxy_status()

    def _refresh_proxy_status(self) -> None:
        card = self.random_ip_card
        mode = card.modeSelector.currentRouteKey()
        label = "开"
        ready = not (self._proxy_loading or self._proxy_disabling or self._proxy_pending)
        if self.random_ip_switch.isChecked():
            if not mode:
                label, ready = "待选择", False
            elif self._proxy_pending or (
                mode == "paid" and (card.paid.needs_account or card.paid.exhausted)
            ):
                label, ready = "待启用", False
            elif mode == "custom":
                address = QUrl(card.proxy_address())
                if (
                    not address.isValid()
                    or address.scheme() not in ("https", "http")
                    or not address.host()
                ):
                    label, ready = "待填写", False
        self.random_ip_switch.setOnText(label)
        self.start_btn.setEnabled(ready)

    def render_runtime_snapshot(self, snapshot: RuntimeViewDict) -> None:
        self.apply_runtime_snapshot(snapshot)

    def _refresh_quota_subtitle(self) -> None:
        refresh_quota_subtitle(self)

    def _on_get_quota_clicked(self) -> None:
        window = cast("MainWindow", self.window())
        result = window._open_quota_redeem_dialog_async(redeem_only=True)
        result.add_done_callback(self._on_redeem_done)

    def _on_redeem_done(self, result: Future[bool]) -> None:
        self._refresh_quota_subtitle()
        self._refresh_proxy_status()
        if (
            self._proxy_pending
            and self.random_ip_card.modeSelector.currentRouteKey() == "paid"
            and not result.cancelled()
            and not result.exception()
            and result.result()
        ):
            self._request_random_ip(True)

    def _on_random_ip_toggled(self, checked: bool) -> None:
        self._proxy_pending = checked
        if checked:
            self.random_ip_card.begin_selection()
            self._refresh_proxy_status()
            return
        self.random_ip_card._sync_ip_enabled(False)
        self._request_random_ip(False)

    def _request_random_ip(self, enabled: bool) -> None:
        controller = self.dashboard.controller
        if not enabled and not controller.get_runtime_snapshot().get("settings", {}).get(
            "random_ip_enabled"
        ):
            self._refresh_proxy_status()
            return
        self._proxy_disabling = not enabled
        if not controller.request_toggle_random_ip(enabled):
            self._proxy_disabling = False
        self.apply_runtime_snapshot(controller.get_runtime_snapshot())

    def _on_proxy_source_changed(self) -> None:
        source = self.random_ip_card._get_selected_source()
        state = self.dashboard.workbench_state
        previous_source = state.proxy_source
        state.update_settings(
            proxy_source=source,
            proxy_area_code=self.random_ip_card.get_area_code(),
            custom_proxy_api=self.random_ip_card.proxy_address(),
        )
        if not self.random_ip_switch.isChecked():
            return
        if not self._proxy_pending and (
            source == PROXY_SOURCE_CUSTOM or previous_source != PROXY_SOURCE_CUSTOM
        ):
            self._refresh_proxy_status()
            return
        self._proxy_pending = True
        self._refresh_proxy_status()
        if source != PROXY_SOURCE_CUSTOM and self.random_ip_card.paid.needs_account:
            self._request_random_ip(False)
            return
        self._request_random_ip(True)

    def _on_area_changed(self) -> None:
        self.dashboard.workbench_state.update_settings(
            proxy_area_code=self.random_ip_card.get_area_code()
        )

    def set_scheduled_mode(self, enabled: bool) -> None:
        self._scheduled_mode = bool(enabled)
        sched = self._scheduled_mode
        if sched:
            self._reverse_fill_mode = False
        for w in (self.target_card, self.thread_card, self.interval_row_widget, self.quality_group):
            w.setVisible(not sched)
        self.scheduled_ai_review_card.setVisible(sched)
        self.timing_card.card.setContent(
            "配置单份问卷的作答时长（可设为 0 秒立即提交）"
            if sched
            else "配置提交间隔与单份问卷作答时长"
        )
        self.back_btn.setToolTip("返回修改定时预填规则" if sched else "返回修改题目配置")
        self.start_btn.setText("开始定时等待并自动提交" if sched else "开始执行")
        if sched:
            self.timing_card.setExpand(True)
            self.scheduled_ai_review_card.apply_config(self.dashboard.workbench_state.snapshot())
            self.answer_datetime_card.setVisible(False)
            self.ai_section_container.setVisible(False)
        else:
            self._refresh_conditional_sections()

    def set_reverse_fill_mode(self, enabled: bool, target_num: int = 0) -> None:
        if self._scheduled_mode:
            self._reverse_fill_mode = False
            return
        self._reverse_fill_mode = bool(enabled)
        if self._reverse_fill_mode:
            with QSignalBlocker(self.target_spin):
                self.target_spin.setValue(max(1, int(target_num or 1)))
        self.target_spin.setEnabled(not self._reverse_fill_mode)
        self.target_card.setContent(
            "由 Excel 有效样本数自动决定" if self._reverse_fill_mode else "设置本次要提交的问卷数量"
        )
        self.reliability_card.setVisible(not self._reverse_fill_mode)

    def _sync_duration_range(
        self, start_picker: DurationTimePicker, end_picker: DurationTimePicker, field: str
    ) -> None:
        low, high = start_picker.getDurationSeconds(), end_picker.getDurationSeconds()
        if high < low:
            high = low
            with QSignalBlocker(end_picker):
                end_picker.setDurationSeconds(high)
        self.dashboard.workbench_state.update_settings(**{field: (low, high)})

    def _on_interval_changed(self, _time: QTime) -> None:
        self._sync_duration_range(
            self.interval_start_picker, self.interval_end_picker, "submit_interval"
        )

    def _on_duration_changed(self, _time: QTime) -> None:
        self._sync_duration_range(
            self.duration_start_picker, self.duration_end_picker, "answer_duration"
        )

    def _on_ua_switch_changed(self, checked: bool) -> None:
        state = self.dashboard.workbench_state
        key = "weixin_random_ua_enabled" if state.weixin_only else "random_ua_enabled"
        state.update_settings(**{key: checked})

    def _on_ua_ratio_changed(self, ratios: dict[str, int]) -> None:
        state = self.dashboard.workbench_state
        key = "weixin_random_ua_ratios" if state.weixin_only else "random_ua_ratios"
        state.update_settings(**{key: ratios})

    def _on_reliability_toggled(self, checked: bool) -> None:
        set_widget_enabled_with_opacity(self.reliability_container, bool(checked))
        self.dashboard.workbench_state.update_settings(reliability_mode_enabled=bool(checked))

    def _on_alpha_finished(self) -> None:
        alpha = normalize_target_alpha(self.alpha_edit.text(), default=DEFAULT_TARGET_ALPHA)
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
        self.random_ip_card.set_source(normalized, custom_api_url)
        if emit_state:
            self.dashboard.workbench_state.update_settings(
                proxy_source=normalized,
                custom_proxy_api=self.random_ip_card.proxy_address(),
                proxy_area_code=self.random_ip_card.get_area_code(),
            )
        return normalized

    def apply_config(self, cfg: RuntimeConfig) -> None:
        apply_config_to_panel(self, cfg)

    def _on_draft_config_changed(self, cfg: RuntimeConfig, changed_fields: frozenset[str]) -> None:
        if changed_fields & _UA_SYNC_FIELDS:
            apply_user_agent_config(self, cfg)

    def get_reliability_mode_enabled(self) -> bool:
        return bool(self.reliability_switch.isChecked())
