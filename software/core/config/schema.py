from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from surveycore.providers.contracts import SurveyQuestionMeta

from software.providers.common import SURVEY_PROVIDER_WJX

CONFIG_SCHEMA_VERSION = 2
if TYPE_CHECKING:
    from surveycore.core.questions.config import QuestionEntry


@dataclass
class RuntimeConfig:
    schema_version: int = CONFIG_SCHEMA_VERSION
    url: str = ""
    survey_title: str = ""
    survey_provider: str = SURVEY_PROVIDER_WJX
    allow_weixin: bool | None = field(default=None, kw_only=True)
    target: int = 1
    threads: int = 1
    submit_interval: Tuple[int, int] = (0, 0)
    answer_duration: Tuple[int, int] = (60, 120)
    answer_datetime_window: Tuple[str, str] = ("", "")
    random_ip_enabled: bool = False
    proxy_source: str = "default"
    custom_proxy_api: str = ""
    proxy_area_code: Optional[str] = None
    random_ua_enabled: bool = False
    random_ua_ratios: Dict[str, int] = field(
        default_factory=lambda: {"wechat": 33, "mobile": 33, "pc": 34}
    )
    fail_stop_enabled: bool = True
    pause_on_aliyun_captcha: bool = True
    reliability_mode_enabled: bool = True
    psycho_target_alpha: float = 0.85
    ai_mode: str = "provider"
    ai_provider: str = "custom"
    ai_api_key: str = ""
    ai_base_url: str = ""
    ai_api_protocol: str = "auto"
    ai_model: str = ""
    ai_system_prompt: str = ""
    ai_config_mode: str = "inherit"
    reverse_fill_enabled: bool = False
    reverse_fill_source_path: str = ""
    reverse_fill_format: str = "auto"
    reverse_fill_start_row: int = 1
    reverse_fill_threads: int = 1
    answer_rules: List[Dict[str, Any]] = field(default_factory=list)
    dimension_groups: List[str] = field(default_factory=list)
    question_entries: List[QuestionEntry] = field(default_factory=list)
    questions_info: Optional[List[SurveyQuestionMeta]] = field(default_factory=list)
