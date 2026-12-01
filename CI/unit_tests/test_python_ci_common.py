from __future__ import annotations

from pathlib import Path

import pytest

from CI.python_checks import common
from CI.python_checks.comment_check import find_comment_issues


def test_window_smoke_uses_offscreen_qt_platform() -> None:
    assert common.make_window_smoke_env()["QT_QPA_PLATFORM"] == "offscreen"


def test_run_unicode_escape_check_reports_ci_unicode_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ci_dir = tmp_path / "CI"
    ci_dir.mkdir()
    source_path = ci_dir / "demo.py"
    escaped = "\\" + "u4e2d" + "\\" + "u6587"
    source_path.write_text(f'value = "{escaped}"\n', encoding="utf-8")

    monkeypatch.setattr(common, "UNICODE_ESCAPE_SCAN_ROOTS", (ci_dir,))
    issues = common.run_unicode_escape_check([ci_dir])

    assert len(issues) == 1
    assert all(item["phase"] == "unicode-escape" for item in issues)
    assert all(item["path"] == common.format_path(source_path) for item in issues)


def test_run_unicode_escape_check_skips_non_ci_targets(tmp_path: Path, monkeypatch) -> None:
    software_dir = tmp_path / "software"
    software_dir.mkdir()
    source_path = software_dir / "demo.py"
    escaped = "\\" + "u4e2d" + "\\" + "u6587"
    source_path.write_text(f'value = "{escaped}"\n', encoding="utf-8")

    monkeypatch.setattr(common, "UNICODE_ESCAPE_SCAN_ROOTS", (tmp_path / "CI",))
    issues = common.run_unicode_escape_check([software_dir])

    assert issues == []


@pytest.mark.parametrize("suffix", [".py", ".pyi", ".pyw"])
def test_find_comment_issues_reports_all_comment_tokens(tmp_path: Path, suffix: str) -> None:
    source_path = tmp_path / f"demo{suffix}"
    source_path.write_text(
        "#!/usr/bin/env python\n"
        "# coding: utf-8\n"
        "# 独立注释\n"
        "value = 1  # 行尾注释\n"
        "other = 2  # type: ignore[assignment]\n"
        "# ruff: noqa\n"
        'text = f"""{value  # 插值内注释\n'
        '}"""\n',
        encoding="utf-8",
    )

    issues = find_comment_issues(source_path)

    assert [(issue["row"], issue["column"]) for issue in issues] == [
        (1, 1),
        (2, 1),
        (3, 1),
        (4, 12),
        (5, 12),
        (6, 1),
        (7, 20),
    ]
    assert all(issue["path"] == source_path for issue in issues)


def test_find_comment_issues_ignores_hashes_in_strings(tmp_path: Path) -> None:
    source_path = tmp_path / "demo.py"
    source_path.write_text(
        '"""多行文档字符串\n# 普通文本\n"""\n'
        'color = "#ffffff"\n'
        "value = f\"# {color.removeprefix('#')}\"\n",
        encoding="utf-8",
    )

    assert find_comment_issues(source_path) == []
