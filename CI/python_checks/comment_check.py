from __future__ import annotations

import os
import subprocess
import tokenize
from pathlib import Path

from CI.python_checks.common import ROOT_DIR, configure_console_encoding, format_path, print_issues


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
            cwd=ROOT_DIR,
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
        path = ROOT_DIR / name
        try:
            issues.extend(find_comment_issues(path))
        except FileNotFoundError:
            continue
        except (OSError, SyntaxError, ValueError, tokenize.TokenError) as exc:
            return issues, f"无法扫描 {format_path(path)} 的注释：{exc}"
    return issues, None


def main() -> int:
    configure_console_encoding()
    issues, error = run_comment_check()
    print(f"[INFO] Python comment diagnostics: {len(issues)}")
    print_issues("[Python comment diagnostics]", issues)
    if error:
        print(f"[ERROR] {error}")
        return 2
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
