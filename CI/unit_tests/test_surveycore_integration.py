from __future__ import annotations

import json
import threading
from collections import deque
from pathlib import Path

import pytest
from openpyxl import Workbook
from surveycore.core.questions.default_builder import build_default_question_entries
from surveycore.core.questions.distribution import (
    record_pending_distribution_choice,
    resolve_distribution_probabilities,
)
from surveycore.core.questions.normalization import configure_probabilities
from surveycore.core.questions.schema import QuestionEntry
from surveycore.core.reverse_fill.schema import (
    REVERSE_FILL_FORMAT_WJX_SEQUENCE,
    REVERSE_FILL_KIND_TEXT,
    REVERSE_FILL_STATUS_REVERSE,
    ReverseFillAnswer,
    ReverseFillSampleRow,
    ReverseFillSpec,
)
from surveycore.providers.answering import AnswerAction
from surveycore.providers.answering.recording import record_answer_action
from surveycore.providers.contracts import build_survey_definition
from surveycore.wjx.provider.html_parser import parse_survey_questions_from_html

from software.core.config.codec import deserialize_runtime_config, serialize_runtime_config
from software.core.config.schema import RuntimeConfig
from software.core.engine.run_stop_policy import RunStopPolicy
from software.core.questions.text_values import (
    has_ai_option_fill_text,
    resolve_option_fill_text_from_config,
)
from software.core.reverse_fill.validation import build_reverse_fill_spec
from software.core.task import ExecutionConfig, ExecutionState, ProxyLease


def test_library_parser_output_survives_application_config_and_reverse_fill(tmp_path: Path) -> None:
    html = (
        '<div id="divQuestion"><fieldset>'
        '<div topic="1" id="div1" type="3"><div class="topichtml">1. 使用频率</div>'
        '<div class="ui-controlgroup"><div><span class="label">每天</span></div><div><span class="label">每周</span></div></div></div>'
        '<div topic="2" id="div2" type="1"><div class="topichtml">2. 职业</div><input type="text" /></div>'
        "</fieldset></div>"
    )
    questions = build_survey_definition(
        "wjx", "日常调查", parse_survey_questions_from_html(html)
    ).questions
    entries = build_default_question_entries(questions)
    entries[1].ai_enabled = True
    config = RuntimeConfig(
        url="https://www.wjx.cn/vm/offline.aspx",
        questions_info=questions,
        question_entries=entries,
        target=1,
        random_ip_enabled=True,
        proxy_source="custom",
        custom_proxy_api="https://proxy.example.test/api",
        answer_datetime_window=("2026-10-12 09:00:00", "2026-10-12 10:00:00"),
    )
    restored = deserialize_runtime_config(json.loads(json.dumps(serialize_runtime_config(config))))
    assert [(q.num, q.title) for q in restored.questions_info or []] == [
        (1, "使用频率"),
        (2, "职业"),
    ]
    assert restored.questions_info is not None
    assert restored.questions_info[0].option_texts == ["每天", "每周"]
    assert [e.question_type for e in restored.question_entries] == ["single", "text"]
    assert restored.question_entries[1].ai_enabled and restored.random_ip_enabled
    assert restored.custom_proxy_api == "https://proxy.example.test/api"
    assert restored.answer_datetime_window == config.answer_datetime_window

    wb = Workbook()
    wb.active.append(["序号", "1、使用频率", "2、职业"])
    wb.active.append([1, 2, "教师"])
    source = tmp_path / "sample.xlsx"
    wb.save(source)
    wb.close()
    spec = build_reverse_fill_spec(
        source_path=str(source),
        survey_provider=restored.survey_provider,
        questions_info=restored.questions_info or [],
        question_entries=restored.question_entries,
        selected_format=REVERSE_FILL_FORMAT_WJX_SEQUENCE,
        target_num=restored.target,
    )
    assert (
        spec.blocking_issue_count == 0
        and [p.status for p in spec.question_plans] == [REVERSE_FILL_STATUS_REVERSE] * 2
    )
    assert (
        spec.samples[0].answers[1].choice_index == 1
        and spec.samples[0].answers[2].text_value == "教师"
    )


