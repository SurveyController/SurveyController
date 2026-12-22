from __future__ import annotations

from types import SimpleNamespace

from surveycore.core.reverse_fill.schema import (
    REVERSE_FILL_STATUS_BLOCKED,
    REVERSE_FILL_STATUS_FALLBACK,
    REVERSE_FILL_STATUS_REVERSE,
    ReverseFillIssue,
)

from CI.unit_tests.app._helpers import assert_attrs, make_rf_plan, make_rf_spec
from software.ui.pages.workbench.reverse_fill import logic


def test_labels_and_supported_excel_paths(tmp_path) -> None:
    for plan, expected in (
        (SimpleNamespace(status=REVERSE_FILL_STATUS_REVERSE), "正常"),
        (SimpleNamespace(status=REVERSE_FILL_STATUS_FALLBACK, fallback_resolved=True), "已处理"),
        (SimpleNamespace(status=REVERSE_FILL_STATUS_FALLBACK, fallback_ready=True), "可回退"),
        (SimpleNamespace(status=REVERSE_FILL_STATUS_BLOCKED), "不支持"),
        (SimpleNamespace(status="custom"), "custom"),
    ):
        assert logic.status_label_for_plan(plan) == expected
    for label, level in (
        ("正常", "success"),
        ("可回退", "warning"),
        ("不支持", "error"),
        ("custom", "info"),
    ):
        assert logic.status_badge_level_for_label(label) == level
    for qtype, label in (
        ("single", "单选题"),
        ("multilevel_dropdown", "多级下拉题"),
        ("Custom", "Custom"),
        ("", ""),
    ):
        assert logic.question_type_label(qtype) == label

    xlsx, txt = tmp_path / "data.xlsx", tmp_path / "data.txt"
    xlsx.write_text("x", encoding="utf-8")
    txt.write_text("x", encoding="utf-8")
    assert logic.is_supported_excel_path(str(xlsx))
    assert not any(
        logic.is_supported_excel_path(p) for p in (str(txt), str(tmp_path / "missing.xlsx"), "")
    )
    urls = [
        SimpleNamespace(toLocalFile=lambda p=p: p)
        for p in (str(xlsx), str(tmp_path / "missing.xlsx"), "")
    ]
    assert logic.iter_supported_drop_paths(urls) == [str(xlsx)]


def test_build_plan_items_preserves_internal_number_with_display_label() -> None:
    spec = make_rf_spec(question_plans=[make_rf_plan(13, "请选择", "dropdown")])
    (item,) = logic.build_plan_items(spec, display_numbers={13: 11})
    assert item.question_label == "第 11 题 请选择"
    assert item.question_num == 13


def test_build_plan_items_and_summary_cover_normal_fallback_blocked_and_empty() -> None:
    normal = make_rf_spec(
        samples=12,
        question_plans=[
            make_rf_plan(
                1, "满意度", "single", column_headers=["1、满意度"], detail="来源列：1、满意度"
            )
        ],
    )
    items = logic.build_plan_items(normal)
    s_norm = logic.build_spec_summary(normal, items)
    assert len(items) == 1
    assert_attrs(
        items[0], dict(question_label="第 1 题 满意度", detail_text="可正常反填", is_issue=False)
    )
    assert_attrs(s_norm, dict(ready_to_start=True, status_level="success", status_title="校验通过"))
    assert "·" not in s_norm.status_title

    fallback = make_rf_spec(
        samples=8,
        question_plans=[
            make_rf_plan(1, "满意度", "single", column_headers=["Q1"]),
            make_rf_plan(
                2, "建议", "text", status=REVERSE_FILL_STATUS_FALLBACK, fallback_ready=True
            ),
        ],
        issues=[
            ReverseFillIssue(2, "建议", "warn", "mapping_missing", "未找到列", "将使用常规配置")
        ],
    )
    s_fb = logic.build_spec_summary(fallback, logic.build_plan_items(fallback))
    assert_attrs(
        s_fb, dict(ready_to_start=True, fallback_count=1, issue_count=1, status_level="warning")
    )
    assert "按常规配置回退" in s_fb.status_title and "·" not in s_fb.status_title

    blocked = make_rf_spec(
        samples=5,
        question_plans=[make_rf_plan(1, "排序", "order", status=REVERSE_FILL_STATUS_BLOCKED)],
        issues=[ReverseFillIssue(1, "排序", "block", "unsupported", "不支持反填", "请先处理")],
    )
    assert_attrs(
        logic.build_spec_summary(blocked),
        dict(
            ready_to_start=False, blocking_count=1, status_level="error", status_detail="不支持反填"
        ),
    )
    assert_attrs(
        logic.build_spec_summary(make_rf_spec(samples=5, available=0, start_row=10)),
        dict(ready_to_start=False, status_level="warning", status_title="没有可用样本"),
    )
