from __future__ import annotations

import getpass
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
TARGET_DIRS = [
    ROOT_DIR / n for n in ("surveycontroller", "wjx", "software", "tencent", "credamo", "CI")
]
ENTRY_FILES = [ROOT_DIR / "SurveyController.py"]
DEPENDENCY_IMPORT_MODULES = ("surveycore",)
CHILD_RESULT_PREFIX = "__WJX_CHECK__"
IMPORT_TIMEOUT_SECONDS = 12
WINDOW_SMOKE_TIMEOUT_SECONDS = 25
UNIT_TEST_TIMEOUT_SECONDS = int(
    os.environ.get("SURVEY_CONTROLLER_UNIT_TEST_TIMEOUT_SECONDS", "120")
)
TY_TIMEOUT_SECONDS = int(os.environ.get("SURVEY_CONTROLLER_TY_TIMEOUT_SECONDS", "90"))
PYTEST_FAILURE_LOG_TAIL_LINES = 40
UNICODE_ESCAPE_PATTERNS = ("\\" + "u", "\\" + "U", "\\" + "N{")
UNICODE_ESCAPE_SCAN_ROOTS = (ROOT_DIR / "CI",)
UNICODE_SPACE_TRANSLATION = str.maketrans(
    {chr(c): " " for c in (0x00A0, *range(0x2000, 0x200B), 0x202F, 0x205F, 0x3000)}
)

_SMOKE_TEMPLATE = """
import json, os, sys, traceback
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("WJX_IMPORT_CHECK", "1")
def _emit(p, c):
    print("__WJX_CHECK__" + json.dumps(p, ensure_ascii=False))
    sys.stdout.flush(); sys.stderr.flush(); os._exit(c)
def _fail(exc_type, exc, tb):
    _emit({{"ok": False, "kind": {kind!r}, {extra}"error_type": exc_type.__name__, "message": str(exc), "traceback": "".join(traceback.format_exception(exc_type, exc, tb))}}, 1)
sys.excepthook = _fail
try:
{body}
except BaseException as exc:
    _fail(type(exc), exc, exc.__traceback__)
_emit({{"ok": True, "kind": {kind!r}{ok_extra}}}, 0)
"""

IMPORT_SMOKE_CODE = _SMOKE_TEMPLATE.format(
    kind="module_import",
    extra='"module": sys.argv[1], ',
    ok_extra=', "module": sys.argv[1]',
    body=(
        "    import importlib; m = sys.argv[1]; importlib.import_module(m)\n"
        '    if m == "surveycore":\n'
        "        from importlib.resources import files\n"
        '        d = json.loads(files("surveycore").joinpath("data", "area_codes_2022.json").read_text(encoding="utf-8"))\n'
        '        if not isinstance(d, dict) or not d.get("provinces"): raise ValueError("surveycore 行政区数据缺失或格式错误")'
    ),
)

WINDOW_SMOKE_CODE = _SMOKE_TEMPLATE.format(
    kind="window_smoke",
    extra="",
    ok_extra="",
    body=(
        "    from PySide6.QtWidgets import QApplication\n"
        "    from software.ui.shell.main_window import create_window\n"
        "    app = QApplication.instance() or QApplication([])\n"
        "    window = create_window()\n"
        "    window.show()\n"
        "    app.processEvents()\n"
        "    assert window.stackedWidget.currentWidget() is window._workbench_widget\n"
        "    assert window.workbench.dashboard is window.dashboard"
    ),
)


def configure_console_encoding() -> None:
    for name in ("stdout", "stderr"):
        if callable(reconf := getattr(getattr(sys, name, None), "reconfigure", None)):
            reconf(encoding="utf-8", errors="replace")


def iter_target_dirs() -> list[Path]:
    return [p for p in TARGET_DIRS if p.exists()]


def iter_python_files() -> list[Path]:
    return sorted(
        {p for d in iter_target_dirs() for p in d.rglob("*.py") if "__pycache__" not in p.parts}
    )


