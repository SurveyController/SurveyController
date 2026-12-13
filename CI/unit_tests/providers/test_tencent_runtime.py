from __future__ import annotations

from types import SimpleNamespace

import pytest
from surveycore.core.questions.default_builder import build_default_question_entries
from surveycore.core.questions.normalization import configure_probabilities
from surveycore.providers.answering import AnswerAction
from surveycore.providers.contracts import SurveyQuestionMeta, build_survey_definition
from surveycore.tencent.provider.parser import _standardize_qq_questions

from CI.unit_tests.providers.http_runtime_fakes import _FakeResponse
from software.core.task import ExecutionConfig, ExecutionState
from tencent.provider import http_runtime as qq_http

_QQ_URL = "https://wj.qq.com/s2/123/hash/"


def _setup_qq(
    monkeypatch,
    questions_metadata: dict[int, SurveyQuestionMeta],
    fetch_fn,
    *,
    build_action_fn=None,
    session_api_fn=None,
    **config_kwargs,
):
    config = ExecutionConfig(
        url=_QQ_URL, survey_provider="qq", questions_metadata=questions_metadata, **config_kwargs
    )
    state = ExecutionState(config=config)
    captured: dict[str, object] = {}

    async def fake_post(*_args, **kwargs):
        captured.update(kwargs)
        return _FakeResponse(payload={"code": "OK", "data": {"answer_hash": "hash-ok"}})

    monkeypatch.setattr(qq_http, "_fetch_submit_source", fetch_fn)
    monkeypatch.setattr(qq_http.http_client, "apost", fake_post)
    if build_action_fn is not None:
        monkeypatch.setattr(qq_http, "build_answer_action", build_action_fn)
    if session_api_fn is not None:
        monkeypatch.setattr(qq_http, "_request_qq_api", session_api_fn)
    return config, state, captured


async def _default_qq_api(*_args, **_kwargs):
    return {"code": "OK", "data": {"answer_session": {"last_submitted_at": 1}}}


@pytest.mark.asyncio
async def test_qq_http_runtime_uses_proxy_and_answer_session(monkeypatch) -> None:
    fetch_box = SimpleNamespace(proxies=None)
    session_checks: list[str] = []

    async def fake_fetch(*_args, headers, proxies, **_kwargs):
        fetch_box.proxies = proxies
        headers["X-Answer-Session"] = "sess"
        return (
            "sess",
            {"answer_session": {"last_submitted_at": 10, "last_answer_id": 1}},
            [
                {
                    "id": "q1",
                    "type": "radio",
                    "options": [{"id": "o1", "text": "A"}],
                    "page_id": "p1",
                }
            ],
        )

    async def fake_action(*_args, **_kwargs):
        return AnswerAction(
            question_num=1,
            question_id="q1",
            kind="choice",
            selected_indices=(0,),
            record_type="single",
        )

    async def fake_api(_sid, endpoint, **_kwargs):
        session_checks.append(endpoint)
        return {
            "code": "OK",
            "data": {"answer_session": {"last_submitted_at": 11, "last_answer_id": 2}},
        }

    config, state, captured = _setup_qq(
        monkeypatch,
        {
            1: SurveyQuestionMeta(
                num=1, title="Q1", provider="qq", provider_question_id="q1", provider_type="radio"
            )
        },
        fake_fetch,
        build_action_fn=fake_action,
        session_api_fn=fake_api,
        answer_duration_range_seconds=(480, 480),
    )
    monkeypatch.setattr(qq_http, "sample_answer_duration_seconds", lambda *_a, **_kw: 480.0)

    assert (
        await qq_http.brush_qq_http(
            config, state, proxy_address="http://1.1.1.1:80", user_agent="UA"
        )
        is True
    )
    assert fetch_box.proxies == {}
    assert captured["proxies"] == "http://1.1.1.1:80"
    assert captured["headers"]["X-Answer-Session"] == "sess"
    assert captured["json"]["answer_survey"]["duration"] == 480
    assert session_checks == ["session"]


