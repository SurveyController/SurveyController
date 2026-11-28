from software.app.settings_store import (
    CONFIG_DIRECTORY_SETTING_KEY as _CONFIG_DIRECTORY_SETTING_KEY,
)
from software.app.settings_store import (
    app_settings as _app_settings,
)
from software.app.settings_store import (
    get_bool_from_qsettings as _get_bool_from_qsettings,
)
from software.app.settings_store import (
    get_int_from_qsettings as _get_int_from_qsettings,
)
from software.app.settings_store import (
    get_str_from_qsettings as _get_str_from_qsettings,
)
from software.core.config.user_agents import (
    DEFAULT_USER_AGENT as DEFAULT_USER_AGENT,
)
from software.core.config.user_agents import (
    USER_AGENT_PRESETS as USER_AGENT_PRESETS,
)
from software.core.engine.constants import HTTP_MAX_THREADS as _HTTP_MAX_THREADS
from software.core.text_constants import (
    DEFAULT_FILL_TEXT as DEFAULT_FILL_TEXT,
)
from software.network.config import (
    AUTH_SESSION_ENDPOINT,
    AUTH_TRIAL_ENDPOINT,
    CARD_REDEEM_ENDPOINT,
    IP_EXTRACT_ENDPOINT,
    PROXY_MAX_PROXIES,
    PROXY_MINUTE_OPTIONS,
    PROXY_POOL_ORDINARY,
    PROXY_POOL_QUALITY,
    PROXY_QUOTA_COST_MAP,
    PROXY_SOURCE_BENEFIT,
    PROXY_SOURCE_CUSTOM,
    PROXY_SOURCE_DEFAULT,
    PROXY_TTL_GRACE_SECONDS,
)

__all__ = [
    "DEFAULT_USER_AGENT",
    "USER_AGENT_PRESETS",
    "DEFAULT_FILL_TEXT",
    "AUTH_TRIAL_ENDPOINT",
    "AUTH_SESSION_ENDPOINT",
    "CARD_REDEEM_ENDPOINT",
    "IP_EXTRACT_ENDPOINT",
    "PROXY_MAX_PROXIES",
    "PROXY_MINUTE_OPTIONS",
    "PROXY_POOL_ORDINARY",
    "PROXY_POOL_QUALITY",
    "PROXY_QUOTA_COST_MAP",
    "PROXY_SOURCE_BENEFIT",
    "PROXY_SOURCE_CUSTOM",
    "PROXY_SOURCE_DEFAULT",
    "PROXY_TTL_GRACE_SECONDS",
]

app_settings = _app_settings
get_bool_from_qsettings = _get_bool_from_qsettings
get_int_from_qsettings = _get_int_from_qsettings
get_str_from_qsettings = _get_str_from_qsettings

CONFIG_DIRECTORY_SETTING_KEY = _CONFIG_DIRECTORY_SETTING_KEY
AUTO_SAVE_LOGS_SETTING_KEY = "auto_save_logs"
AUTO_SAVE_LOG_RETENTION_COUNT_SETTING_KEY = "auto_save_log_retention_count"
TASK_RESULT_SYSTEM_NOTIFICATION_SETTING_KEY = "task_result_system_notification"
DEFAULT_AUTO_SAVE_LOGS = True
DEFAULT_AUTO_SAVE_LOG_RETENTION_COUNT = 10
AUTO_SAVE_LOG_RETENTION_OPTIONS = (3, 5, 10, 20, 30, 50)


HTTP_MAX_THREADS = _HTTP_MAX_THREADS

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
LOG_BUFFER_CAPACITY = 2000
LOG_REFRESH_INTERVAL_MS = 500

APP_ICON_RELATIVE_PATH = "icon.ico"

PRESET_DIMENSIONS = [
    "满意度",
    "信任感",
    "使用意愿",
    "感知价值",
    "服务质量",
    "产品质量",
]
DIMENSION_UNGROUPED = "未分组"
