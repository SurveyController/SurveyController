from __future__ import annotations

import httpx
import pytest

from software.core.ai import runtime as ai_runtime


class AiRuntimeTests:
    @pytest.mark.asyncio
    async def test_agenerate_ai_answer_retries_up_to_three_times_after_initial_try(
        self, monkeypatch
    ) -> None:
        calls: list[int] = []

        async def _raise(*_args, **_kwargs):
            calls.append(1)
            raise httpx.ReadTimeout("临时故障")

        async def _sleep(*_args, **_kwargs):
            return None

        monkeypatch.setattr(ai_runtime, "agenerate_answer", _raise)
        monkeypatch.setattr(ai_runtime.asyncio, "sleep", _sleep)

        try:
            await ai_runtime.generate_ai_answer_with_retry("题目", question_type="fill_blank")
        except ai_runtime.AIRuntimeError as exc:
            assert "临时故障" in str(exc)

        assert len(calls) == 4

    @pytest.mark.asyncio
    async def test_agenerate_ai_answer_does_not_retry_unknown_program_errors(
        self, monkeypatch
    ) -> None:
        calls: list[int] = []

        async def _raise(*_args, **_kwargs):
            calls.append(1)
            raise RuntimeError("programming defect")

        monkeypatch.setattr(ai_runtime, "agenerate_answer", _raise)

        with pytest.raises(ai_runtime.AIRuntimeError) as error:
            await ai_runtime.generate_ai_answer_with_retry("题目", question_type="fill_blank")

        assert "programming defect" in str(error.value)
        assert calls == [1]


@pytest.mark.parametrize(
    ("kind", "answer", "field", "expected"),
    [
        ("single", "2", "selected_indices", (1,)),
        ("dropdown", "1", "selected_indices", (0,)),
        ("multiple", "2||1", "selected_indices", (1, 0)),
        ("scale", "2", "selected_indices", (1,)),
        ("score", "1", "selected_indices", (0,)),
        ("matrix", "1||2", "matrix_indices", (0, 1)),
        ("order", "2||1", "selected_indices", (1, 0)),
        ("slider", "25", "slider_value", 25),
        ("text", "教师", "text_values", ("教师",)),
        ("multi_text", '["教师", "三年"]', "text_values", ("教师", "三年")),
    ],
)
async def test_core_generator_uses_application_provider(monkeypatch, kind, answer, field, expected):
    from surveycore.core.questions.config import QuestionEntry, configure_probabilities
    from surveycore.providers.contracts import SurveyQuestionMeta

    from software.core.task import ExecutionConfig, ExecutionState
    from wjx.provider.answering_builders import build_answer_action

    calls = []

    async def generate(prompt, **kwargs):
        calls.append(kwargs["question_type"])
        return answer

    monkeypatch.setattr(ai_runtime, "agenerate_answer", generate)
    q = SurveyQuestionMeta(
        num=1,
        title="问题",
        options=2,
        option_texts=["甲", "乙"],
        rows=2,
        text_inputs=2 if kind == "multi_text" else 1,
    )
    config = ExecutionConfig(questions_metadata={1: q})
    entry = QuestionEntry(kind, [1, 1], question_num=1, option_count=2, rows=2, ai_enabled=True)
    configure_probabilities([entry], ctx=config, reliability_mode_enabled=False)
    action = await build_answer_action(None, q, ExecutionState(config=config), psycho_plan=None)
    assert action is not None and getattr(action, field) == expected
    assert calls == [{"text": "fill_blank", "multi_text": "multi_fill_blank"}.get(kind, kind)]


async def test_invalid_ai_index_is_rejected_without_random_fallback():
    from surveycore.providers.contracts import SurveyQuestionMeta

    from software.core.task import ExecutionConfig, ExecutionState
    from wjx.provider.answering_builders import build_answer_action

    config = ExecutionConfig(
        question_config_index_map={1: ("single", 0)},
        ai_question_nums={1},
        answer_generator=lambda *args, **kwargs: "3",
    )
    q = SurveyQuestionMeta(num=1, title="问题", option_texts=["甲", "乙"])
    with pytest.raises(ai_runtime.AIRuntimeError, match="第1题"):
        await build_answer_action(None, q, ExecutionState(config=config), psycho_plan=None)