@pytest.mark.asyncio
async def test_qq_http_runtime_submits_only_visible_questions_grouped_by_page(monkeypatch) -> None:
    session_checks: list[str] = []
    meta = {
        1: SurveyQuestionMeta(
            num=1,
            title="Q1",
            provider="qq",
            provider_question_id="q1",
            provider_type="radio",
            has_jump=True,
            logic_parse_status="complete",
            jump_rules=[{"option_index": 1, "jumpto": 3}],
            option_texts=["A", "B"],
            options=2,
        ),
        2: SurveyQuestionMeta(
            num=2,
            title="Q2",
            provider="qq",
            provider_question_id="q2",
            provider_type="radio",
            has_display_condition=True,
            logic_parse_status="complete",
            display_conditions=[
                {
                    "condition_question_num": 1,
                    "condition_mode": "selected",
                    "condition_option_indices": [0],
                }
            ],
            option_texts=["C", "D"],
            options=2,
        ),
        3: SurveyQuestionMeta(
            num=3,
            title="Q3",
            provider="qq",
            provider_question_id="q3",
            provider_type="radio",
            option_texts=["E", "F"],
            options=2,
        ),
    }

    async def fake_fetch(*_args, **_kwargs):
        return (
            "sess",
            {"answer_session": {"last_submitted_at": 20, "last_answer_id": 3}},
            [
                {
                    "id": "q1",
                    "type": "radio",
                    "options": [{"id": "o1", "text": "A"}, {"id": "o2", "text": "B"}],
                    "page_id": "p1",
                },
                {
                    "id": "q2",
                    "type": "radio",
                    "options": [{"id": "o3", "text": "C"}, {"id": "o4", "text": "D"}],
                    "page_id": "p1",
                },
                {
                    "id": "q3",
                    "type": "radio",
                    "options": [{"id": "o5", "text": "E"}, {"id": "o6", "text": "F"}],
                    "page_id": "p2",
                },
            ],
        )

    async def fake_action(_driver, question, _ctx, **_kwargs):
        if int(question.num) == 1:
            return AnswerAction(
                question_num=1,
                question_id="q1",
                kind="choice",
                selected_indices=(1,),
                record_type="single",
            )
        if int(question.num) == 3:
            return AnswerAction(
                question_num=3,
                question_id="q3",
                kind="choice",
                selected_indices=(0,),
                record_type="single",
            )
        raise AssertionError("隐藏题不该进 HTTP 构建")

    async def fake_api(_sid, endpoint, **_kwargs):
        session_checks.append(endpoint)
        return {
            "code": "OK",
            "data": {"answer_session": {"last_submitted_at": 21, "last_answer_id": 4}},
        }

    config, state, captured = _setup_qq(
        monkeypatch, meta, fake_fetch, build_action_fn=fake_action, session_api_fn=fake_api
    )
    assert await qq_http.brush_qq_http(config, state) is True
    pages = captured["json"]["answer_survey"]["pages"]
    assert [p["id"] for p in pages] == ["p1", "p2"]
    assert [[q["id"] for q in p["questions"]] for p in pages] == [["q1"], ["q3"]]
    assert session_checks == ["session"]