def test_library_answers_commit_shared_samples_and_keep_application_proxy_state() -> None:
    lease = ProxyLease(address="http://127.0.0.1:8123", source="custom")
    spec = ReverseFillSpec(
        source_path="offline.xlsx",
        selected_format=REVERSE_FILL_FORMAT_WJX_SEQUENCE,
        detected_format=REVERSE_FILL_FORMAT_WJX_SEQUENCE,
        start_row=1,
        total_samples=2,
        available_samples=2,
        target_num=2,
        samples=[
            ReverseFillSampleRow(
                data_row_number=r,
                worksheet_row_number=r + 1,
                answers={2: ReverseFillAnswer(2, REVERSE_FILL_KIND_TEXT, text_value=t)},
            )
            for r, t in [(1, "第一份"), (2, "第二份")]
        ],
    )
    config = ExecutionConfig(
        target_num=2,
        random_proxy_ip_enabled=True,
        proxy_source="custom",
        proxy_ip_pool=deque([lease]),
        answer_datetime_window_ms=(1000, 2000),
        reverse_fill_spec=spec,
    )
    configure_probabilities(
        [
            QuestionEntry(
                "single", [75, 25], option_count=2, question_num=1, distribution_mode="custom"
            )
        ],
        config,
        reliability_mode_enabled=False,
    )
    assert config.single_prob == [[0.75, 0.25]] and config.question_strict_ratio_map == {1: True}
    assert (
        config.answer_datetime_window_ms == (1000, 2000)
        and next(iter(config.proxy_ip_pool)).address == lease.address
    )

    state = ExecutionState(config=config)
    state.initialize_reverse_fill_runtime()
    worker = threading.current_thread().name
    state.mark_proxy_in_use(worker, lease)
    policy, stop, recorded = RunStopPolicy(config, state), threading.Event(), []

    for idx, sel in [(0, 0), (1, 1)]:
        assert state.reserve_joint_sample(2, worker) == idx
        acquired = state.acquire_reverse_fill_sample(worker)
        assert acquired.sample is not None and acquired.sample.data_row_number == idx + 1
        record_answer_action(
            state,
            AnswerAction(
                question_num=1,
                kind="choice",
                record_type="single",
                selected_indices=(sel,),
                pending_distribution_choices=((sel, 2, None),),
            ),
            record_answer_fn=lambda n, k, **v: recorded.append((n, k, v)),
            record_pending_distribution_choice_fn=record_pending_distribution_choice,
            default_fill_text="已填写",
        )
        assert state.snapshot_distribution_stats("q:1", 2)[0] == idx
        assert policy.record_success(stop, thread_name=worker) is (idx == 1)
        if idx == 0:
            corrected = resolve_distribution_probabilities(config.single_prob[0], 2, state, 1)
            assert corrected[0] < 0.75 and corrected[1] > 0.25 and not stop.is_set()

    assert [a[2]["selected_indices"] for a in recorded] == [[0], [1]]
    assert state.snapshot_distribution_stats("q:1", 2) == (
        2,
        [1, 1],
    ) and state.joint_committed_sample_indexes == {0, 1}
    assert (
        state.reverse_fill_runtime is not None
        and state.reverse_fill_runtime.committed_row_numbers == {1, 2}
    )
    with state.lock:
        assert state.active_proxy_addresses_locked() == {lease.address}
    assert state.release_proxy_in_use(worker) == lease
    with state.lock:
        assert state.active_proxy_addresses_locked() == set()
    assert state.get_terminal_stop_snapshot()[0] == "target_reached"
    with pytest.raises(AttributeError, match=r"state\.config\.proxy_source"):
        state.proxy_source = "default"


def test_application_target_counts_successful_submissions_after_failures() -> None:
    config = ExecutionConfig(target_num=3, fail_threshold=5)
    state = ExecutionState(config=config)
    policy, stop = RunStopPolicy(config, state), threading.Event()
    assert policy.record_success(stop) is False and policy.record_failure(stop) is False
    assert (state.cur_num, state.cur_fail) == (1, 1) and not stop.is_set()
    assert (
        policy.record_success(stop) is False
        and (state.cur_num, state.cur_fail) == (2, 0)
        and not stop.is_set()
    )
    assert policy.record_success(stop) is True and state.cur_num == 3 and stop.is_set()
    assert policy.record_success(stop) is True and state.cur_num == 3


@pytest.mark.asyncio
async def test_option_fill_candidates_survive_config_and_use_application_ai_cache(
    monkeypatch,
) -> None:
    saved = RuntimeConfig(
        question_entries=[
            QuestionEntry(
                "single",
                [0, 100, 0],
                option_count=3,
                question_num=1,
                option_fill_texts=["旧答案", ["候选", " __AI_FILL__ "], None],
            )
        ]
    )
    payload = json.loads(json.dumps(serialize_runtime_config(saved)))
    restored = deserialize_runtime_config(payload)
    assert restored.question_entries[0].option_fill_texts == [
        "旧答案",
        ["候选", " __AI_FILL__ "],
        None,
    ]
    assert has_ai_option_fill_text(restored.question_entries[0].option_fill_texts)

    config = ExecutionConfig()
    configure_probabilities(restored.question_entries, config)
    fills, state = config.single_option_fill_texts[0], ExecutionState(config=config)
    state.set_ai_option_fill_prefill_answers("slot", {(1, 1): "AI 答案"})
    monkeypatch.setattr("surveycore.core.questions.utils.random.choice", lambda choices: choices[1])
    assert await resolve_option_fill_text_from_config(fills, 0) == "旧答案"
    assert (
        await resolve_option_fill_text_from_config(
            fills, 1, question_number=1, thread_name="slot", ctx=state
        )
        == "AI 答案"
    )
    assert await resolve_option_fill_text_from_config(fills, 2) is None
    payload["question_entries"][0]["option_fill_texts"] = [[42]]
    with pytest.raises(ValueError, match=r"option_fill_texts\[0\]"):
        deserialize_runtime_config(payload)
