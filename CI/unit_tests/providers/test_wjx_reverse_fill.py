from __future__ import annotations

import threading
from pathlib import Path

import pytest
from openpyxl import Workbook
from surveycore.core.questions.schema import QuestionEntry
from surveycore.core.reverse_fill.schema import (
    REVERSE_FILL_FORMAT_WJX_SEQUENCE,
    REVERSE_FILL_FORMAT_WJX_TEXT,
    REVERSE_FILL_STATUS_BLOCKED,
    REVERSE_FILL_STATUS_FALLBACK,
    REVERSE_FILL_STATUS_REVERSE,
)

from software.app.config import DEFAULT_FILL_TEXT
from software.core.config.schema import RuntimeConfig
from software.core.reverse_fill.validation import (
    ReverseFillValidationCancelled,
    build_enabled_reverse_fill_spec,
    build_reverse_fill_spec,
)

_SINGLE_Q: list[dict[str, object]] = [
    {"num": 1, "title": "单选题", "type_code": "3", "option_texts": ["选项1", "选项2"]}
]


def _write_xlsx(tmp_path: Path, rows: list[list[object]]) -> str:
    wb = Workbook()
    ws = wb.active
    for row in rows:
        ws.append(list(row))
    path = tmp_path / "sample.xlsx"
    wb.save(path)
    wb.close()
    return str(path)


def _build(
    tmp_path: Path,
    rows: list[list[object]],
    *,
    questions_info: list[dict] | None = None,
    question_entries: list[QuestionEntry] | None = None,
    selected_format: str = REVERSE_FILL_FORMAT_WJX_SEQUENCE,
    start_row: int = 1,
    target_num: int = 0,
    **extra,
):
    return build_reverse_fill_spec(
        source_path=_write_xlsx(tmp_path, rows),
        survey_provider="wjx",
        questions_info=questions_info if questions_info is not None else _SINGLE_Q,
        question_entries=question_entries or [],
        selected_format=selected_format,
        start_row=start_row,
        target_num=target_num,
        **extra,
    )


def test_build_reverse_fill_spec_reports_progress_phases(tmp_path: Path) -> None:
    progress: list[tuple[str, int, int]] = []
    _build(
        tmp_path,
        [["序号", "1、单选题"], [1, 1], [2, 2]],
        target_num=2,
        progress_callback=lambda s, c, t: progress.append((s, c, t)),
    )
    assert progress[0] == ("reading", 0, 0)
    assert ("preparing", 2, 2) in progress
    assert ("questions", 1, 1) in progress
    assert ("samples", 2, 2) in progress
    assert progress[-1] == ("complete", 1, 1)


def test_build_reverse_fill_spec_can_cancel_during_sample_validation(tmp_path: Path) -> None:
    cancel_event = threading.Event()
    with pytest.raises(ReverseFillValidationCancelled, match="反填预检已取消"):
        _build(
            tmp_path,
            [["序号", "1、单选题"], [1, 1], [2, 2]],
            target_num=2,
            progress_callback=lambda stage, _c, _t: (
                cancel_event.set() if stage == "samples" else None
            ),
            cancellation_check=cancel_event.is_set,
        )


def test_build_reverse_fill_spec_parses_supported_answers(tmp_path: Path) -> None:
    spec = _build(
        tmp_path,
        [
            ["序号", "1、单选题", "2、姓名", "3、字段A", "3、字段B", "4、外观", "4、功能"],
            [1, 2, "张三", "甲", "乙", 1, 2],
        ],
        questions_info=[
            {
                "num": 1,
                "title": "单选题",
                "type_code": "3",
                "option_texts": ["选项1", "选项2", "选项3"],
            },
            {"num": 2, "title": "姓名", "type_code": "1"},
            {
                "num": 3,
                "title": "多项填空",
                "type_code": "1",
                "is_multi_text": True,
                "text_input_labels": ["字段A", "字段B"],
            },
            {
                "num": 4,
                "title": "矩阵题",
                "type_code": "6",
                "row_texts": ["外观", "功能"],
                "option_texts": ["差", "中", "好"],
            },
        ],
        target_num=1,
    )
    assert spec.selected_format == REVERSE_FILL_FORMAT_WJX_SEQUENCE
    assert spec.blocking_issue_count == 0
    assert [plan.status for plan in spec.question_plans] == [REVERSE_FILL_STATUS_REVERSE] * 4
    ans = spec.samples[0].answers
    assert (
        ans[1].choice_index,
        ans[2].text_value,
        ans[3].text_values,
        ans[4].matrix_choice_indexes,
    ) == (1, "张三", ["甲", "乙"], [0, 1])


def test_build_reverse_fill_spec_blocks_unsupported_composite_value(tmp_path: Path) -> None:
    spec = _build(
        tmp_path,
        [["序号", "1、单选题"], [1, "其他〖无〗"]],
        selected_format=REVERSE_FILL_FORMAT_WJX_TEXT,
        target_num=1,
    )
    assert spec.blocking_issue_count == 1
    assert spec.question_plans[0].status == REVERSE_FILL_STATUS_BLOCKED
    assert spec.issues[0].category == "unsupported_value"