def iter_compile_targets() -> list[Path]:
    return sorted([*iter_python_files(), *(p for p in ENTRY_FILES if p.exists())])


def iter_module_names(files: Iterable[Path]) -> list[str]:
    modules = set(DEPENDENCY_IMPORT_MODULES)
    for path in files:
        parts = list(path.relative_to(ROOT_DIR).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        if parts:
            modules.add(".".join(parts))
    return sorted(modules, key=lambda n: (n.count("."), n))


def ensure_target_dirs() -> list[Path]:
    if dirs := iter_target_dirs():
        return dirs
    print("[ERROR] No scan targets found. Expected at least one of wjx/, software/, or tencent/.")
    raise SystemExit(2)


def make_child_env() -> dict[str, str]:
    env = os.environ.copy()
    cur = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT_DIR), cur]) if cur else str(ROOT_DIR)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env.setdefault("WJX_IMPORT_CHECK", "1")
    home = (
        env.get("HOME")
        or env.get("USERPROFILE")
        or (
            f"{env['HOMEDRIVE']}{env['HOMEPATH']}"
            if env.get("HOMEDRIVE") and env.get("HOMEPATH")
            else ""
        )
    )
    if not home and (user := getpass.getuser().strip()):
        guessed = Path(env.get("SystemDrive", "C:")) / "Users" / user
        if guessed.exists():
            home = str(guessed)
    if home:
        env.setdefault("HOME", home)
        env.setdefault("USERPROFILE", home)
    return env


def make_window_smoke_env() -> dict[str, str]:
    return {**make_child_env(), "QT_QPA_PLATFORM": "offscreen"}


def format_path(path_str: str | Path) -> Path:
    path = Path(path_str)
    try:
        return path.relative_to(ROOT_DIR)
    except ValueError:
        return path


def list_git_python_files(root: Path = ROOT_DIR) -> tuple[list[Path], str | None]:
    cmd = [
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
    ]
    try:
        res = subprocess.run(cmd, cwd=root, capture_output=True, check=True)
    except subprocess.CalledProcessError as exc:
        return [], f"Git 列出 Python 文件失败：{os.fsdecode(exc.stderr).strip()}"
    except OSError as exc:
        return [], f"无法运行 Git 列出 Python 文件：{exc}"
    return [root / n for n in sorted(set(os.fsdecode(res.stdout).split("\0")) - {""})], None


def run_check_cli(label: str, runner: Callable[[], tuple[list[dict], str | None]]) -> int:
    configure_console_encoding()
    issues, error = runner()
    print(f"[INFO] {label}: {len(issues)}")
    print_issues(f"[{label}]", issues)
    if error:
        print(f"[ERROR] {error}")
        return 2
    return 1 if issues else 0


def _collect_target_args(target_dirs: Iterable[Path]) -> list[str]:
    return [*(str(p) for p in target_dirs), *(str(p) for p in ENTRY_FILES if p.exists())]


def _run_cmd(
    args: list[str], *, env: dict[str, str] | None = None, timeout: int | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(ROOT_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=timeout,
    )


def _err_msg(res: subprocess.CompletedProcess[str], fallback: str) -> str:
    return (res.stderr or "").strip() or (res.stdout or "").strip() or fallback


def extract_child_payload(stdout: str, stderr: str) -> dict | None:
    for line in reversed(stdout.splitlines() + stderr.splitlines()):
        if line.startswith(CHILD_RESULT_PREFIX):
            raw = line[len(CHILD_RESULT_PREFIX) :]
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                return {"ok": False, "message": raw}
    return None


def summarize_child_output(stdout: str, stderr: str) -> str:
    return " | ".join(
        f"{k}: {t.splitlines()[-1]}"
        for k, raw in (("stdout", stdout), ("stderr", stderr))
        if (t := raw.strip())
    )


def normalize_diagnostic_message(message: str) -> str:
    norm = message.translate(UNICODE_SPACE_TRANSLATION).replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in norm.split("\n")).strip()


