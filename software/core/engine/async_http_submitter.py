from __future__ import annotations


from surveycore.core.engine.stop_signal import StopSignalLike
from surveycore.core.user_agent import UserAgentProfile
from surveycore.providers.http_logic import get_http_logic_fallback_reason

from software.core.task import ExecutionConfig, ExecutionState
from software.providers.common import (
    SURVEY_PROVIDER_CREDAMO,
    SURVEY_PROVIDER_QQ,
    SURVEY_PROVIDER_WJX,
    normalize_survey_provider,
)
from software.providers.registry import fill_survey_http
from software.providers.contracts import SubmitProxyLeaseFactory

HTTP_RUNTIME_PROVIDERS = {
    SURVEY_PROVIDER_WJX,
    SURVEY_PROVIDER_QQ,
    SURVEY_PROVIDER_CREDAMO,
}


class AsyncHttpSubmitter:
    def __init__(self, *, config: ExecutionConfig, state: ExecutionState, slot_label: str) -> None:
        self.config = config
        self.state = state
        self.slot_label = slot_label

    def resolve_block_reason(self) -> str:
        provider = normalize_survey_provider(self.config.survey_provider)
        if provider not in HTTP_RUNTIME_PROVIDERS:
            return "当前问卷不支持纯 HTTP 提交"
        url = str(self.config.url or "").strip()
        if not url:
            return "问卷链接为空，无法进入纯 HTTP 提交"
        questions = list((self.config.questions_metadata or {}).values())
        reason = str(get_http_logic_fallback_reason(questions) or "").strip()
        if reason:
            return reason
        return ""

    async def submit(
        self,
        *,
        stop_signal: StopSignalLike,
        proxy_address: str | None,
        user_agent: str | None,
        user_agent_profile: UserAgentProfile | None = None,
        submit_proxy_lease_factory: SubmitProxyLeaseFactory | None = None,
    ) -> bool:
        result = await fill_survey_http(
            self.config,
            self.state,
            stop_signal=stop_signal,
            thread_name=self.slot_label,
            provider=self.config.survey_provider,
            proxy_address=proxy_address,
            user_agent=user_agent,
            user_agent_profile=user_agent_profile,
            submit_proxy_lease_factory=submit_proxy_lease_factory,
        )
        if result.failure is not None:
            result.failure.record("提交")
            raise result.failure.exception
        return result.submitted


__all__ = ["HTTP_RUNTIME_PROVIDERS", "AsyncHttpSubmitter"]
