from __future__ import annotations

import concurrent.futures
from contextlib import nullcontext
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from surveycore.providers.contracts import SurveyDefinition
from surveycore.providers.errors import (
    SubmissionVerificationRequiredError,
    SurveyProviderStatusError,
)

from software.core.task import ExecutionConfig, ExecutionState
from software.network.session_policy import SubmitProxyUnavailableError
from software.providers import registry
from software.providers.adapter_base import CallableProviderAdapter, ProviderAdapterHooks
from software.providers.common import (
    SUPPORTED_SURVEY_PROVIDERS,
    SURVEY_PROVIDER_CREDAMO,
    SURVEY_PROVIDER_QQ,
    SURVEY_PROVIDER_WJX,
    detect_survey_provider,
    normalize_survey_provider,
)
from software.providers.contracts import (
    ProviderErrorCategory,
    ProviderParseResult,
    ProviderSubmissionRejectedError,
    ProviderSubmissionResult,
)

_PROVIDER_SAMPLE_URLS = [
    (SURVEY_PROVIDER_WJX, "https://www.wjx.cn/vm/demo.aspx", "https://www.wjx.cn/vm/demo.aspx"),
    (SURVEY_PROVIDER_QQ, "https://wj.qq.com/s2/123/demo", "https://wj.qq.com/s2/123/demo"),
    (
        SURVEY_PROVIDER_CREDAMO,
        "https://www.credamo.com/s/demo/",
        "https://www.credamo.com/answer.html#/s/demo/",
    ),
    (
        SURVEY_PROVIDER_CREDAMO,
        "https://www.credamo.com/answer.html#/s/demo",
        "https://www.credamo.com/answer.html#/s/demo",
    ),
]

_FAILURE_CLASSIFICATION_MATRIX = [
    (concurrent.futures.CancelledError("cancelled"), ProviderErrorCategory.CANCELLED),
    (ProviderSubmissionRejectedError("rejected"), ProviderErrorCategory.SUBMISSION_REJECTED),
    (SurveyProviderStatusError("closed"), ProviderErrorCategory.UNAVAILABLE),
    (SubmitProxyUnavailableError("no proxy"), ProviderErrorCategory.UNAVAILABLE),
    (SubmissionVerificationRequiredError("captcha"), ProviderErrorCategory.VERIFICATION_REQUIRED),
    (httpx.ConnectError("connection reset"), ProviderErrorCategory.NETWORK),
    (ValueError("bad config"), ProviderErrorCategory.CONFIGURATION),
    (RuntimeError("unexpected"), ProviderErrorCategory.UNKNOWN),
]


@pytest.mark.parametrize("provider", list(SUPPORTED_SURVEY_PROVIDERS))
def test_registered_provider_adapter_satisfies_contract(provider: str) -> None:
    adapter = registry._PROVIDER_REGISTRY[provider]
    assert adapter.provider == provider
    assert callable(getattr(adapter, "parse_survey_async", None))
    assert callable(getattr(adapter, "fill_survey_http_async", None))


@pytest.mark.parametrize(("expected_provider", "raw_url", "expected_url"), _PROVIDER_SAMPLE_URLS)
async def test_parse_survey_routes_and_normalizes_each_platform(
    expected_provider: str,
    raw_url: str,
    expected_url: str,
) -> None:
    assert detect_survey_provider(raw_url) == expected_provider
    definition = SurveyDefinition(provider=expected_provider, title="契约测试问卷", questions=[])
    adapter = registry._PROVIDER_REGISTRY[expected_provider]
    parse_mock = AsyncMock(return_value=ProviderParseResult.ok(expected_provider, definition))

    with patch.object(adapter, "parse_survey_async", new=parse_mock):
        result = await registry.parse_survey(raw_url)

    assert result.succeeded is True
    assert result.provider == expected_provider
    assert result.definition is definition
    parse_mock.assert_awaited_once_with(expected_url)


@pytest.mark.parametrize("provider", list(SUPPORTED_SURVEY_PROVIDERS))
async def test_fill_survey_http_routes_runtime_context_for_each_platform(provider: str) -> None:
    config = ExecutionConfig(survey_provider=provider)
    state = ExecutionState(config=config)
    adapter = registry._PROVIDER_REGISTRY[provider]
    expected = ProviderSubmissionResult.ok(provider, submitted=True)
    fill_mock = AsyncMock(return_value=expected)

    with (
        patch.object(adapter, "fill_survey_http_async", new=fill_mock),
        patch.object(
            registry, "provider_run_context", lambda *_args, **_kwargs: nullcontext("plan")
        ),
    ):
        actual = await registry.fill_survey_http(
            config,
            state,
            thread_name="Slot-1",
            proxy_address="http://127.0.0.1:8080",
            user_agent="ContractTestUA",
        )

    assert actual.succeeded is True
    assert actual.provider == provider
    assert fill_mock.await_args is not None
    assert fill_mock.await_args.kwargs["psycho_plan"] == "plan"
    assert fill_mock.await_args.kwargs["proxy_address"] == "http://127.0.0.1:8080"
    assert fill_mock.await_args.kwargs["user_agent"] == "ContractTestUA"


@pytest.mark.parametrize("provider", list(SUPPORTED_SURVEY_PROVIDERS))
@pytest.mark.parametrize(("exc", "expected_category"), _FAILURE_CLASSIFICATION_MATRIX)
async def test_provider_adapter_classifies_failures_consistently(
    provider: str,
    exc: Exception,
    expected_category: ProviderErrorCategory,
) -> None:
    async def fail_submit(*_args, **_kwargs) -> bool:
        raise exc

    async def fail_parse(_url: str) -> SurveyDefinition:
        raise exc

    adapter = CallableProviderAdapter(
        provider,
        ProviderAdapterHooks(parse_survey=fail_parse, fill_survey_http=fail_submit),
    )

    parse_res = await adapter.parse_survey_async("https://example.test/survey")
    assert parse_res.succeeded is False
    assert parse_res.failure is not None
    assert parse_res.failure.category is expected_category
    assert parse_res.failure.exception is exc

    submit_res = await adapter.fill_survey_http_async(
        ExecutionConfig(survey_provider=provider),
        ExecutionState(),
    )
    assert submit_res.succeeded is False
    assert submit_res.failure is not None
    assert submit_res.failure.category is expected_category
    assert submit_res.failure.exception is exc


def test_normalize_survey_provider_falls_back_to_default() -> None:
    assert normalize_survey_provider("unknown", default=SURVEY_PROVIDER_QQ) == SURVEY_PROVIDER_QQ