@pytest.mark.asyncio
async def test_qq_http_runtime_skips_description_metadata(monkeypatch) -> None:
    built: list[int] = []
    meta = {
        5: SurveyQuestionMeta(
            num=5,
            title="模特A：无眼镜",
            provider="qq",
            provider_question_id="q5",
            provider_type="description",
            is_description=True,
        ),
        6: SurveyQuestionMeta(
            num=6,
            title="模特A评分",
            provider="qq",
            provider_question_id="q-13-7d39",
            provider_type="matrix_star",
            type_code="6",
            option_texts=["1", "2"],
            row_texts=["专业"],
            options=2,
            rows=1,
        ),
    }

    async def fake_fetch(*_args, **_kwargs):
        return (
            "sess",
            {},
            [
                {"id": "q5", "type": "description", "title": "模特A", "page_id": "p1"},
                {
                    "id": "q-13-7d39",
                    "type": "matrix_star",
                    "star_num": 2,
                    "sub_titles": [{"id": "g-101-ae7c", "text": "专业"}],
                    "page_id": "p1",
                },
            ],
        )

    async def fake_action(_driver, q, _ctx, **_kwargs):
        built.append(int(q.num))
        return AnswerAction(
            question_num=int(q.num),
            question_id=str(q.provider_question_id),
            kind="matrix",
            matrix_indices=(0,),
            record_type="matrix",
        )

    config, state, captured = _setup_qq(
        monkeypatch, meta, fake_fetch, build_action_fn=fake_action, session_api_fn=_default_qq_api
    )
    assert await qq_http.brush_qq_http(config, state)
    assert built == [6]
    assert captured["json"]["answer_survey"]["pages"] == [
        {
            "id": "p1",
            "questions": [
                {
                    "id": "q-13-7d39",
                    "type": "matrix_star",
                    "groups": [{"id": "g-101-ae7c", "text": "1"}],
                }
            ],
        }
    ]


@pytest.mark.asyncio
async def test_qq_http_runtime_uses_latest_dynamic_ids_for_score_questions(monkeypatch) -> None:
    meta = {
        8: SurveyQuestionMeta(
            num=8,
            title="留校工作推荐度",
            provider="qq",
            provider_question_id="q-15-old",
            provider_type="nps",
            type_code="5",
            is_rating=True,
            options=11,
            rating_max=11,
            option_texts=[str(i) for i in range(11)],
        ),
    }

    async def fake_fetch(*_args, **_kwargs):
        return (
            "sess",
            {},
            [
                {
                    "id": "q-15-new",
                    "type": "nps",
                    "title": "留校工作推荐度",
                    "star_begin_num": 0,
                    "star_num": 11,
                    "page_id": "p1",
                    "page": 1,
                }
            ],
        )

    config, state, captured = _setup_qq(
        monkeypatch, meta, fake_fetch, session_api_fn=_default_qq_api
    )
    config.question_config_index_map = {8: ("score", 0)}
    config.scale_prob = [[0.0, 0.0, 0.0, 1.0] + [0.0] * 7]

    assert await qq_http.brush_qq_http(config, state)
    assert captured["json"]["answer_survey"]["pages"] == [
        {"id": "p1", "questions": [{"id": "q-15-new", "type": "nps", "text": "3"}]}
    ]


@pytest.mark.asyncio
async def test_qq_http_runtime_encodes_configured_chained_select_path(monkeypatch) -> None:
    raw_q = {
        "id": "q1",
        "type": "chained_selects",
        "title": "地区",
        "page_id": "p1",
        "levels": ["省", "市"],
        "groups": [["a", "甲省", [["x", "甲市"], ["y", "乙市"]]]],
    }
    questions = build_survey_definition(
        "qq", "地区调查", _standardize_qq_questions([raw_q])
    ).questions
    assert questions[0].option_texts == ["甲省 / 甲市", "甲省 / 乙市"]
    entries = build_default_question_entries(questions)
    assert entries[0].question_type == "dropdown"
    entries[0].distribution_mode = "custom"
    entries[0].probabilities = entries[0].custom_weights = [0, 100]

    async def fake_fetch(*_args, **_kwargs):
        return "", {}, [raw_q]

    config, state, captured = _setup_qq(monkeypatch, {q.num: q for q in questions}, fake_fetch)
    configure_probabilities(entries, config)

    assert await qq_http.brush_qq_http(config, state)
    assert captured["json"]["answer_survey"]["pages"] == [
        {
            "id": "p1",
            "questions": [
                {
                    "id": "q1",
                    "type": "chained_selects",
                    "id_list": ["a", "y"],
                    "text_list": ["甲省", "乙市"],
                }
            ],
        }
    ]
