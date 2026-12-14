from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path

from CI.python_checks.common import ROOT_DIR, format_path, list_git_python_files, run_check_cli

UI_FRAMEWORK_IMPORTS = ("PySide6", "qfluentwidgets", "software.ui")
PLATFORM_PACKAGES = ("wjx", "tencent", "credamo")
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
    ("software/integrations", UI_FRAMEWORK_IMPORTS, "集成层禁止依赖 Qt 或 UI 模块"),
    (
        "software/providers",
        (*UI_FRAMEWORK_IMPORTS, "software.application", "software.app", *PLATFORM_PACKAGES),
        "Provider 公共层禁止依赖 Qt、UI、应用层、启动层或具体平台包",
    ),
    ("wjx", ("tencent", "credamo", *UI_FRAMEWORK_IMPORTS), "wjx 平台包禁止跨平台或依赖 UI"),
    ("tencent", ("wjx", "credamo", *UI_FRAMEWORK_IMPORTS), "tencent 平台包禁止跨平台或依赖 UI"),
    ("credamo", ("wjx", "tencent", *UI_FRAMEWORK_IMPORTS), "credamo 平台包禁止跨平台或依赖 UI"),
)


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
            entries.append(
                (
                    node.lineno,
                    node.col_offset + 1,
                    (node.module, *(f"{node.module}.{a.name}" for a in node.names)),
                )
            )
    return entries


def _first_forbidden_name(names: tuple[str, ...], prefixes: tuple[str, ...]) -> str | None:
    return next((name for name in names if _matches_prefix(name, prefixes)), None)


def find_policy_issues(path: Path, root: Path = ROOT_DIR) -> list[dict]:
    rel = path.relative_to(root).as_posix()
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    display_path = format_path(path) if root == ROOT_DIR else rel
    imports = _iter_import_entries(tree)
    issues: list[dict] = []

    def _add(row: int, col: int, message: str) -> None:
        issues.append(
            {"phase": "policy", "path": display_path, "row": row, "column": col, "message": message}
        )

    for prefix, forbidden, reason in IMPORT_BOUNDARY_RULES:
        if rel == prefix or rel.startswith(f"{prefix}/"):
            for row, col, names in imports:
                if hit := _first_forbidden_name(names, forbidden):
                    _add(row, col, f"{reason}：{hit}")

    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.NAME and token.string == "Any":
            _add(token.start[0], token.start[1] + 1, "禁止使用动态类型标注")
        elif token.type == tokenize.COMMENT and re.search(
            r"#\s*(?:type|pyright|mypy|ty)\s*:\s*ignore\b", token.string, re.IGNORECASE
        ):
            _add(token.start[0], token.start[1] + 1, "禁止忽略类型检查错误")

    if rel.startswith("software/ui/"):
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                lower = node.value.lower()
                for token, message in FORBIDDEN_UI_SUBSTRINGS:
                    if token in lower:
                        _add(node.lineno, node.col_offset + 1, message)

    return issues


def run_policy_check(root: Path = ROOT_DIR) -> tuple[list[dict], str | None]:
    paths, error = list_git_python_files(root)
    if error:
        return [], error
    issues: list[dict] = []
    for path in paths:
        try:
            issues.extend(find_policy_issues(path, root=root))
        except FileNotFoundError:
            continue
        except (OSError, SyntaxError, ValueError) as exc:
            return issues, f"无法扫描 {path.relative_to(root).as_posix()} 的策略规则：{exc}"
    return issues, None


def main() -> int:
    return run_check_cli("Policy diagnostics", run_policy_check)


if __name__ == "__main__":
    raise SystemExit(main())
