from __future__ import annotations

import logging
import os
from typing import Any, cast

from PySide6.QtWidgets import QFileDialog, QWidget
from qfluentwidgets import (
    FluentIcon,
    MessageBox,
    PrimaryPushSettingCard,
    PushSettingCard,
    ScrollArea,
    SettingCardGroup,
)

from software.app.ai_settings_adapter import PythonAiSettingsAdapter
from software.app.config import (
    AUTO_SAVE_LOG_RETENTION_COUNT_SETTING_KEY,
    AUTO_SAVE_LOG_RETENTION_OPTIONS,
    AUTO_SAVE_LOGS_SETTING_KEY,
    CONFIG_DIRECTORY_SETTING_KEY,
    DEFAULT_AUTO_SAVE_LOG_RETENTION_COUNT,
    DEFAULT_AUTO_SAVE_LOGS,
    app_settings,
    get_bool_from_qsettings,
    get_int_from_qsettings,
)
from software.app.path_utils import normalize_filesystem_path
from software.app.preferences_adapter import QSettingsPreferences
from software.app.user_paths import get_default_user_config_directory
from software.application.ports import AiSettingsPort
from software.application.preferences import PreferencesService
from software.logging.action_logger import bind_logged_action, log_action
from software.ui.helpers.layout_helpers import setup_centered_scroll_page
from software.ui.helpers.message_bar import show_message_bar
from software.ui.pages.settings.definitions import (
    BEHAVIOR_SWITCHES,
    SHORTCUT_STEPS,
    SHORTCUT_SWITCH,
    UPDATE_SWITCHES,
    SwitchCardDefinition,
)
from software.ui.widgets.setting_cards import (
    ExpandComboSwitchSettingCard,
    ShortcutSettingCard,
    SwitchSettingCard,
)

_ALL_SWITCHES = (*BEHAVIOR_SWITCHES, SHORTCUT_SWITCH, *UPDATE_SWITCHES)