def is_ci_environment() -> bool:
    return os.environ.get("CI", "").strip().lower() == "true" or bool(
        os.environ.get("GITHUB_ACTIONS")
    )


def build_pytest_args(test_target: str, *, verbose_in_ci: bool) -> list[str]:
    extra = (
        ["-ra", "-vv", "--tb=short", "--durations=10", "--color=yes"]
        if verbose_in_ci and is_ci_environment()
        else ["-q"]
    )
    return [sys.executable, "-m", "pytest", test_target, *extra]


def build_unit_test_pytest_args(*, verbose_in_ci: bool) -> list[str]:
    cov_pkgs = [f"--cov={p}" for p in ("software", "wjx", "tencent", "credamo")]
    reports = [
        "--cov-branch",
        "--cov-fail-under=76",
        "--cov-report=term-missing:skip-covered",
        "--cov-report=xml:coverage.xml",
        "--cov-report=json:coverage.json",
    ]
    return [*build_pytest_args("CI/unit_tests", verbose_in_ci=verbose_in_ci), *cov_pkgs, *reports]


def run_compile_checks(files: Iterable[Path]) -> list[dict]:
    issues: list[dict] = []
    for path in files:
        try:
            compile(path.read_bytes(), str(path), "exec")
        except (SyntaxError, ValueError, TypeError, OSError) as exc:
            issues.append(
                {"phase": "compile", "path": format_path(path), "message": str(exc).strip()}
            )
    return issues


def run_ruff_check(target_dirs: Iterable[Path]) -> tuple[list[dict], str | None]:
    if not (args := _collect_target_args(target_dirs)):
        return [], "No target directories found for Ruff checks."
    res = _run_cmd([sys.executable, "-m", "ruff", "check", *args, "--output-format", "json"])
    if res.returncode == 2:
        return [], _err_msg(res, "Ruff execution failed.")
    raw = res.stdout.strip()
    try:
        items: list[dict] = json.loads(raw) if raw else []
    except json.JSONDecodeError:
        return [], f"Failed to parse Ruff output: {raw}"
    return [
        {
            "phase": "ruff",
            "path": format_path(i["filename"]),
            "row": i["location"]["row"],
            "column": i["location"]["column"],
            "code": i.get("code", "?"),
            "message": i.get("message", ""),
        }
        for i in items
    ], None


def run_ruff_format_check(target_dirs: Iterable[Path]) -> tuple[list[dict], str | None]:
    if not (args := _collect_target_args(target_dirs)):
        return [], "No target paths found for Ruff format checks."
    res = _run_cmd([sys.executable, "-m", "ruff", "format", "--check", *args])
    if res.returncode == 0:
        return [], None
    if res.returncode != 1:
        return [], _err_msg(res, "Ruff format execution failed.")
    msg = "文件未符合 Ruff 格式；请运行 `uv run ruff format <文件>`。"
    issues = [
        {
            "phase": "ruff-format",
            "path": format_path(
                s.partition(":")[2].strip()
                if s.startswith("Would reformat:")
                else s.removeprefix("Would reformat ").strip()
            ),
            "message": msg,
        }
        for line in (res.stdout or "").splitlines()
        if (s := line.strip()).startswith(("Would reformat:", "Would reformat "))
    ]
    return (issues, None) if issues else ([], _err_msg(res, "Ruff format check failed."))


