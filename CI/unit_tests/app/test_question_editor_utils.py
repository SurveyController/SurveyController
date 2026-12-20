from __future__ import annotations

from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from CI.unit_tests.app._helpers import assert_attrs
from software.ui.pages.workbench.question_editor import location_options
from software.ui.pages.workbench.question_editor import utils as editor_utils


def test_text_helpers_and_normalize_question_num() -> None:
    assert [editor_utils._shorten_text(s, 4) for s in ("", "abc", "abcdef")] == ["", "abc", "abc…"]
    assert [editor_utils._normalize_question_num(v) for v in ("12", None, "x")] == [12, None, None]
    assert (
        editor_utils.resolve_config_question_num({"num": "7", "display_num": "1"}, fallback=1) == 1
    )
    assert editor_utils.resolve_config_question_num({"display_num": "9"}, fallback=1) == 9
    assert editor_utils.resolve_config_question_num({"num": 7}, fallback=1) == 7
    assert editor_utils.resolve_config_question_num({"num": 7, "display_num": 0}) == 7
    assert editor_utils.resolve_config_question_num(None, fallback=3) == 3
    info = SurveyQuestionMeta(num=13, display_num=11, title="请选择")
    assert editor_utils.resolve_config_question_num(info) == 11
    assert info.num == 13
    assert editor_utils._normalize_question_title("  A B \n C\t") == "ABC"
    assert editor_utils._normalize_question_title(None) == ""
    assert editor_utils._normalize_provider_key("wjx", "qid") == ("wjx", "qid")
    assert editor_utils._normalize_provider_key("wjx", "") is None


def test_build_entry_info_fallback_and_list_alignment() -> None:
    entry = QuestionEntry(
        "multi_text",
        [1.0],
        texts=["a"],
        rows=2,
        option_count=4,
        question_num=8,
        survey_provider="tencent",
        provider_question_id="qid-1",
        provider_page_id="page-1",
        question_title="标题",
        fillable_option_indices=[1, 2, 2, -1, 7],
        multi_text_blank_modes=["a", "b", "c"],
        multi_text_blank_ai_flags=[True],
        multi_text_blank_int_ranges=[],
    )
    entry.display_question_num = 88
    assert_attrs(
        editor_utils._build_entry_info_fallback(entry),
        dict(
            provider="wjx",
            title="标题",
            text_inputs=3,
            fillable_options=[1, 2],
            display_num=88,
            provider_question_id="qid-1",
            provider_page_id="page-1",
        ),
    )

    text_info = editor_utils._build_entry_info_fallback(
        QuestionEntry(
            "text", [1.0], texts=["a"], option_count=0, question_num=2, question_title="文本题"
        )
    )
    assert text_info.text_inputs == 1 and text_info.is_text_like is True

    loc_info = editor_utils._build_entry_info_fallback(
        QuestionEntry("text", [1.0], texts=["a"], option_count=1, question_num=3, is_location=True)
    )
    assert (
        loc_info.is_location is True
        and loc_info.text_inputs == 0
        and loc_info.is_text_like is False
    )

    entries = [
        QuestionEntry(
            "single",
            [1.0],
            option_count=3,
            question_num=1,
            survey_provider="wjx",
            provider_question_id="qid-1",
            question_title="题目一",
        ),
        QuestionEntry(
            "text", [1.0], texts=["a"], option_count=1, question_num=2, question_title="题目二"
        ),
        QuestionEntry("multiple", [1.0], option_count=2, question_num=9, question_title="题目 三"),
    ]
    infos = [
        SurveyQuestionMeta(num=99, title="别的", provider="wjx", provider_question_id="qid-1"),
        SurveyQuestionMeta(num=2, title="二号题"),
        SurveyQuestionMeta(num=8, title="题目三"),
        SurveyQuestionMeta(num=7, title="描述", is_description=True),
    ]
    editor_utils.migrate_question_ids(entries, infos)
    aligned = editor_utils.build_entry_info_list(entries, infos)
    assert aligned[0].provider_question_id == "qid-1" and aligned[1].num == 2
    assert aligned[2].title == "题目三"
    assert editor_utils.build_entry_info_list([entries[2]], None)[0].title == "题目 三"


def test_load_location_provinces_tree_and_cache_isolation(monkeypatch) -> None:
    beijing = next(
        item for item in location_options.load_location_provinces() if item["name"] == "北京市"
    )
    assert beijing["display_name"] == "北京" and len(beijing["cities"]) == 1
    city = beijing["cities"][0]
    assert city["display_name"] == "北京市" and len(city["areas"]) == 16
    assert city["areas"][0]["name"] == "东城区"

    calls: list[object] = []
    payload = [{"code": "110000", "name": "北京市", "children": [{"name": "东城区"}]}]
    location_options._load_location_provinces_cached.cache_clear()
    monkeypatch.setattr(
        location_options, "_read_location_tree", lambda: calls.append(object()) or payload
    )
    first = location_options.load_location_provinces()
    first[0]["name"] = "已污染"
    second = location_options.load_location_provinces()
    assert len(calls) == 1 and second[0]["name"] == "北京市"
    location_options._load_location_provinces_cached.cache_clear()
