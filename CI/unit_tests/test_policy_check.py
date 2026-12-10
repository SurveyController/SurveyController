from __future__ import annotations

from pathlib import Path

from CI.python_checks.dead_code_check import find_dead_code_issues
from CI.python_checks.policy_check import find_policy_issues


def _write(root: Path, rel: str, content: str) -> Path:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def test_policy_check_flags_application_ui_import(tmp_path: Path) -> None:
    target = _write(tmp_path, "software/application/bad.py", "from PySide6.QtCore import QObject\n")
    issues = find_policy_issues(target, root=tmp_path)
    assert len(issues) == 1
    assert "应用层禁止依赖 Qt 或 UI 模块" in issues[0]["message"]


def test_policy_check_flags_network_platform_import(tmp_path: Path) -> None:
    target = _write(tmp_path, "software/network/http/bad.py", "import wjx.provider.http_runtime\n")
    issues = find_policy_issues(target, root=tmp_path)
    assert len(issues) == 1
    assert "通用网络层禁止反向依赖平台包" in issues[0]["message"]


def test_policy_check_flags_cross_platform_import(tmp_path: Path) -> None:
    target = _write(tmp_path, "wjx/provider/bad.py", "from tencent.provider import http_runtime\n")
    issues = find_policy_issues(target, root=tmp_path)
    assert len(issues) == 1
    assert "wjx 平台包禁止跨平台或依赖 UI" in issues[0]["message"]


def test_policy_check_flags_browser_automation_import(tmp_path: Path) -> None:
    target = _write(tmp_path, "software/providers/bad.py", "import playwright.sync_api\n")
    issues = find_policy_issues(target, root=tmp_path)
    assert len(issues) == 1
    assert "禁止引入浏览器自动化依赖" in issues[0]["message"]


def test_policy_check_flags_ui_middot_and_hardcoded_light_gray(tmp_path: Path) -> None:
    target = _write(
        tmp_path,
        "software/ui/bad_panel.py",
        'LABEL = "进度 · 10%"\nSTYLE = "color: #6B6B6B;"\n',
    )
    issues = find_policy_issues(target, root=tmp_path)
    assert len(issues) == 2
    messages = {item["message"] for item in issues}
    assert any("中点符号" in msg for msg in messages)
    assert any("#6b6b6b" in msg for msg in messages)


def test_policy_check_accepts_clean_files(tmp_path: Path) -> None:
    app_file = _write(tmp_path, "software/application/ok.py", "from dataclasses import dataclass\n")
    ui_file = _write(tmp_path, "software/ui/ok.py", 'LABEL = "已完成 10 / 20 份"\n')
    assert find_policy_issues(app_file, root=tmp_path) == []
    assert find_policy_issues(ui_file, root=tmp_path) == []


def test_policy_check_flags_core_reverse_dependencies(tmp_path: Path) -> None:
    app_import = _write(
        tmp_path,
        "software/core/bad_app.py",
        "from software.application.run_service import RunApplicationService\n",
    )
    platform_import = _write(
        tmp_path,
        "software/core/bad_platform.py",
        "from wjx.provider.parser import parse_wjx_survey_definition\n",
    )
    app_issues = find_policy_issues(app_import, root=tmp_path)
    platform_issues = find_policy_issues(platform_import, root=tmp_path)
    assert len(app_issues) == 1
    assert "核心层禁止依赖" in app_issues[0]["message"]
    assert len(platform_issues) == 1
    assert "核心层禁止依赖" in platform_issues[0]["message"]


def test_dead_code_check_flags_unused_defs_and_missing_exports(tmp_path: Path) -> None:
    src_dir = tmp_path / "software"
    _write(
        tmp_path,
        "software/sample.py",
        (
            "def _unused_helper() -> int:\n"
            "    return 1\n\n"
            "def unused_public() -> int:\n"
            "    return 2\n\n"
            "def used_public() -> int:\n"
            "    return 3\n\n"
            "__all__ = ['used_public', 'ghost_symbol']\n"
        ),
    )
    _write(
        tmp_path,
        "software/caller.py",
        "from software.sample import used_public\nX = used_public()\n",
    )
    issues, error = find_dead_code_issues(src_roots=[src_dir], extra_ref_roots=[], root=tmp_path)
    assert error is None
    messages = {item["message"] for item in issues}
    assert any("：_unused_helper" in msg for msg in messages)
    assert any("：unused_public" in msg for msg in messages)
    assert any("：ghost_symbol" in msg for msg in messages)
    assert not any("：used_public" in msg for msg in messages)
