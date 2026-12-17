from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from surveycore.providers.contracts import SurveyQuestionMeta

from software.core.config.user_agents import WECHAT_ONLY_USER_AGENT_RATIOS
from software.providers.common import SURVEY_PROVIDER_WJX

CONFIG_SCHEMA_VERSION = 2
DEFAULT_TARGET_ALPHA = 0.75
if TYPE_CHECKING:
    from surveycore.core.questions.config import QuestionEntry


@dataclass
class RuntimeConfig:
    schema_version: int = CONFIG_SCHEMA_VERSION
    url: str = ""
    survey_title: str = ""
    survey_provider: str = SURVEY_PROVIDER_WJX
    allow_weixin: bool | None = field(default=None, kw_only=True)
    weixin_random_ua_enabled: bool = field(default=True, kw_only=True)
    weixin_random_ua_ratios: dict[str, int] = field(
        default_factory=WECHAT_ONLY_USER_AGENT_RATIOS.copy, kw_only=True
    )
    target: int = 1
    threads: int = 1
    max_submit_attempts: int = field(default=0, kw_only=True)
    submit_interval: tuple[int, int] = (0, 0)
    answer_duration: tuple[int, int] = (60, 120)
    answer_datetime_window: tuple[str, str] = ("", "")
    random_ip_enabled: bool = False
    proxy_source: str = "default"
    custom_proxy_api: str = ""
    proxy_area_code: str | None = None
    random_ua_enabled: bool = False
    random_ua_ratios: dict[str, int] = field(
        default_factory=lambda: {"wechat": 33, "mobile": 33, "pc": 34}
    )
    fail_stop_enabled: bool = True
    pause_on_aliyun_captcha: bool = True
    reliability_mode_enabled: bool = True
    psycho_target_alpha: float = DEFAULT_TARGET_ALPHA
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
    answer_rules: list[dict[str, object]] = field(default_factory=list)
    scheduled_prefill_rules: list[dict[str, str]] = field(default_factory=list)
    scheduled_wait_manual_completion: bool = True
    scheduled_ai_review_enabled: bool = False
    scheduled_ai_review_system_prompt: str = ""
    dimension_groups: list[str] = field(default_factory=list)
    question_entries: list[QuestionEntry] = field(default_factory=list)
    questions_info: list[SurveyQuestionMeta] | None = field(default_factory=list)

    @property
    def weixin_only(self) -> bool:
        return self.survey_provider == SURVEY_PROVIDER_WJX and self.allow_weixin is True
