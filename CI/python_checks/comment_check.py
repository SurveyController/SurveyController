from __future__ import annotations

import tokenize
from pathlib import Path

from CI.python_checks.common import format_path, list_git_python_files, run_check_cli


def find_comment_issues(path: Path) -> list[dict]:
    with tokenize.open(path) as source:
        return [
            {
                "phase": "comment",
                "path": format_path(path),
                "row": token.start[0],
                "column": token.start[1] + 1,
                "message": "禁止代码注释，请删除此注释。",
            }
            for token in tokenize.generate_tokens(source.readline)
            if token.type == tokenize.COMMENT
        ]


def run_comment_check() -> tuple[list[dict], str | None]:
    paths, error = list_git_python_files()
    if error:
        return [], error
    issues: list[dict] = []
    for path in paths:
        try:
            issues.extend(find_comment_issues(path))
        except FileNotFoundError:
            continue
        except (OSError, SyntaxError, ValueError, tokenize.TokenError) as exc:
            return issues, f"无法扫描 {format_path(path)} 的注释：{exc}"
    return issues, None


def main() -> int:
    return run_check_cli("Python comment diagnostics", run_comment_check)


if __name__ == "__main__":
    raise SystemExit(main())
