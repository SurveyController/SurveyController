from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]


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
