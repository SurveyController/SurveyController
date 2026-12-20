import pytest
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from software.app.config import DIMENSION_UNGROUPED
from software.ui.pages.workbench.strategy.utils import (
    build_question_label,
    build_short_question_label,
    entry_dimension_label,
    question_supports_dimension_grouping,
    sanitize_dimension_groups,
    summarize_bias,
)


def test_strategy_labels_use_display_number_without_changing_lookup_key():
    question = SurveyQuestionMeta(num=10, display_num=9, title="注意力检测", type_code="3")
    assert build_question_label(question) == "第9题：注意力检测 [单选题]"
    assert build_short_question_label({10: question}, 10) == "第9题 注意力检测"
    assert question.num == 10


def test_dimension_groups_keep_declared_order_and_append_missing_groups():
    entries = [QuestionEntry("scale", None, dimension=name) for name in [" B ", None, "C"]]
    assert entry_dimension_label(entries[1]) == DIMENSION_UNGROUPED
    assert sanitize_dimension_groups([" B ", "A", "", DIMENSION_UNGROUPED, "B"], entries) == [
        "B",
        "A",
        "C",
    ]


def test_ordinal_grouping_prefers_survey_labels_over_entry_texts():
    entry = QuestionEntry(
        "single", None, texts=["非常不满意", "不满意", "一般", "满意", "非常满意"]
    )
    info = SurveyQuestionMeta(num=1, title="城市", type_code="3", option_texts=["北京", "上海"])
    assert question_supports_dimension_grouping(entry)
    assert not question_supports_dimension_grouping(entry, info)
    assert not question_supports_dimension_grouping(QuestionEntry("text", None))
    assert question_supports_dimension_grouping(QuestionEntry("matrix", None))


@pytest.mark.parametrize(
    ("bias", "expected"),
    [
        ([], "自定义"),
        (["LEFT", " left ", ""], "偏左"),
        (["left", "right"], "按行预设"),
        ("center", "居中"),
        ("other", "other"),
    ],
)
def test_bias_summary_distinguishes_mixed_rows(bias, expected):
    assert summarize_bias(QuestionEntry("matrix", None, psycho_bias=bias)) == expected
