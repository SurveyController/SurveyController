from __future__ import annotations

from pathlib import Path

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