def run_ty_check(target_dirs: Iterable[Path]) -> tuple[list[dict], str | None]:
    if not (args := _collect_target_args(target_dirs)):
        return [], "No target paths found for ty diagnostics."
    if not (ty_cmd := shutil.which("ty")):
        return [], "ty is not installed or not available on PATH."
    baseline = ROOT_DIR / "CI" / "ty-tests.json"
    try:
        files = json.loads(baseline.read_text(encoding="utf-8"))["files"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [], f"无法读取测试类型基线 {baseline}: {exc}"
    if not isinstance(files, dict) or any(
        not (ROOT_DIR / path).resolve().is_relative_to(ROOT_DIR / "CI" / "unit_tests")
        for path in files
    ):
        return [], "类型基线只允许包含 CI/unit_tests 下的文件。"
    try:
        res = _run_cmd(
            [
                ty_cmd,
                "check",
                "--baseline",
                str(baseline),
                "--output-format",
                "gitlab",
                "--python",
                sys.executable,
                *args,
            ],
            env=make_child_env(),
            timeout=TY_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return [], f"ty timed out (>{TY_TIMEOUT_SECONDS}s)."
    stderr_text, raw = (res.stderr or "").strip(), (res.stdout or "").strip()
    if not raw:
        return (
            ([], None)
            if res.returncode == 0
            else ([], stderr_text or "ty failed without producing parseable output.")
        )
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return [], f"Failed to parse ty output: {raw}"
    if not isinstance(payload, list):
        return [], f"Unexpected ty output format: {raw}"
    if res.returncode not in (0, 1):
        return [], stderr_text or f"ty exited with status {res.returncode}."
    return [
        {
            "phase": "ty",
            "path": format_path(fn)
            if (fn := item.get("location", {}).get("path", ""))
            else Path("<unknown>"),
            "row": int(pos.get("line", 1)),
            "column": int(pos.get("column", 1)),
            "severity": item.get("severity", "error"),
            "code": item.get("check_name") or "ty",
            "message": normalize_diagnostic_message(item.get("description", "")),
        }
        for item in payload
        for pos in (item.get("location", {}).get("positions", {}).get("begin", {}),)
    ], None


def run_unicode_escape_check(target_dirs: Iterable[Path]) -> list[dict]:
    allowed = {p.resolve() for p in UNICODE_ESCAPE_SCAN_ROOTS if p.exists()}
    issues: list[dict] = []
    msg = "CI 代码禁止 Unicode 转义序列，请直接写字符，或用 chr(0xXXXX) 这类形式表达。"
    for target_dir in target_dirs:
        try:
            if target_dir.resolve() not in allowed:
                continue
        except OSError:
            continue
        for path in sorted(target_dir.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except UnicodeDecodeError:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            for row, line in enumerate(lines, start=1):
                issues.extend(
                    {
                        "phase": "unicode-escape",
                        "path": format_path(path),
                        "row": row,
                        "column": col + 1,
                        "message": msg,
                    }
                    for pat in UNICODE_ESCAPE_PATTERNS
                    if (col := line.find(pat)) >= 0
                )
    return issues


def run_module_import_checks(modules: Iterable[str]) -> list[dict]:
    by_sig: dict[tuple[str, str, str], dict] = {}
    env = make_child_env()
    for mod in modules:
        try:
            res = _run_cmd(
                [sys.executable, "-c", IMPORT_SMOKE_CODE, mod],
                env=env,
                timeout=IMPORT_TIMEOUT_SECONDS,
            )
            payload = extract_child_payload(res.stdout, res.stderr) or {}
            if res.returncode == 0 and payload.get("ok"):
                continue
            err_type = payload.get("error_type", "ImportError")
            msg = (
                payload.get("message")
                or summarize_child_output(res.stdout, res.stderr)
                or "Module import failed."
            )
            tb = payload.get("traceback", "").strip()
        except subprocess.TimeoutExpired:
            err_type, msg, tb = (
                "TimeoutError",
                f"Import timed out (>{IMPORT_TIMEOUT_SECONDS}s).",
                "",
            )
        by_sig.setdefault(
            (err_type, msg, tb),
            {
                "phase": "import",
                "modules": [],
                "message": msg,
                "error_type": err_type,
                "traceback": tb,
            },
        )["modules"].append(mod)
    return list(by_sig.values())


def run_window_smoke_check() -> dict | None:
    try:
        res = _run_cmd(
            [sys.executable, "-c", WINDOW_SMOKE_CODE],
            env=make_window_smoke_env(),
            timeout=WINDOW_SMOKE_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return {
            "phase": "window",
            "message": f"Main window creation timed out (>{WINDOW_SMOKE_TIMEOUT_SECONDS}s).",
        }
    payload = extract_child_payload(res.stdout, res.stderr) or {}
    if payload.get("kind") == "window_smoke" and payload.get("ok") is True:
        return None
    return {
        "phase": "window",
        "message": payload.get("message")
        or summarize_child_output(res.stdout, res.stderr)
        or "Main window creation failed.",
        "error_type": payload.get("error_type", "RuntimeError"),
        "traceback": payload.get("traceback", "").strip(),
    }


def extract_coverage_summary(stdout: str) -> str | None:
    lines = stdout.splitlines()
    start = next(
        (i for i, ln in enumerate(lines) if ln.strip().startswith("Name") and "Cover" in ln), None
    )
    if start is None:
        return None
    summary: list[str] = []
    for ln in lines[start:]:
        if not (s := ln.rstrip()):
            if summary:
                break
            continue
        summary.append(s)
        if s.startswith("TOTAL"):
            break
    return "\n".join(summary) if summary else None


def run_unit_tests() -> tuple[dict | None, str | None]:
    try:
        with tempfile.TemporaryDirectory(prefix="survey-tests-") as root:
            cmd = [
                *build_unit_test_pytest_args(verbose_in_ci=True),
                "--basetemp",
                str(Path(root) / "session"),
            ]
            res = _run_cmd(cmd, env=make_child_env(), timeout=UNIT_TEST_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as exc:
        return {
            "phase": "unit",
            "message": f"Unit tests timed out (>{UNIT_TEST_TIMEOUT_SECONDS}s).",
            "stdout": (exc.stdout or "").strip(),
            "stderr": (exc.stderr or "").strip(),
        }, None
    cov = extract_coverage_summary(res.stdout or "")
    if res.returncode == 0:
        return None, cov
    return {
        "phase": "unit",
        "message": summarize_child_output(res.stdout, res.stderr) or "Unit tests failed.",
        "stdout": (res.stdout or "").strip(),
        "stderr": (res.stderr or "").strip(),
    }, cov


def print_issues(title: str, issues: Iterable[dict]) -> None:
    items = list(issues)
    if not items:
        return
    print(title)
    for idx, item in enumerate(items, start=1):
        phase = item["phase"]
        if phase == "ruff":
            print(
                f"{idx}. {item['path']}:{item['row']}:{item['column']}  [{item.get('code', '?')}]"
            )
            print(f"   {item['message']}")
        elif phase in {"compile", "ruff-format"}:
            print(f"{idx}. {item['path']}\n   {item['message']}")
        elif phase in {"import", "window"}:
            header = (
                ", ".join(item.get("modules", [])) if phase == "import" else "Main window creation"
            )
            err = item.get("error_type", "ImportError" if phase == "import" else "RuntimeError")
            print(f"{idx}. {header}  [{err}]\n   {item['message']}")
            if tb := item.get("traceback"):
                print(f"   {'Import' if phase == 'import' else 'Runtime'} traceback:")
                for ln in tb.splitlines():
                    print(f"   {ln}")
        elif phase == "unit":
            print(f"{idx}. Unit tests\n   {item['message']}")
            for key, label in (("stdout", "pytest stdout:"), ("stderr", "pytest stderr:")):
                if text := item.get(key):
                    print(f"   {label}")
                    for ln in text.splitlines()[-PYTEST_FAILURE_LOG_TAIL_LINES:]:
                        print(f"   {ln}")
        elif phase == "ty":
            print(
                f"{idx}. {item['path']}:{item['row']}:{item['column']}  [{item.get('severity', 'error')}/{item.get('code', 'ty')}]"
            )
            for ln in str(item.get("message", "")).splitlines() or [""]:
                print(f"   {ln}")
        elif phase in {"comment", "policy", "unicode-escape", "dead-code"}:
            print(f"{idx}. {item['path']}:{item['row']}:{item['column']}\n   {item['message']}")


def print_scan_targets(target_dirs: Iterable[Path]) -> None:
    print(f"[INFO] Scan targets: {', '.join(str(p.relative_to(ROOT_DIR)) for p in target_dirs)}")
