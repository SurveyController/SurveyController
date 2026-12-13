import os
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from software.ui.widgets import config_drawer


@pytest.fixture
def drawer(qtbot, tmp_path, monkeypatch):
    host = QWidget()
    host.resize(800, 600)
    qtbot.addWidget(host)
    monkeypatch.setattr(
        config_drawer, "get_user_config_directory", lambda: str(tmp_path / "configs")
    )
    monkeypatch.setattr(
        config_drawer, "get_legacy_runtime_config_path", lambda: str(tmp_path / "legacy.json")
    )
    selected = []
    widget = config_drawer.ConfigDrawer(host, selected.append)
    widget._slide_anim.setDuration(0)
    host.show()
    widget.open_drawer()
    yield widget, selected


def test_drawer_filters_sorts_and_loads_exact_file(drawer, tmp_path):
    widget, selected = drawer
    assert widget.empty_label.isVisible()
    assert not widget.list_widget.isVisible()
    directory = tmp_path / "configs"
    (directory / "example.json").mkdir()
    (directory / "notes.txt").touch()
    older = tmp_path / "legacy.json"
    newest = directory / "saved.JSON"
    older.write_text("{}", encoding="utf-8")
    newest.write_text("{}", encoding="utf-8")
    os.utime(older, (1000000000, 1000000000))
    widget.refresh()
    assert widget.list_widget.isVisible()
    assert not widget.empty_label.isVisible()
    assert widget.list_widget.count() == 2
    first = widget.list_widget.item(0)
    last = widget.list_widget.item(1)
    assert first.data(Qt.ItemDataRole.UserRole) == str(newest)
    assert "旧位置" in last.text()
    older.unlink()
    widget.list_widget.itemDoubleClicked.emit(last)
    assert selected == []
    assert widget.isVisible()
    widget.list_widget.itemDoubleClicked.emit(first)
    assert selected == [str(newest)]
    assert not widget.isVisible()
    assert not widget._overlay.isVisible()


def test_drawer_tracks_parent_size_and_closes_on_overlay_click(drawer, qtbot):
    widget, selected = drawer
    host = widget.parentWidget()
    host.resize(950, 720)
    widget.sync_to_parent()
    assert widget.geometry().right() == host.rect().right()
    assert widget.height() == host.height()
    assert widget._overlay.geometry() == host.rect()
    qtbot.mouseClick(widget._overlay, Qt.MouseButton.LeftButton)
    assert not widget.isVisible()
    assert not widget._overlay.isVisible()
    assert selected == []


def test_folder_open_failure_dialog_releases_reference(drawer, qtbot, monkeypatch, tmp_path):
    widget, _ = drawer
    open_url = Mock(return_value=False)
    monkeypatch.setattr(config_drawer.QDesktopServices, "openUrl", open_url)
    widget.folder_btn.click()
    open_url.assert_called_once()
    assert os.path.normpath(open_url.call_args.args[0].toLocalFile()) == str(tmp_path / "configs")
    dialog = widget._folder_error_box
    assert dialog.isVisible()
    dialog.reject()
    qtbot.waitUntil(lambda: widget._folder_error_box is None)
