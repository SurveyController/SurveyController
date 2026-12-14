from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtGui import QColor
from qfluentwidgets import themeColor

from software.core.config.schema import RuntimeConfig
from software.core.engine.constants import HTTP_MAX_THREADS
from software.core.questions.text_values import has_ai_fill_entries
from software.network.proxy.policy.source import normalize_proxy_source
from software.providers.common import detect_survey_provider
from software.ui.helpers.proxy_access import (
    format_quota_value,
    has_authenticated_session,
    has_unknown_local_quota,
    is_quota_exhausted,
)
from software.ui.pages.workbench.shared.layout_helpers import block_signals
from software.ui.widgets.setting_cards import set_widget_enabled_with_opacity

if TYPE_CHECKING:
    from software.ui.pages.workbench.dashboard.page import DashboardPage
    from software.ui.pages.workbench.dashboard.run_setup_panel import DashboardRunSetupPanel
    from software.ui.pages.workbench.runtime_panel.duration_cards import DurationTimePicker


def detect_current_provider(dashboard: DashboardPage) -> str:
    url_edit = getattr(dashboard, "url_edit", None)
    if (
        url_edit is not None
        and hasattr(url_edit, "text")
        and (url_text := str(url_edit.text() or "").strip())
    ):
        return str(detect_survey_provider(url_text) or "")
    controller = getattr(dashboard, "controller", None)
    if controller is not None and hasattr(controller, "get_survey_snapshot"):
        return str(controller.get_survey_snapshot().get("survey_provider") or "").strip()
    return ""


def dashboard_has_ai_fill_entries(dashboard: DashboardPage) -> bool:
    state = getattr(dashboard, "workbench_state", None)
    return (
        has_ai_fill_entries(state.get_entries() or ())
        if state is not None and hasattr(state, "get_entries")
        else False
    )


def refresh_conditional_sections(panel: DashboardRunSetupPanel) -> None:
    if bool(getattr(panel, "_scheduled_mode", False)):
        panel.answer_datetime_card.setVisible(False)
        panel.ai_section_container.setVisible(False)
        return
    provider = detect_current_provider(panel.dashboard)
    panel.answer_datetime_card.setVisible(panel.answer_datetime_card.set_provider(provider))
    panel.ai_section_container.setVisible(dashboard_has_ai_fill_entries(panel.dashboard))


def set_duration_range(
    start_picker: DurationTimePicker, end_picker: DurationTimePicker, value: tuple[int, int]
) -> None:
    low = max(0, int(value[0] if len(value) else 0))
    high = max(low, int(value[1] if len(value) > 1 else low))
    with block_signals(start_picker, end_picker):
        start_picker.setDurationSeconds(low)
        end_picker.setDurationSeconds(high)


def _set_inactive_quota_display(panel: DashboardRunSetupPanel, text: str) -> None:
    panel.quota_ratio_label.setText(text)
    panel.quota_progress_bar.setPaused(True)
    panel.quota_progress_bar.setError(False)
    panel.quota_progress_bar.setValue(0)


def refresh_quota_subtitle(panel: DashboardRunSetupPanel) -> None:
    quota_reader = getattr(panel.dashboard.controller, "get_random_ip_quota_snapshot", None)
    snapshot = quota_reader() if callable(quota_reader) else {}
    count, limit = snapshot.get("used_quota"), snapshot.get("total_quota")
    authenticated = bool(snapshot.get("authenticated")) and has_authenticated_session()
    if count is None or limit is None or not authenticated:
        _set_inactive_quota_display(panel, "--/--")
        return
    if has_unknown_local_quota(snapshot):
        _set_inactive_quota_display(panel, "待校验")
        return

    used, total = max(0.0, float(count or 0.0)), max(0.0, float(limit or 0.0))
    rem_snap = max(0.0, float(snapshot.get("remaining_quota") or 0.0))
    remaining = min(total, rem_snap) if total > 0 else rem_snap
    exhausted = is_quota_exhausted(
        {
            "authenticated": authenticated,
            "user_id": int(snapshot.get("user_id") or 0),
            "used_quota": used,
            "total_quota": total,
            "remaining_quota": remaining,
        }
    )
    percent = 0 if total <= 0 else max(0, min(round((remaining / total) * 100), 100))
    panel.quota_ratio_label.setText(
        f"{format_quota_value(remaining)} / {format_quota_value(total)}（{percent}%）"
    )
    bar = panel.quota_progress_bar
    bar.setValue(percent)
    bar.setPaused(False)
    if exhausted or percent <= 5:
        bar.setCustomBarColor(QColor("#C42B1C"), QColor("#FF99A4"))
        bar.setError(True)
    elif percent <= 20:
        bar.setCustomBarColor(QColor("#C77900"), QColor("#FFB347"))
        bar.setError(False)
    else:
        accent = themeColor()
        bar.setCustomBarColor(accent, accent)
        bar.setError(False)


def apply_user_agent_config(panel: DashboardRunSetupPanel, cfg: RuntimeConfig) -> None:
    enabled = cfg.weixin_random_ua_enabled if cfg.weixin_only else cfg.random_ua_enabled
    ratios = cfg.weixin_random_ua_ratios if cfg.weixin_only else cfg.random_ua_ratios
    with block_signals(panel.ua_switch, panel.ua_ratio_slider):
        panel.ua_switch.setChecked(enabled)
        panel.ua_ratio_slider.setValues(dict(ratios or {"wechat": 33, "mobile": 33, "pc": 34}))
    set_widget_enabled_with_opacity(panel.ua_container, enabled)


def apply_config_to_panel(panel: DashboardRunSetupPanel, cfg: RuntimeConfig) -> None:
    with block_signals(
        panel.target_spin,
        panel.thread_card.slider,
        panel.random_ip_switch,
        panel.reliability_switch,
        panel.alpha_edit,
        panel.answer_datetime_card,
    ):
        panel.target_spin.setValue(max(1, int(cfg.target or 1)))
        panel.thread_card.slider.setValue(max(1, min(HTTP_MAX_THREADS, int(cfg.threads or 1))))
        panel.random_ip_switch.setChecked(bool(cfg.random_ip_enabled))
        panel.reliability_switch.setChecked(bool(cfg.reliability_mode_enabled))
        panel.alpha_edit.setText(f"{float(cfg.psycho_target_alpha or 0.85):.2f}")
        panel.answer_datetime_card.setDateTimeWindow(tuple(cfg.answer_datetime_window or ("", "")))

    panel.random_ip_card._sync_ip_enabled(bool(cfg.random_ip_enabled))
    apply_user_agent_config(panel, cfg)
    set_widget_enabled_with_opacity(
        panel.reliability_container, panel.reliability_switch.isChecked()
    )
    set_duration_range(panel.interval_start_picker, panel.interval_end_picker, cfg.submit_interval)
    set_duration_range(panel.duration_start_picker, panel.duration_end_picker, cfg.answer_duration)
    if hasattr(panel, "scheduled_ai_review_card"):
        panel.scheduled_ai_review_card.apply_config(cfg)
    source = normalize_proxy_source(str(cfg.proxy_source or "default"))
    with block_signals(panel.random_ip_card.provinceCombo, panel.random_ip_card.cityCombo):
        panel.set_proxy_source(source, custom_api_url=cfg.custom_proxy_api, emit_state=False)
        panel.random_ip_card.set_area_code(cfg.proxy_area_code)
    panel._on_area_changed()
    panel.ai_section.apply_config(cfg)
    refresh_quota_subtitle(panel)
    refresh_conditional_sections(panel)