def test_build_reverse_fill_spec_uses_available_samples_as_target_when_not_provided(
    tmp_path: Path,
) -> None:
    spec = _build(tmp_path, [["序号", "1、单选题"], [1, 1], [2, 2], [3, 1]], start_row=2)
    assert (spec.available_samples, spec.target_num) == (2, 2)


def test_build_reverse_fill_spec_blocks_when_start_row_has_no_remaining_samples(
    tmp_path: Path,
) -> None:
    spec = _build(tmp_path, [["序号", "1、单选题"], [1, 1]], start_row=2)
    assert spec.blocking_issue_count == 1
    assert spec.issues[0].category == "sample_empty"


@pytest.mark.parametrize(
    ("text", "expected_resolved"), [("手动配置值", True), (DEFAULT_FILL_TEXT, False)]
)
def test_build_reverse_fill_spec_fallback_resolution_state(
    tmp_path: Path, text: str, expected_resolved: bool
) -> None:
    spec = _build(
        tmp_path,
        [["序号", "1、姓名", "1、姓名补列"], [1, "张三", "李四"]],
        questions_info=[{"num": 1, "title": "姓名", "type_code": "1"}],
        question_entries=[
            QuestionEntry(
                question_type="text",
                probabilities=[1.0],
                texts=[text],
                question_num=1,
                question_title="姓名",
            )
        ],
        selected_format=REVERSE_FILL_FORMAT_WJX_TEXT,
    )
    plan = spec.question_plans[0]
    assert plan.status == "fallback_config"
    assert plan.fallback_ready
    assert bool(plan.fallback_resolved) is expected_resolved


def test_build_reverse_fill_spec_marks_order_as_auto_handled_unsupported(tmp_path: Path) -> None:
    spec = _build(
        tmp_path,
        [["序号", "1、排序题"], [1, "1→2→3"]],
        questions_info=[
            {"num": 1, "title": "排序题", "type_code": "11", "option_texts": ["A", "B", "C"]}
        ],
        selected_format=REVERSE_FILL_FORMAT_WJX_TEXT,
    )
    assert spec.blocking_issue_count == 0
    assert spec.question_plans[0].status == REVERSE_FILL_STATUS_BLOCKED
    assert (spec.issues[0].category, spec.issues[0].severity) == ("auto_handled", "warn")
    assert "自动按常规逻辑处理" in spec.issues[0].suggestion


def test_build_enabled_reverse_fill_spec_raises_human_readable_blocking_message(
    tmp_path: Path,
) -> None:
    cfg = RuntimeConfig(
        survey_provider="wjx",
        reverse_fill_enabled=True,
        reverse_fill_source_path=_write_xlsx(tmp_path, [["序号", "1、单选题"], [1, "其他〖无〗"]]),
        reverse_fill_format=REVERSE_FILL_FORMAT_WJX_TEXT,
        reverse_fill_start_row=1,
    )
    with pytest.raises(ValueError, match="反填配置校验失败") as ctx:
        build_enabled_reverse_fill_spec(cfg, questions_info=[*_SINGLE_Q], question_entries=[])
    assert "第 1 题" in str(ctx.value) and "无法匹配选项" in str(ctx.value)


def test_build_enabled_reverse_fill_spec_allows_warn_only_fallback_plan(tmp_path: Path) -> None:
    spec = build_enabled_reverse_fill_spec(
        RuntimeConfig(
            survey_provider="wjx",
            reverse_fill_enabled=True,
            reverse_fill_source_path=_write_xlsx(tmp_path, [["序号", "1、所在地区"], [1, "上海"]]),
            reverse_fill_format=REVERSE_FILL_FORMAT_WJX_TEXT,
            reverse_fill_start_row=1,
        ),
        questions_info=[{"num": 1, "title": "所在地区", "type_code": "1", "is_location": True}],
        question_entries=[
            QuestionEntry(
                question_type="text",
                probabilities=[1.0],
                texts=["上海"],
                question_num=1,
                question_title="所在地区",
                is_location=True,
            )
        ],
    )
    assert spec is not None
    assert spec.blocking_issue_count == 0
    assert spec.question_plans[0].status == REVERSE_FILL_STATUS_FALLBACK
    assert spec.question_plans[0].fallback_ready


@pytest.mark.parametrize("enabled", [False, True])
def test_build_enabled_reverse_fill_spec_enabled_flag_and_target(
    tmp_path: Path, enabled: bool
) -> None:
    spec = build_enabled_reverse_fill_spec(
        RuntimeConfig(
            survey_provider="wjx",
            reverse_fill_enabled=enabled,
            reverse_fill_source_path=_write_xlsx(
                tmp_path, [["序号", "1、单选题"], [1, 1], [2, 2], [3, 1]]
            ),
            reverse_fill_format=REVERSE_FILL_FORMAT_WJX_SEQUENCE,
            reverse_fill_start_row=1,
            target=2,
        ),
        questions_info=[*_SINGLE_Q],
        question_entries=[],
    )
    if enabled:
        assert spec is not None and spec.target_num == 2
    else:
        assert spec is None
