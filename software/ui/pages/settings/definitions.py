from __future__ import annotations

from typing import NamedTuple

from qfluentwidgets import FluentIcon
from qfluentwidgets.common.icon import FluentIconBase

from software.app.config import (
    TASK_RESULT_SYSTEM_NOTIFICATION_SETTING_KEY,
)


class SwitchCardDefinition(NamedTuple):
    attr_name: str
    icon: FluentIconBase
    title: str
    content: str
    setting_key: str
    default: bool
    event: str
    target: str


BEHAVIOR_SWITCHES = (
    SwitchCardDefinition(
        "ask_save_card",
        FluentIcon.SAVE,
        "关闭前询问是否保存",
        "关闭窗口时提示是否保存当前配置",
        "ask_save_on_close",
        True,
        "toggle_ask_save_on_close",
        "ask_save_switch",
    ),
    SwitchCardDefinition(
        "task_result_notification_card",
        FluentIcon.INFO,
        "后台任务完成/失败时通知",
        "当程序不在前台时，任务完成或失败会弹出系统通知",
        TASK_RESULT_SYSTEM_NOTIFICATION_SETTING_KEY,
        True,
        "toggle_task_result_windows_notification",
        "task_result_notification_switch",
    ),
)

UPDATE_SWITCHES = (
    SwitchCardDefinition(
        "auto_update_card",
        FluentIcon.UPDATE,
        "在应用程序启动时检查更新",
        "新版本将更加稳定并拥有更多功能（建议启用此选项）",
        "auto_check_update",
        True,
        "toggle_auto_update",
        "auto_update_switch",
    ),
)
