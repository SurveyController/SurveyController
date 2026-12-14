from __future__ import annotations

import ast
from pathlib import Path

from CI.python_checks.common import ENTRY_FILES, ROOT_DIR, TARGET_DIRS, format_path, run_check_cli

IGNORED_TOP_LEVEL_NAMES = frozenset({"main"})


def _iter_python_files_under(roots: list[Path]) -> list[Path]:
    files: list[Path] = []
    for root in roots:
        if root.is_file():
            files.append(root)
        elif root.exists():
            files.extend(p for p in sorted(root.rglob("*.py")) if "__pycache__" not in p.parts)
    return files


def _collect_dunder_all_names(tree: ast.Module) -> list[tuple[int, int, str]]:
    return [
        (elt.lineno, elt.col_offset + 1, elt.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets)
        and isinstance(node.value, (ast.List, ast.Tuple))
        for elt in node.value.elts
        if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
    ]


def _collect_module_defined_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.TypeAlias):
            names.add(node.name.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update(b for a in node.names if (b := a.asname or a.name.split(".")[0]) != "*")
    return names


def _collect_references(
    tree: ast.Module, *, exclude_all_strings: bool = False
) -> tuple[set[str], set[str]]:
    name_refs: set[str] = set()
    str_refs: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            name_refs.add(node.id)
        elif isinstance(node, ast.Attribute):
            name_refs.add(node.attr)
        elif isinstance(node, ast.ImportFrom):
            name_refs.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            str_refs.add(node.value)
    if exclude_all_strings:
        str_refs.difference_update(exported for _, _, exported in _collect_dunder_all_names(tree))
    return name_refs, str_refs


def _is_pytest_entry(path: Path, node: ast.AST, root: Path) -> bool:
    """pytest 按文件名、测试名和注册的夹具收集入口，不需要 Python 调用点。"""
    if not path.is_relative_to(root / "CI" / "unit_tests"):
        return False
    is_test = path.match("test_*.py")
    if isinstance(node, ast.ClassDef):
        return (
            is_test
            and (node.name.startswith("Test") or node.name.endswith("Tests"))
            and any(
                isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                and method.name.startswith("test_")
                for method in node.body
            )
        )
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    if is_test and node.name.startswith("test_"):
        return True
    if path.name == "conftest.py":
        if node.name == "pytest_configure":
            return True
    elif not is_test:
        return False
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if (
            isinstance(target, ast.Attribute)
            and target.attr == "fixture"
            and isinstance(target.value, ast.Name)
            and target.value.id == "pytest"
        ):
            return True
    return False


def find_dead_code_issues(
    *,
    src_roots: list[Path] | None = None,
    extra_ref_roots: list[Path] | None = None,
    root: Path = ROOT_DIR,
) -> tuple[list[dict], str | None]:
    source_paths = _iter_python_files_under(
        list(src_roots) if src_roots is not None else [*TARGET_DIRS, *ENTRY_FILES]
    )
    extra_paths = _iter_python_files_under(
        list(extra_ref_roots) if extra_ref_roots is not None else [root / "CI"]
    )

    src_name_refs, src_str_refs, all_name_refs, all_str_refs = set(), set(), set(), set()
    top_level_defs: list[tuple[Path, int, int, str]] = []
    issues: list[dict] = []

    def _display(path: Path) -> Path | str:
        return format_path(path) if root == ROOT_DIR else path.relative_to(root).as_posix()

    for path in source_paths:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError, ValueError) as exc:
            return [], f"无法解析 {path}：{exc}"
        defined = _collect_module_defined_names(tree)
        for row, col, exported in _collect_dunder_all_names(tree):
            if exported not in defined:
                issues.append(
                    {
                        "phase": "dead-code",
                        "path": _display(path),
                        "row": row,
                        "column": col,
                        "message": f"__all__ 导出了模块中未定义的符号：{exported}",
                    }
                )
        top_level_defs.extend(
            (path, n.lineno, n.col_offset + 1, n.name)
            for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and not _is_pytest_entry(path, n, root)
        )
        names, strs = _collect_references(tree, exclude_all_strings=True)
        src_name_refs |= names
        src_str_refs |= strs
        all_name_refs |= names
        all_str_refs |= strs

    for path in extra_paths:
        try:
            names, strs = _collect_references(
                ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            )
        except OSError, SyntaxError, ValueError:
            continue
        all_name_refs |= names
        all_str_refs |= strs

    for path, row, col, name in top_level_defs:
        if name in IGNORED_TOP_LEVEL_NAMES or (name.startswith("__") and name.endswith("__")):
            continue
        is_private = name.startswith("_")
        ref_names, ref_strs = (
            (src_name_refs, src_str_refs) if is_private else (all_name_refs, all_str_refs)
        )
        if name not in ref_names and name not in ref_strs:
            kind = (
                "未在生产代码中使用的私有顶层定义" if is_private else "未在仓库中使用的公开顶层定义"
            )
            issues.append(
                {
                    "phase": "dead-code",
                    "path": _display(path),
                    "row": row,
                    "column": col,
                    "message": f"{kind}：{name}",
                }
            )
    return issues, None


def run_dead_code_check(root: Path = ROOT_DIR) -> tuple[list[dict], str | None]:
    return find_dead_code_issues(root=root)


def main() -> int:
    return run_check_cli("Dead code diagnostics", run_dead_code_check)


if __name__ == "__main__":
    raise SystemExit(main())
