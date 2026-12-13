from __future__ import annotations

import concurrent.futures
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx
from surveycore.core.engine.stop_signal import StopSignalLike
from surveycore.core.user_agent import UserAgentProfile
from surveycore.providers.contracts import SurveyDefinition
from surveycore.providers.errors import (
    SubmissionVerificationRequiredError,
    SurveyProviderStatusError,
)

from software.core.task import ExecutionConfig, ExecutionState
from software.network.session_policy import SubmitProxyUnavailableError
from software.providers.contracts import (
    ProviderErrorCategory,
    ProviderFailure,
    ProviderParseResult,
    ProviderSubmissionRejectedError,
    ProviderSubmissionResult,
    SubmitProxyLeaseFactory,
)

ParseSurveyHook = Callable[[str], Awaitable[SurveyDefinition]]
FillSurveyHttpHook = Callable[..., Awaitable[bool]]

_EXCEPTION_CATEGORIES: tuple[
    tuple[type[BaseException] | tuple[type[BaseException], ...], ProviderErrorCategory], ...
] = (
    (concurrent.futures.CancelledError, ProviderErrorCategory.CANCELLED),
    (ProviderSubmissionRejectedError, ProviderErrorCategory.SUBMISSION_REJECTED),
    ((SurveyProviderStatusError, SubmitProxyUnavailableError), ProviderErrorCategory.UNAVAILABLE),
    (SubmissionVerificationRequiredError, ProviderErrorCategory.VERIFICATION_REQUIRED),
    (httpx.HTTPError, ProviderErrorCategory.NETWORK),
    ((ValueError, TypeError), ProviderErrorCategory.CONFIGURATION),
)


@dataclass(frozen=True)
class ProviderAdapterHooks:
    parse_survey: ParseSurveyHook
    fill_survey_http: FillSurveyHttpHook


class CallableProviderAdapter:
    def __init__(self, provider: str, hooks: ProviderAdapterHooks) -> None:
        self.provider = str(provider or "").strip()
        self._hooks = hooks

    async def parse_survey_async(self, url: str) -> ProviderParseResult:
        try:
            return ProviderParseResult.ok(self.provider, await self._hooks.parse_survey(url))
        except Exception as exc:
            return ProviderParseResult.err(self.provider, _provider_failure(self.provider, exc))

    async def fill_survey_http_async(
        self,
        config: ExecutionConfig,
        state: ExecutionState,
        *,
        stop_signal: StopSignalLike | None = None,
        thread_name: str = "",
        psycho_plan: object | None = None,
        proxy_address: str | None = None,
        user_agent: str | None = None,
        user_agent_profile: UserAgentProfile | None = None,
        submit_proxy_lease_factory: SubmitProxyLeaseFactory | None = None,
    ) -> ProviderSubmissionResult:
        try:
            submitted = bool(
                await self._hooks.fill_survey_http(
                    config,
                    state,
                    stop_signal=stop_signal,
                    thread_name=thread_name,
                    psycho_plan=psycho_plan,
                    proxy_address=proxy_address,
                    user_agent=user_agent,
                    user_agent_profile=user_agent_profile,
                    submit_proxy_lease_factory=submit_proxy_lease_factory,
                )
            )
        except Exception as exc:
            return ProviderSubmissionResult.err(
                self.provider, _provider_failure(self.provider, exc)
            )
        return ProviderSubmissionResult.ok(self.provider, submitted=submitted)


def _provider_failure(provider: str, exc: Exception) -> ProviderFailure:
    category = next(
        (cat for exc_types, cat in _EXCEPTION_CATEGORIES if isinstance(exc, exc_types)),
        ProviderErrorCategory.UNKNOWN,
    )
    return ProviderFailure(provider=provider, category=category, message=str(exc), exception=exc)


__all__ = ["CallableProviderAdapter", "ProviderAdapterHooks"]
