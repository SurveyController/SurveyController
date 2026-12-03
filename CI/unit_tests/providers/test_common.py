from __future__ import annotations

from software.providers.common import (
    SURVEY_PROVIDER_CREDAMO,
    SURVEY_PROVIDER_QQ,
    SURVEY_PROVIDER_WJX,
    detect_survey_provider,
    normalize_survey_provider,
)


class ProviderCommonTests:
    def test_normalize_survey_provider_returns_default_for_unknown_value(self) -> None:
        assert (
            normalize_survey_provider("unknown", default=SURVEY_PROVIDER_QQ) == SURVEY_PROVIDER_QQ
        )

    def test_detect_survey_provider_distinguishes_three_platforms(self) -> None:
        assert (
            detect_survey_provider("https://www.credamo.com/answer.html#/s/demo")
            == SURVEY_PROVIDER_CREDAMO
        )
        assert detect_survey_provider("https://www.credamo.com/s/demo") == SURVEY_PROVIDER_CREDAMO
        assert detect_survey_provider("https://wj.qq.com/s2/123/abc") == SURVEY_PROVIDER_QQ
        assert detect_survey_provider("https://www.wjx.cn/vm/demo.aspx") == SURVEY_PROVIDER_WJX
