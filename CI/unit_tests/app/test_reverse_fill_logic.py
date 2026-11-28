from __future__ import annotations

from types import SimpleNamespace

from surveycore.core.reverse_fill.schema import (
    REVERSE_FILL_FORMAT_AUTO,
    REVERSE_FILL_STATUS_BLOCKED,
    REVERSE_FILL_STATUS_FALLBACK,
    REVERSE_FILL_STATUS_REVERSE,
    ReverseFillIssue,
    ReverseFillQuestionPlan,
    ReverseFillSpec,
)
from software.ui.pages.workbench.reverse_fill import logic


class ReverseFillLogicTests:
    def test_status_and_question_type_labels_cover_known_and_unknown_values(self) -> None:
        assert (
            logic.status_label_for_plan(SimpleNamespace(status=REVERSE_FILL_STATUS_REVERSE))
            == "正常"
        )
        assert (
            logic.status_label_for_plan(
                SimpleNamespace(status=REVERSE_FILL_STATUS_FALLBACK, fallback_resolved=True)
            )
            == "已处理"
        )
        assert (
            logic.status_label_for_plan(
                SimpleNamespace(status=REVERSE_FILL_STATUS_FALLBACK, fallback_ready=True)
            )
            == "可回退"
        )
        assert (
            logic.status_label_for_plan(SimpleNamespace(status=REVERSE_FILL_STATUS_BLOCKED))
            == "不支持"
        )
        assert logic.status_label_for_plan(SimpleNamespace(status="custom")) == "custom"
        assert logic.status_badge_level_for_label("正常") == "success"
        assert logic.status_badge_level_for_label("可回退") == "warning"
        assert logic.status_badge_level_for_label("不支持") == "error"
        assert logic.status_badge_level_for_label("custom") == "info"
        assert logic.question_type_label("single") == "单选题"
        assert logic.question_type_label("multilevel_dropdown") == "多级下拉题"
        assert logic.question_type_label("Custom") == "Custom"
        assert logic.question_type_label("") == ""

    def test_supported_excel_path_requires_existing_xlsx_file(self, tmp_path) -> None:
        xlsx = tmp_path / "data.xlsx"
        txt = tmp_path / "data.txt"
        xlsx.write_text("x", encoding="utf-8")
        txt.write_text("x", encoding="utf-8")

        assert logic.is_supported_excel_path(str(xlsx))
        assert not logic.is_supported_excel_path(str(txt))
        assert not logic.is_supported_excel_path(str(tmp_path / "missing.xlsx"))
        assert not logic.is_supported_excel_path("")

    def test_build_plan_rows_merges_plan_details_issues_and_global_issue(self) -> None:
        spec = ReverseFillSpec(
            source_path="demo.xlsx",
            selected_format=REVERSE_FILL_FORMAT_AUTO,
            detected_format=REVERSE_FILL_FORMAT_AUTO,
            start_row=2,
            total_samples=3,
            available_samples=2,
            target_num=2,
            question_plans=[
                ReverseFillQuestionPlan(
                    question_num=1,
                    title="满意度",
                    question_type="single",
                    status=REVERSE_FILL_STATUS_REVERSE,
                    column_headers=["Q1"],
                    detail="已匹配",
                ),
                ReverseFillQuestionPlan(
                    question_num=2,
                    title="说明",
                    question_type="text",
                    status=REVERSE_FILL_STATUS_FALLBACK,
                    column_headers=[],
                    detail="",
                    fallback_ready=True,
                ),
            ],
            issues=[
                ReverseFillIssue(1, "满意度", "warn", "choice", "选项缺失", "补齐选项"),
                ReverseFillIssue(2, "说明", "warn", "auto_handled", "已自动处理", "不用处理"),
                ReverseFillIssue(0, "全局", "block", "format", "格式不支持", "换文件"),
            ],
        )

        rows = logic.build_plan_rows(spec)

        assert rows[0] == ["1", "单选题", "正常", "Q1", "已匹配\n选项缺失", "补齐选项"]
        assert rows[1][0:3] == ["2", "填空题", "可回退"]
        assert rows[2] == ["全局", "format", "不支持", "无", "格式不支持", "换文件"]
        assert logic.actionable_issue_question_nums(spec) == [1]

    def test_iter_supported_drop_paths_filters_non_excel_urls(self, tmp_path) -> None:
        xlsx = tmp_path / "ok.xlsx"
        xlsx.write_text("x", encoding="utf-8")

        urls = [
            SimpleNamespace(toLocalFile=lambda: str(xlsx)),
            SimpleNamespace(toLocalFile=lambda: str(tmp_path / "missing.xlsx")),
            SimpleNamespace(toLocalFile=lambda: ""),
        ]

        assert logic.iter_supported_drop_paths(urls) == [str(xlsx)]

    def test_build_plan_items_and_summary_cover_normal_fallback_blocked_and_empty(self) -> None:
        normal_spec = ReverseFillSpec(
            source_path="demo.xlsx",
            selected_format=REVERSE_FILL_FORMAT_AUTO,
            detected_format=REVERSE_FILL_FORMAT_AUTO,
            start_row=1,
            total_samples=12,
            available_samples=12,
            target_num=12,
            question_plans=[
                ReverseFillQuestionPlan(
                    question_num=1,
                    title="满意度",
                    question_type="single",
                    status=REVERSE_FILL_STATUS_REVERSE,
                    column_headers=["1、满意度"],
                    detail="来源列：1、满意度",
                )
            ],
            issues=[],
        )
        normal_items = logic.build_plan_items(normal_spec)
        normal_summary = logic.build_spec_summary(normal_spec, normal_items)

        assert len(normal_items) == 1
        assert normal_items[0].question_label == "第 1 题 满意度"
        assert normal_items[0].detail_text == "可正常反填"
        assert normal_items[0].is_issue is False
        assert normal_summary.ready_to_start is True
        assert normal_summary.status_level == "success"
        assert normal_summary.status_title == "校验通过"
        assert "·" not in normal_summary.status_title

        fallback_spec = ReverseFillSpec(
            source_path="demo.xlsx",
            selected_format=REVERSE_FILL_FORMAT_AUTO,
            detected_format=REVERSE_FILL_FORMAT_AUTO,
            start_row=1,
            total_samples=8,
            available_samples=8,
            target_num=8,
            question_plans=[
                ReverseFillQuestionPlan(
                    question_num=1,
                    title="满意度",
                    question_type="single",
                    status=REVERSE_FILL_STATUS_REVERSE,
                    column_headers=["Q1"],
                ),
                ReverseFillQuestionPlan(
                    question_num=2,
                    title="建议",
                    question_type="text",
                    status=REVERSE_FILL_STATUS_FALLBACK,
                    column_headers=[],
                    fallback_ready=True,
                ),
            ],
            issues=[
                ReverseFillIssue(2, "建议", "warn", "mapping_missing", "未找到列", "将使用常规配置")
            ],
        )
        fallback_items = logic.build_plan_items(fallback_spec)
        fallback_summary = logic.build_spec_summary(fallback_spec, fallback_items)

        assert fallback_summary.ready_to_start is True
        assert fallback_summary.fallback_count == 1
        assert fallback_summary.issue_count == 1
        assert fallback_summary.status_level == "warning"
        assert "按常规配置回退" in fallback_summary.status_title
        assert "·" not in fallback_summary.status_title

        blocked_spec = ReverseFillSpec(
            source_path="demo.xlsx",
            selected_format=REVERSE_FILL_FORMAT_AUTO,
            detected_format=REVERSE_FILL_FORMAT_AUTO,
            start_row=1,
            total_samples=5,
            available_samples=5,
            target_num=5,
            question_plans=[
                ReverseFillQuestionPlan(
                    question_num=1,
                    title="排序",
                    question_type="order",
                    status=REVERSE_FILL_STATUS_BLOCKED,
                    column_headers=[],
                )
            ],
            issues=[ReverseFillIssue(1, "排序", "block", "unsupported", "不支持反填", "请先处理")],
        )
        blocked_summary = logic.build_spec_summary(blocked_spec)
        assert blocked_summary.ready_to_start is False
        assert blocked_summary.blocking_count == 1
        assert blocked_summary.status_level == "error"
        assert blocked_summary.status_detail == "不支持反填"

        empty_spec = ReverseFillSpec(
            source_path="demo.xlsx",
            selected_format=REVERSE_FILL_FORMAT_AUTO,
            detected_format=REVERSE_FILL_FORMAT_AUTO,
            start_row=10,
            total_samples=5,
            available_samples=0,
            target_num=0,
            question_plans=[],
            issues=[],
        )
        empty_summary = logic.build_spec_summary(empty_spec)
        assert empty_summary.ready_to_start is False
        assert empty_summary.status_level == "warning"
        assert empty_summary.status_title == "没有可用样本"
