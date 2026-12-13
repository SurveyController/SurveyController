import runpy
import tomllib
from pathlib import Path

import pytest

from software.app import frozen_runtime


def test_briefcase_sources_and_launchers(monkeypatch):
    root = Path(__file__).resolve().parents[3]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    sources = project["tool"]["briefcase"]["app"]["surveycontroller"]["sources"]
    assert all((root / name).exists() for name in sources)
    monkeypatch.setattr(frozen_runtime, "launch", lambda: 17)
    for path in [root / "SurveyController.py", root / "surveycontroller" / "__main__.py"]:
        with pytest.raises(SystemExit) as exit_info:
            runpy.run_path(str(path), run_name="__main__")
        assert exit_info.value.code == 17
