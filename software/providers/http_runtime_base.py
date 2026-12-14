from __future__ import annotations

from collections.abc import Callable, Sequence

from surveycore.core.engine.stop_signal import StopSignalLike
from surveycore.providers.contracts import SurveyQuestionMeta
from surveycore.providers.errors import SubmissionVerificationRequiredError

from software.core.config.user_agents import DEFAULT_USER_AGENT, USER_AGENT_PRESETS
from software.core.task import ExecutionConfig
from software.network.session_policy import SubmitProxyUnavailableError
from software.providers.contracts import ProviderSubmissionRejectedError, SubmitProxyLeaseFactory


def is_stopped(stop_signal: StopSignalLike | None) -> bool:
    return stop_signal is not None and bool(stop_signal.is_set())


def resolve_user_agent(user_agent: str | None) -> str:
    text = str(user_agent or "").strip()
    if text:
        return text
    return str(DEFAULT_USER_AGENT or USER_AGENT_PRESETS.get("pc_web", {}).get("ua") or "").strip()


def validate_supported_questions(
    questions: Sequence[SurveyQuestionMeta],
    provider_label: str,
    stop_signal: StopSignalLike | None = None,
) -> bool:
    for question in questions:
        if is_stopped(stop_signal):
            return False
        if bool(getattr(question, "unsupported", False)):
            raise RuntimeError(
                f"{provider_label}第{question.num}题暂不支持：{question.unsupported_reason or question.type_code}"
            )
    return True


async def resolve_submit_proxy(
    config: ExecutionConfig,
    proxy_address: str | None,
    submit_proxy_lease_factory: SubmitProxyLeaseFactory | None = None,
    stop_signal: StopSignalLike | None = None,
) -> tuple[bool, str | None, float | None]:
    address = str(proxy_address or "").strip() or None
    lease = None
    if submit_proxy_lease_factory is not None:
        lease = await submit_proxy_lease_factory()
        address = str(getattr(lease, "address", "") or "").strip() or None
    if is_stopped(stop_signal):
        return False, None, None
    if bool(getattr(config, "random_proxy_ip_enabled", False)) and not address:
        raise SubmitProxyUnavailableError("提交前未获取到随机 IP")
    expire_ts = lease.expire_ts if address and lease is not None else None
    return True, address, expire_ts


def raise_submission_rejected[**P](
    fn: Callable[P, None], *args: P.args, **kwargs: P.kwargs
) -> None:
    try:
        fn(*args, **kwargs)
    except SubmissionVerificationRequiredError:
        raise
    except RuntimeError as exc:
        raise ProviderSubmissionRejectedError(str(exc)) from exc


__all__ = [
    "is_stopped",
    "raise_submission_rejected",
    "resolve_submit_proxy",
    "resolve_user_agent",
    "validate_supported_questions",
]
