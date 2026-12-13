from __future__ import annotations

import os

import software.app.frozen_runtime as frozen_runtime


def test_prepare_frozen_runtime_noops_and_registers_dll_and_qt_paths(monkeypatch) -> None:
    monkeypatch.setenv("PATH", "old-path")
    monkeypatch.setattr(frozen_runtime.sys, "frozen", False, raising=False)
    frozen_runtime.prepare_frozen_runtime()
    assert frozen_runtime.os.environ["PATH"] == "old-path"

    added_dirs: list[str] = []
    dll_dirs = ["D:/App/lib/PySide6", "D:/App/lib/PySide6/Qt/libexec", "D:/App/lib/shiboken6"]
    existing = {*dll_dirs, "D:/App/lib/PySide6/plugins"}
    monkeypatch.setattr(frozen_runtime.sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        frozen_runtime.sys, "executable", "D:/App/lib/SurveyController.exe", raising=False
    )
    monkeypatch.setattr(frozen_runtime.os.path, "isdir", lambda p: p.replace("\\", "/") in existing)
    monkeypatch.setattr(
        frozen_runtime.os,
        "add_dll_directory",
        lambda p: added_dirs.append(p.replace("\\", "/")),
        raising=False,
    )
    frozen_runtime.prepare_frozen_runtime()

    expected_prefix = os.pathsep.join([*dll_dirs, ""])
    assert frozen_runtime.os.environ["PATH"].replace("\\", "/").startswith(expected_prefix)
    assert (
        frozen_runtime.os.environ["QT_PLUGIN_PATH"].replace("\\", "/")
        == "D:/App/lib/PySide6/plugins"
    )
    assert added_dirs == dll_dirs
