from __future__ import annotations

import software.app.runtime_paths as runtime_paths


def test_runtime_and_bundle_directories(monkeypatch) -> None:
    monkeypatch.setattr(runtime_paths.sys, "frozen", False, raising=False)
    monkeypatch.setattr(runtime_paths, "_get_repo_root", lambda: "D:/repo")
    assert runtime_paths.get_runtime_directory() == "D:/repo"

    monkeypatch.setattr(runtime_paths.sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        runtime_paths.sys, "executable", "D:/App/lib/SurveyController.exe", raising=False
    )
    assert runtime_paths.get_runtime_directory().replace("\\", "/") == "D:/App"

    monkeypatch.setattr(runtime_paths.sys, "_MEIPASS", "D:/bundle", raising=False)
    monkeypatch.setattr(
        runtime_paths.sys, "executable", "D:/App/SurveyController.exe", raising=False
    )
    assert runtime_paths.get_bundle_resource_root().replace("\\", "/") == "D:/bundle"


def test_assets_and_resource_paths(monkeypatch) -> None:
    monkeypatch.setattr(runtime_paths, "get_bundle_resource_root", lambda: "D:/bundle")
    monkeypatch.setattr(runtime_paths.sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        runtime_paths.sys, "executable", "D:/App/SurveyController.exe", raising=False
    )
    monkeypatch.setattr(
        runtime_paths.os.path, "isdir", lambda p: p.replace("\\", "/") == "D:/App/assets"
    )
    assert runtime_paths.get_assets_directory().replace("\\", "/") == "D:/App/assets"

    monkeypatch.setattr(runtime_paths.sys, "frozen", False, raising=False)
    monkeypatch.setattr(runtime_paths.os.path, "isdir", lambda _p: False)
    assert runtime_paths.get_assets_directory().replace("\\", "/") == "D:/bundle/assets"
    assert (
        runtime_paths.get_resource_path("assets/../assets/icon.ico").replace("\\", "/")
        == "D:/bundle/assets/icon.ico"
    )
