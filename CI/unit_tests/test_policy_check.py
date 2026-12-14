from __future__ import annotations

from pathlib import Path

import pytest

from CI.python_checks.dead_code_check import find_dead_code_issues
from CI.python_checks.policy_check import find_policy_issues


def _write(root: Path, rel: str, content: str) -> Path:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


@pytest.mark.parametrize(
    ("rel", "code", "expected"),
    [
        (
            "software/application/bad.py",
            "from PySide6.QtCore import QObject\n",
            "应用层禁止依赖 Qt 或 UI 模块",
        ),
        (
            "software/network/http/bad.py",
            "import wjx.provider.http_runtime\n",
            "通用网络层禁止反向依赖平台包",
        ),
        (
            "software/integrations/bad.py",
            "from PySide6.QtCore import QObject\n",
            "集成层禁止依赖 Qt 或 UI 模块",
        ),
        (
            "wjx/provider/bad.py",
            "from tencent.provider import http_runtime\n",
            "wjx 平台包禁止跨平台或依赖 UI",
        ),
        (
            "software/core/bad_app.py",
            "from software.application.run_service import RunApplicationService\n",
            "核心层禁止依赖",
        ),
        (
            "software/core/bad_platform.py",
            "from wjx.provider.parser import parse_wjx_survey_definition\n",
            "核心层禁止依赖",
        ),
    ],
)
def test_policy_check_flags_forbidden_imports(
    tmp_path: Path, rel: str, code: str, expected: str
) -> None:
    issues = find_policy_issues(_write(tmp_path, rel, code), root=tmp_path)
    assert len(issues) == 1
    assert expected in issues[0]["message"]


def test_policy_check_flags_ui_middot_and_hardcoded_light_gray(tmp_path: Path) -> None:
    target = _write(
        tmp_path, "software/ui/bad_panel.py", 'LABEL = "进度 · 10%"\nSTYLE = "color: #6B6B6B;"\n'
    )
    issues = find_policy_issues(target, root=tmp_path)
    assert len(issues) == 2
    messages = {item["message"] for item in issues}
    assert any("中点符号" in msg for msg in messages)
    assert any("#6b6b6b" in msg for msg in messages)


def test_policy_check_accepts_clean_files(tmp_path: Path) -> None:
    assert (
        find_policy_issues(
            _write(tmp_path, "software/application/ok.py", "from dataclasses import dataclass\n"),
            root=tmp_path,
        )
        == []
    )
    assert (
        find_policy_issues(
            _write(tmp_path, "software/ui/ok.py", 'LABEL = "已完成 10 / 20 份"\n'), root=tmp_path
        )
        == []
    )


def test_policy_check_allows_any(tmp_path: Path) -> None:
    path = _write(tmp_path, "software/typed.py", "from typing import Any\nvalue: Any\n")
    assert find_policy_issues(path, root=tmp_path) == []


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("value = 1  # type: ignore[arg-type]\n", "禁止忽略类型检查错误"),
        ("value = 1  # pyright: ignore[reportArgumentType]\n", "禁止忽略类型检查错误"),
        ("value = 1  # mypy: ignore-errors\n", "禁止忽略类型检查错误"),
        ("value = 1  # ty: ignore[invalid-argument-type]\n", "禁止忽略类型检查错误"),
    ],
)
def test_policy_check_rejects_type_ignores(tmp_path: Path, code: str, expected: str) -> None:
    issues = find_policy_issues(_write(tmp_path, "software/typed.py", code), root=tmp_path)
    assert any(item["message"] == expected for item in issues)


def test_dead_code_check_flags_unused_defs_and_missing_exports(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "software/sample.py",
        "def _unused_helper() -> int:\n    return 1\n\ndef unused_public() -> int:\n    return 2\n\n"
        "def used_public() -> int:\n    return 3\n\n__all__ = ['used_public', 'ghost_symbol']\n",
    )
    _write(
        tmp_path,
        "software/caller.py",
        "from software.sample import used_public\nX = used_public()\n",
    )
    issues, error = find_dead_code_issues(
        src_roots=[tmp_path / "software"], extra_ref_roots=[], root=tmp_path
    )
    assert error is None
    messages = {item["message"] for item in issues}
    assert any("：_unused_helper" in msg for msg in messages)
    assert any("：unused_public" in msg for msg in messages)
    assert any("：ghost_symbol" in msg for msg in messages)
    assert not any("：used_public" in msg for msg in messages)


def test_dead_code_check_recognizes_pytest_entries_only_in_test_modules(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "CI/unit_tests/conftest.py",
        "import pytest\ndef pytest_configure(): pass\n@pytest.fixture\ndef token(): pass\n",
    )
    _write(
        tmp_path,
        "CI/unit_tests/app/test_panel.py",
        "import pytest\n@pytest.fixture(autouse=True)\ndef clean(): pass\n"
        "def test_panel(token): pass\nasync def test_async(): pass\n"
        "class PanelTests:\n    def test_layout(self): pass\n"
        "class TestEmpty: pass\ndef unused_helper(): pass\n",
    )
    _write(tmp_path, "CI/unit_tests/helpers.py", "def test_helper(): pass\n")
    _write(tmp_path, "software/test_panel.py", "def test_connection(): pass\n")
    issues, error = find_dead_code_issues(src_roots=[tmp_path], extra_ref_roots=[], root=tmp_path)
    assert error is None
    assert {item["message"].rsplit("：", 1)[-1] for item in issues} == {
        "TestEmpty",
        "unused_helper",
        "test_helper",
        "test_connection",
    }