class SettingsPage(ScrollArea):
    def __init__(
        self,
        parent=None,
        *,
        ai_settings: AiSettingsPort | None = None,
        preferences: PreferencesService | None = None,
    ):
        super().__init__(parent)
        self._preferences = (
            preferences
            if preferences is not None
            else PreferencesService(QSettingsPreferences(app_settings()))
        )
        self._ai_settings = ai_settings if ai_settings is not None else PythonAiSettingsAdapter()
        self._defaults: dict[str, Any] = {
            **{d.setting_key: d.default for d in _ALL_SWITCHES},
            AUTO_SAVE_LOGS_SETTING_KEY: DEFAULT_AUTO_SAVE_LOGS,
            AUTO_SAVE_LOG_RETENTION_COUNT_SETTING_KEY: DEFAULT_AUTO_SAVE_LOG_RETENTION_COUNT,
            CONFIG_DIRECTORY_SETTING_KEY: get_default_user_config_directory(),
        }
        self._build_ui()

    def _build_ui(self):
        self.view, container, layout = setup_centered_scroll_page(self, spacing=18)

        self.behavior_group = self._build_switch_group("行为设置", BEHAVIOR_SWITCHES, container)
        self._build_auto_save_logs_card()
        self.behavior_group.addSettingCard(self.auto_save_logs_card)
        layout.addWidget(self.behavior_group)

        self.shortcut_group = SettingCardGroup("快捷键设置", container)
        shortcut = SHORTCUT_SWITCH
        self.shortcuts_card = ShortcutSettingCard(
            shortcut.icon, shortcut.title, shortcut.content, SHORTCUT_STEPS, self.shortcut_group
        )
        self.shortcuts_card.setChecked(
            self._read_bool_setting(shortcut.setting_key, shortcut.default)
        )
        self.shortcut_group.addSettingCard(self.shortcuts_card)
        layout.addWidget(self.shortcut_group)

        self.update_group = self._build_switch_group("软件更新", UPDATE_SWITCHES, container)
        layout.addWidget(self.update_group)

        self.tools_group = SettingCardGroup("系统工具", container)
        self.reset_ui_card = PrimaryPushSettingCard(
            "恢复默认", FluentIcon.BROOM, "恢复默认设置", "恢复所有设置项的默认值", self.tools_group
        )
        self.config_directory_card = PushSettingCard(
            "选择目录", FluentIcon.FOLDER, "配置文件目录", "", self.tools_group
        )
        self._set_config_directory_content(self._current_config_directory())
        for card in (self.reset_ui_card, self.config_directory_card):
            self.tools_group.addSettingCard(card)
        layout.addWidget(self.tools_group)
        layout.addStretch(1)
        self._bind_actions()

    def _build_switch_group(
        self, title: str, definitions: tuple[SwitchCardDefinition, ...], parent: QWidget
    ) -> SettingCardGroup:
        group = SettingCardGroup(title, parent)
        for d in definitions:
            card = SwitchSettingCard(d.icon, d.title, d.content, group)
            card.setChecked(self._read_bool_setting(d.setting_key, d.default))
            setattr(self, d.attr_name, card)
            group.addSettingCard(card)
        return group

    def _build_auto_save_logs_card(self) -> None:
        self.auto_save_logs_card = ExpandComboSwitchSettingCard(
            FluentIcon.DOCUMENT,
            "自动保存日志",
            "关闭程序后自动保留本次运行日志，并只留下最近几份历史记录",
            "保留最近日志文件数：",
            combo_min_width=140,
            combo_suffix="份",
            parent=self.behavior_group,
        )
        self.auto_save_logs_card.setChecked(
            self._read_bool_setting(AUTO_SAVE_LOGS_SETTING_KEY, DEFAULT_AUTO_SAVE_LOGS)
        )
        self.auto_save_logs_combo = self.auto_save_logs_card.comboBox
        for count in AUTO_SAVE_LOG_RETENTION_OPTIONS:
            self.auto_save_logs_combo.addItem(str(count), userData=int(count))
        keep_count = get_int_from_qsettings(
            self._preferences.get(AUTO_SAVE_LOG_RETENTION_COUNT_SETTING_KEY),
            DEFAULT_AUTO_SAVE_LOG_RETENTION_COUNT,
            minimum=1,
            maximum=max(AUTO_SAVE_LOG_RETENTION_OPTIONS),
        )
        self._set_auto_save_retention_index(keep_count)
        self.auto_save_logs_card.setContentEnabled(self.auto_save_logs_card.isChecked())

    def _bind_config_action(self, signal: Any, handler: Any, event: str, target: str, **kwargs):
        bind_logged_action(
            signal, handler, scope="CONFIG", event=event, target=target, page="settings", **kwargs
        )

    def _bind_actions(self) -> None:
        def bool_payload(checked):
            return {"enabled": bool(checked)}

        for d in _ALL_SWITCHES:
            card = cast(SwitchSettingCard | ShortcutSettingCard, getattr(self, d.attr_name))
            self._bind_config_action(
                card.switchButton.checkedChanged,
                lambda checked, definition=d: self._persist_bool_setting(
                    definition.setting_key, checked, definition.event, definition.target
                ),
                d.event,
                d.target,
                payload_factory=bool_payload,
            )
        self._bind_config_action(
            self.auto_save_logs_card.switchButton.checkedChanged,
            self._on_auto_save_logs_toggled,
            "toggle_auto_save_logs",
            "auto_save_logs_switch",
            payload_factory=bool_payload,
        )
        self._bind_config_action(
            self.auto_save_logs_combo.currentIndexChanged,
            self._on_auto_save_log_retention_changed,
            "change_auto_save_log_retention",
            "auto_save_log_retention_combo",
            payload_factory=lambda _i: {"keep_count": self.auto_save_logs_combo.currentData()},
            forward_signal_args=False,
        )
        self._bind_config_action(
            self.reset_ui_card.clicked,
            self._on_reset_ui_settings,
            "reset_ui_settings",
            "reset_ui_card",
            forward_signal_args=False,
        )
        self._bind_config_action(
            self.config_directory_card.clicked,
            self._on_config_directory_clicked,
            "change_config_directory",
            "config_directory_card",
            payload_factory=lambda: {"path": self._current_config_directory()},
            forward_signal_args=False,
        )

    def _log_config(self, event: str, target: str, **kwargs: Any) -> None:
        log_action("CONFIG", event, target, "settings", **kwargs)

    def _window_parent(self):
        return self.window() or self

    def _show_bar(self, message: str, level: str, duration: int) -> None:
        show_message_bar(
            parent=self._window_parent(), title="", message=message, level=level, duration=duration
        )

    def _read_bool_setting(self, key: str, default: bool) -> bool:
        return get_bool_from_qsettings(self._preferences.get(key), default)

    def _current_config_directory(self) -> str:
        configured = str(self._preferences.get(CONFIG_DIRECTORY_SETTING_KEY) or "").strip()
        return (
            normalize_filesystem_path(os.path.expanduser(configured))
            if configured
            else get_default_user_config_directory()
        )

    def _set_config_directory_content(self, directory: str) -> None:
        normalized = normalize_filesystem_path(directory)
        self.config_directory_card.setContent(normalized)
        self.config_directory_card.contentLabel.setToolTip(normalized)

    def _set_switch_state(self, card, checked: bool) -> None:
        if (button := getattr(card, "switchButton", None)) is not None:
            button.blockSignals(True)
            card.setChecked(bool(checked))
            button.blockSignals(False)

    def _set_auto_save_retention_index(self, keep_count: int) -> None:
        index = self.auto_save_logs_combo.findData(int(keep_count))
        if index < 0:
            index = self.auto_save_logs_combo.findData(DEFAULT_AUTO_SAVE_LOG_RETENTION_COUNT)
        if index >= 0:
            self.auto_save_logs_combo.blockSignals(True)
            self.auto_save_logs_combo.setCurrentIndex(index)
            self.auto_save_logs_combo.blockSignals(False)

    def _persist_bool_setting(
        self, key: str, checked: bool, event: str, target: str, *, persist: bool = True
    ) -> None:
        if persist:
            self._preferences.set(key, checked)
        self._log_config(
            event, target, result="changed", payload={"enabled": bool(checked), "persist": persist}
        )

    def _apply_auto_save_log_retention_count(self, keep_count: int, persist: bool = True) -> None:
        normalized = int(keep_count)
        if persist:
            self._preferences.set(AUTO_SAVE_LOG_RETENTION_COUNT_SETTING_KEY, normalized)
        self._log_config(
            "change_auto_save_log_retention",
            "auto_save_log_retention_combo",
            result="changed",
            payload={"keep_count": normalized, "persist": persist},
        )

    def _apply_config_directory_state(self, directory: str, persist: bool = True) -> str:
        normalized = normalize_filesystem_path(directory)
        try:
            os.makedirs(normalized, exist_ok=True)
        except OSError as exc:
            self._log_config(
                "change_config_directory",
                "config_directory_card",
                result="failed",
                level=logging.ERROR,
                detail=exc,
                payload={"path": normalized, "persist": persist},
            )
            raise RuntimeError(f"无法创建配置文件目录：{exc}") from exc
        if persist:
            self._preferences.set(CONFIG_DIRECTORY_SETTING_KEY, normalized)
        self._set_config_directory_content(normalized)
        self._log_config(
            "change_config_directory",
            "config_directory_card",
            result="changed",
            payload={"path": normalized, "persist": persist},
        )
        return normalized

    def _on_auto_save_logs_toggled(self, checked: bool, *, persist: bool = True) -> None:
        self._persist_bool_setting(
            AUTO_SAVE_LOGS_SETTING_KEY,
            checked,
            "toggle_auto_save_logs",
            "auto_save_logs_switch",
            persist=persist,
        )
        self.auto_save_logs_card.setContentEnabled(bool(checked))

    def _on_auto_save_log_retention_changed(self) -> None:
        keep_count = self.auto_save_logs_combo.currentData()
        self._apply_auto_save_log_retention_count(
            int(DEFAULT_AUTO_SAVE_LOG_RETENTION_COUNT if keep_count is None else keep_count)
        )

    def _on_config_directory_clicked(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self._window_parent(), "选择配置文件目录", self._current_config_directory()
        )
        if not selected:
            self._log_config("change_config_directory", "config_directory_card", result="cancelled")
            return
        try:
            normalized = self._apply_config_directory_state(selected)
        except RuntimeError as exc:
            self._show_bar(str(exc), "error", 3500)
            return
        self._show_bar(f"配置文件目录已更新：{normalized}", "success", 2500)

    def _reset_all_settings(self) -> None:
        self._preferences.reset()
        self._ai_settings.reset_settings()
        for d in _ALL_SWITCHES:
            default_value = self._defaults[d.setting_key]
            self._set_switch_state(getattr(self, d.attr_name), default_value)
            self._persist_bool_setting(
                d.setting_key, default_value, d.event, d.target, persist=False
            )

        auto_save = self._defaults[AUTO_SAVE_LOGS_SETTING_KEY]
        retention = self._defaults[AUTO_SAVE_LOG_RETENTION_COUNT_SETTING_KEY]
        config_dir = self._defaults[CONFIG_DIRECTORY_SETTING_KEY]
        self._set_switch_state(self.auto_save_logs_card, auto_save)
        self._set_auto_save_retention_index(retention)
        self._set_config_directory_content(config_dir)
        self._on_auto_save_logs_toggled(auto_save, persist=False)
        self._apply_auto_save_log_retention_count(retention, persist=False)
        self._apply_config_directory_state(config_dir, persist=False)

    def _on_reset_ui_settings(self) -> None:
        box = MessageBox(
            "恢复默认设置",
            "确定要恢复默认设置吗？\n这将还原所有设置项到初始状态。",
            self._window_parent(),
        )
        box.yesButton.setText("恢复")
        box.cancelButton.setText("取消")
        if not box.exec():
            self._log_config("reset_ui_settings", "reset_ui_card", result="cancelled")
            return
        self._log_config("reset_ui_settings", "reset_ui_card", result="confirmed")
        self._reset_all_settings()
        self._show_bar("已恢复默认设置", "success", 2000)
        self._log_config("reset_ui_settings", "reset_ui_card", result="success")
