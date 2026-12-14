from __future__ import annotations

from typing import NamedTuple

from qfluentwidgets import FluentIcon
from qfluentwidgets.common.icon import FluentIconBase

from software.app.config import (
    SHORTCUTS_SETTING_KEY,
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

SHORTCUT_SWITCH = SwitchCardDefinition(
    "shortcuts_card",
    FluentIcon.COMMAND_PROMPT,
    "启用快捷键",
    "自动聚焦当前步骤，使用键盘配置问卷和完成定时补题",
    SHORTCUTS_SETTING_KEY,
    False,
    "toggle_shortcuts",
    "shortcuts_switch",
)

SHORTCUT_STEPS = (
    ("导入问卷", (("Enter", "解析链接"),)),
    ("题目配置", (("↑  ↓", "切换题目"), ("Enter", "在题目列表中保存配置并继续"))),
    ("策略设置", (("Enter", "进入运行设置"),)),
    ("运行设置", (("Alt + ←", "返回上一步，回车不会启动任务"),)),
    ("定时预填", (("↑  ↓", "切换规则"), ("Enter", "编辑时保存单元格，选中行时继续"))),
    (
        "定时补题",
        (("↑  ↓  ←  →", "切换选项"), ("Space", "勾选或取消多选项"), ("Ctrl + Enter", "确认并提交")),
    ),
    ("通用操作", (("Tab / Shift + Tab", "向后或向前切换焦点"), ("Alt + ←", "返回上一步"))),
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
