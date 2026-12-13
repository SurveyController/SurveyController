from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
FRAMEWORK_IMPORTS = ("PySide6", "qfluentwidgets", "software.ui")
NON_UI_ROOTS = (
    "software/application",
    "software/core",
    "software/network",
    "software/providers",
    "software/integrations",
    "software/io",
    "wjx/provider",
    "tencent/provider",
    "credamo/provider",
)


def _import_names(source: str) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def _is_forbidden(name: str) -> bool:
    return any(name == p or name.startswith(f"{p}.") for p in FRAMEWORK_IMPORTS)


def test_non_ui_layers_have_no_ui_or_qt_imports() -> None:
    violations = [
        f"{path.relative_to(PROJECT_ROOT)}: {name}"
        for rel in NON_UI_ROOTS
        for path in (PROJECT_ROOT / rel).rglob("*.py")
        for name in _import_names(path.read_text(encoding="utf-8"))
        if _is_forbidden(name)
    ]
    assert violations == []


def test_application_services_import_without_qt_application() -> None:
    script = (
        "import importlib.abc, sys\n"
        "class NoQt(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        if fullname.split('.')[0] in {'PySide6', 'qfluentwidgets'}:\n"
        "            raise AssertionError('Qt dependency leaked: ' + fullname)\n"
        "sys.meta_path.insert(0, NoQt())\n"
        "from CI.unit_tests.application.fakes import Harness\n"
        "from software.application.survey_parse_service import SurveyParseService\n"
        "from software.application.configuration import ConfigurationService\n"
        "from software.application.preferences import PreferencesService\n"
        "h = Harness()\n"
        "try:\n"
        "    h.start(); h.service.pause_run(); h.service.resume_run(); h.finish()\n"
        "finally:\n"
        "    h.close()\n"
        "assert not any(n.startswith('PySide6') for n in sys.modules)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
