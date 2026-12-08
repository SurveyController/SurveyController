from __future__ import annotations

import pytest
from surveycore.providers.contracts import SurveyQuestionMeta
from surveycore.providers.errors import (
    SubmissionVerificationRequiredError,
    SurveyProviderUnavailableAtRuntimeError,
)

from CI.unit_tests.providers.http_runtime_fakes import _FakeResponse
from software.core.task import ExecutionConfig
from software.providers.contracts import ProviderSubmissionRejectedError
from wjx.provider import http_runtime as wjx_http


def test_wjx_submit_rejected_message_includes_question_title_and_display_num() -> None:
    config = ExecutionConfig(url="https://www.wjx.cn/vm/demo.aspx", survey_provider="wjx")
    config.questions_metadata = {
        10: SurveyQuestionMeta(num=10, display_num=8, title="年龄", type_code="1"),
    }

    with pytest.raises(
        ProviderSubmissionRejectedError, match=r"第8题（年龄）.*答案不符合要求"
    ) as rejected:
        wjx_http._raise_submit_rejected(
            config, "9〒10〒您提交的答案不符合要求，请检查并修改后重新提交！"
        )
    assert isinstance(rejected.value, RuntimeError)


def test_wjx_submit_rejected_detects_submission_verification() -> None:
    config = ExecutionConfig(url="https://www.wjx.cn/vm/demo.aspx", survey_provider="wjx")

    with pytest.raises(SubmissionVerificationRequiredError, match="启用随机 IP"):
        wjx_http._raise_submit_rejected(config, "7〒请按提示操作")
    with pytest.raises(SubmissionVerificationRequiredError, match="启用随机 IP"):
        wjx_http._raise_submit_rejected(config, "22〒请按提示操作")

    with pytest.raises(ProviderSubmissionRejectedError):
        wjx_http._raise_submit_rejected(config, "8〒请输入验证码")

    with pytest.raises(SubmissionVerificationRequiredError, match="更换随机 IP"):
        wjx_http._raise_submit_rejected(
            config,
            "7〒需要安全校验，请重新提交！",
            proxy_address="http://1.1.1.1:80",
        )


@pytest.mark.asyncio
async def test_wjx_http_runtime_converts_status_page_to_runtime_stop(monkeypatch) -> None:
    async def fake_get(*_args, **_kwargs):
        return _FakeResponse(text="<script>var isRunning = 0;</script>")

    monkeypatch.setattr(wjx_http.http_client, "aget", fake_get)

    with pytest.raises(SurveyProviderUnavailableAtRuntimeError, match="问卷已停止"):
        await wjx_http._load_wjx_page(
            "https://www.wjx.cn/vm/demo.aspx",
            headers={},
            proxies={},
        )
