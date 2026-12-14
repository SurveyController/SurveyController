from __future__ import annotations

import logging
import os
from pathlib import Path
from unittest.mock import patch

import pytest

import software.logging.log_utils as log_utils
from software.logging.log_utils import (
    LogBufferEntry,
    export_full_log_to_file,
    finalize_session_log_persistence,
    prune_session_log_files,
    reset_deduped_log_message,
)


@pytest.fixture(autouse=True)
def _cleanup_session_log():
    yield
    reset_deduped_log_message("test_random_ip_sync_failure")
    if handler := getattr(log_utils, "_SESSION_LOG_HANDLER", None):
        handler.close()
    log_utils._SESSION_LOG_HANDLER = None
    log_utils._SESSION_LOG_PATH = ""
    log_utils._DELETE_SESSION_LOG_ON_SHUTDOWN = False


def test_export_full_log_to_file_prefers_session_file_and_falls_back_to_buffer(
    tmp_path: Path,
) -> None:
    source, target = tmp_path / "session.log", tmp_path / "exported.log"
    handler = logging.FileHandler(source, mode="a", encoding="utf-8")
    assert handler.stream is not None
    handler.stream.write("第一行\n第二行\n")
    handler.flush()
    log_utils._SESSION_LOG_HANDLER, log_utils._SESSION_LOG_PATH = handler, str(source)
    exported = export_full_log_to_file(
        str(tmp_path),
        str(target),
        fallback_records=[LogBufferEntry(text="缓冲区内容", category="INFO")],
    )
    assert exported == str(target) and target.read_text(encoding="utf-8") == "第一行\n第二行\n"
    handler.close()
    log_utils._SESSION_LOG_HANDLER, log_utils._SESSION_LOG_PATH = None, ""

    buf_target = tmp_path / "buffer.log"
    exported2 = export_full_log_to_file(
        str(tmp_path),
        str(buf_target),
        fallback_records=[
            LogBufferEntry(text="缓冲一", category="INFO"),
            LogBufferEntry(text="缓冲二", category="WARNING"),
        ],
    )
    assert (
        exported2 == str(buf_target) and buf_target.read_text(encoding="utf-8") == "缓冲一\n缓冲二"
    )


def test_prune_session_log_files_keeps_recent_files_only(tmp_path: Path) -> None:
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    files = []
    for i in range(3):
        p = logs_dir / f"session_20250101_00000{i}.log"
        p.write_text(p.name, encoding="utf-8")
        os.utime(p, (100 + i, 100 + i))
        files.append(p)
    assert prune_session_log_files(str(tmp_path), 2) == 1
    assert not files[0].exists() and files[1].exists() and files[2].exists()


def test_finalize_session_log_persistence_enabled_and_disabled(tmp_path: Path) -> None:
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    source = logs_dir / "session_20250101_000003.log"
    handler = logging.FileHandler(source, mode="a", encoding="utf-8")
    assert handler.stream is not None
    handler.stream.write("本次日志\n")
    handler.flush()
    log_utils._SESSION_LOG_HANDLER, log_utils._SESSION_LOG_PATH = handler, str(source)
    stale = []
    for i in range(2):
        p = logs_dir / f"session_20250101_00000{i}.log"
        p.write_text("旧日志\n", encoding="utf-8")
        os.utime(p, (100 + i, 100 + i))
        stale.append(p)
    os.utime(source, (200, 200))
    with patch("software.logging.log_utils.get_auto_save_log_settings", return_value=(True, 2)):
        finalize_session_log_persistence(str(tmp_path))
    last = logs_dir / "last_session.log"
    assert last.read_text(encoding="utf-8") == "本次日志\n"
    assert source.exists() and stale[1].exists() and not stale[0].exists()
    assert not log_utils._DELETE_SESSION_LOG_ON_SHUTDOWN

    with patch("software.logging.log_utils.get_auto_save_log_settings", return_value=(False, 10)):
        finalize_session_log_persistence(str(tmp_path))
    assert not last.exists() and log_utils._DELETE_SESSION_LOG_ON_SHUTDOWN
