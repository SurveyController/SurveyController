from __future__ import annotations

import ast
import os
import subprocess
from pathlib import Path

from CI.python_checks.common import ROOT_DIR, configure_console_encoding, format_path, print_issues

UI_FRAMEWORK_IMPORTS = ("PySide6", "qfluentwidgets", "software.ui")
PLATFORM_PACKAGES = ("wjx", "tencent", "credamo")
BROWSER_AUTOMATION_IMPORTS = (
    "playwright",
    "selenium",
    "pyppeteer",
    "DrissionPage",
    "undetected_chromedriver",
)
FORBIDDEN_UI_SUBSTRINGS = (
    ("·", "GUI 文案禁止使用中点符号 '·'。"),
    ("#6b6b6b", "GUI 禁止硬编码浅色专属颜色 '#6b6b6b'，请使用主题托管样式。"),
)

IMPORT_BOUNDARY_RULES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("software/application", UI_FRAMEWORK_IMPORTS, "应用层禁止依赖 Qt 或 UI 模块"),
    (
        "software/core",
        (*UI_FRAMEWORK_IMPORTS, "software.application", "software.app", *PLATFORM_PACKAGES),
        "核心层禁止依赖 Qt、UI、应用层、启动层或具体平台包",
    ),
    ("software/network", UI_FRAMEWORK_IMPORTS, "网络层禁止依赖 Qt 或 UI 模块"),
    ("software/network", PLATFORM_PACKAGES, "通用网络层禁止反向依赖平台包"),
    ("software/io", UI_FRAMEWORK_IMPORTS, "IO 层禁止依赖 Qt 或 UI 模块"),
    (
        "software/providers",
        (*UI_FRAMEWORK_IMPORTS, "software.application", "software.app", *PLATFORM_PACKAGES),
        "Provider 公共层禁止依赖 Qt、UI、应用层、启动层或具体平台包",
    ),
    ("wjx", ("tencent", "credamo", *UI_FRAMEWORK_IMPORTS), "wjx 平台包禁止跨平台或依赖 UI"),
    ("tencent", ("wjx", "credamo", *UI_FRAMEWORK_IMPORTS), "tencent 平台包禁止跨平台或依赖 UI"),
    ("credamo", ("wjx", "tencent", *UI_FRAMEWORK_IMPORTS), "credamo 平台包禁止跨平台或依赖 UI"),
)
RUNTIME_ROOTS = ("software", "wjx", "tencent", "credamo")


def _matches_prefix(name: str, prefixes: tuple[str, ...]) -> bool:
    return any(name == prefix or name.startswith(f"{prefix}.") for prefix in prefixes)


def _iter_import_entries(tree: ast.AST) -> list[tuple[int, int, tuple[str, ...]]]:
    entries: list[tuple[int, int, tuple[str, ...]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            entries.extend(
                (node.lineno, node.col_offset + 1, (alias.name,)) for alias in node.names
            )
        elif isinstance(node, ast.ImportFrom) and node.module:
            candidates = [node.module]
            candidates.extend(f"{node.module}.{alias.name}" for alias in node.names)
            entries.append((node.lineno, node.col_offset + 1, tuple(candidates)))
    return entries


def _first_forbidden_name(names: tuple[str, ...], prefixes: tuple[str, ...]) -> str | None:
    for name in names:
        if _matches_prefix(name, prefixes):
            return name
    return None


def find_policy_issues(path: Path, root: Path = ROOT_DIR) -> list[dict]:
    rel = path.relative_to(root).as_posix()
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    issues: list[dict] = []
    display_path = format_path(path) if root == ROOT_DIR else rel

    imports = _iter_import_entries(tree)
    for prefix, forbidden, reason in IMPORT_BOUNDARY_RULES:
        if rel == prefix or rel.startswith(f"{prefix}/"):
            for row, col, names in imports:
                hit = _first_forbidden_name(names, forbidden)
                if hit:
                    issues.append(
                        {
                            "phase": "policy",
                            "path": display_path,
                            "row": row,
                            "column": col,
                            "message": f"{reason}：{hit}",
                        }
                    )

    if any(
        rel == runtime_root or rel.startswith(f"{runtime_root}/") for runtime_root in RUNTIME_ROOTS
    ):
        for row, col, names in imports:
            hit = _first_forbidden_name(names, BROWSER_AUTOMATION_IMPORTS)
            if hit:
                issues.append(
                    {
                        "phase": "policy",
                        "path": display_path,
                        "row": row,
                        "column": col,
                        "message": f"禁止引入浏览器自动化依赖：{hit}",
                    }
                )

    if rel.startswith("software/ui/"):
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                lower_value = node.value.lower()
                for token, message in FORBIDDEN_UI_SUBSTRINGS:
                    if token in lower_value:
                        issues.append(
                            {
                                "phase": "policy",
                                "path": display_path,
                                "row": node.lineno,
                                "column": node.col_offset + 1,
                                "message": message,
                            }
                        )

    return issues


def run_policy_check(root: Path = ROOT_DIR) -> tuple[list[dict], str | None]:
    try:
        result = subprocess.run(
            [
                "git",
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
                "--",
                "*.py",
                "*.pyi",
                "*.pyw",
            ],
            cwd=root,
            capture_output=True,
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        return [], f"Git 列出 Python 文件失败：{os.fsdecode(exc.stderr).strip()}"
    except OSError as exc:
        return [], f"无法运行 Git 列出 Python 文件：{exc}"

    issues: list[dict] = []
    paths = set(os.fsdecode(result.stdout).split("\0"))
    for name in sorted(paths - {""}):
        path = root / name
        try:
            issues.extend(find_policy_issues(path, root=root))
        except FileNotFoundError:
            continue
        except (OSError, SyntaxError, ValueError) as exc:
            return issues, f"无法扫描 {name} 的策略规则：{exc}"
    return issues, None


def main() -> int:
    configure_console_encoding()
    issues, error = run_policy_check()
    print(f"[INFO] Policy diagnostics: {len(issues)}")
    print_issues("[Policy diagnostics]", issues)
    if error:
        print(f"[ERROR] {error}")
        return 2
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
