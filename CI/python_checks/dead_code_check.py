from __future__ import annotations

import ast
from pathlib import Path

from CI.python_checks.common import (
    ENTRY_FILES,
    ROOT_DIR,
    TARGET_DIRS,
    configure_console_encoding,
    format_path,
    print_issues,
)

IGNORED_TOP_LEVEL_NAMES = frozenset({"main"})


def _iter_python_files_under(roots: list[Path]) -> list[Path]:
    files: list[Path] = []
    for root in roots:
        if not root.exists():
            continue
        if root.is_file():
            files.append(root)
            continue
        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            files.append(path)
    return files


def _collect_dunder_all_names(tree: ast.Module) -> list[tuple[int, int, str]]:
    exported: list[tuple[int, int, str]] = []
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets):
            continue
        if isinstance(node.value, (ast.List, ast.Tuple)):
            exported.extend(
                (elt.lineno, elt.col_offset + 1, elt.value)
                for elt in node.value.elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            )
    return exported


def _collect_module_defined_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.TypeAlias):
            names.add(node.name.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                if bound != "*":
                    names.add(bound)
    return names


def _collect_references(
    tree: ast.Module,
    *,
    exclude_all_strings: bool = False,
) -> tuple[set[str], set[str]]:
    name_refs: set[str] = set()
    str_refs: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            name_refs.add(node.id)
        elif isinstance(node, ast.Attribute):
            name_refs.add(node.attr)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                name_refs.add(alias.name)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            str_refs.add(node.value)
    if exclude_all_strings:
        for _, _, exported in _collect_dunder_all_names(tree):
            str_refs.discard(exported)
    return name_refs, str_refs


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

    src_name_refs: set[str] = set()
    src_str_refs: set[str] = set()
    all_name_refs: set[str] = set()
    all_str_refs: set[str] = set()
    top_level_defs: list[tuple[Path, int, int, str]] = []
    issues: list[dict] = []

    for path in source_paths:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError, ValueError) as exc:
            return [], f"无法解析 {path}：{exc}"

        display_path = format_path(path) if root == ROOT_DIR else path.relative_to(root).as_posix()
        defined_names = _collect_module_defined_names(tree)
        for row, col, exported_name in _collect_dunder_all_names(tree):
            if exported_name not in defined_names:
                issues.append(
                    {
                        "phase": "dead-code",
                        "path": display_path,
                        "row": row,
                        "column": col,
                        "message": f"__all__ 导出了模块中未定义的符号：{exported_name}",
                    }
                )

        top_level_defs.extend(
            (path, node.lineno, node.col_offset + 1, node.name)
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        )

        names, strs = _collect_references(tree, exclude_all_strings=True)
        src_name_refs.update(names)
        src_str_refs.update(strs)
        all_name_refs.update(names)
        all_str_refs.update(strs)

    for path in extra_paths:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except OSError, SyntaxError, ValueError:
            continue
        names, strs = _collect_references(tree)
        all_name_refs.update(names)
        all_str_refs.update(strs)

    for path, row, col, name in top_level_defs:
        if name in IGNORED_TOP_LEVEL_NAMES or (name.startswith("__") and name.endswith("__")):
            continue
        display_path = format_path(path) if root == ROOT_DIR else path.relative_to(root).as_posix()
        if name.startswith("_"):
            if name not in src_name_refs and name not in src_str_refs:
                issues.append(
                    {
                        "phase": "dead-code",
                        "path": display_path,
                        "row": row,
                        "column": col,
                        "message": f"未在生产代码中使用的私有顶层定义：{name}",
                    }
                )
        else:
            if name not in all_name_refs and name not in all_str_refs:
                issues.append(
                    {
                        "phase": "dead-code",
                        "path": display_path,
                        "row": row,
                        "column": col,
                        "message": f"未在仓库中使用的公开顶层定义：{name}",
                    }
                )

    return issues, None


def run_dead_code_check(root: Path = ROOT_DIR) -> tuple[list[dict], str | None]:
    return find_dead_code_issues(root=root)


def main() -> int:
    configure_console_encoding()
    issues, error = run_dead_code_check()
    print(f"[INFO] Dead code diagnostics: {len(issues)}")
    print_issues("[Dead code diagnostics]", issues)
    if error:
        print(f"[ERROR] {error}")
        return 2
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
