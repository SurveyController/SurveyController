from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import tempfile
from pathlib import Path

from software.core.config.codec import deserialize_runtime_config, serialize_runtime_config
from software.core.config.schema import RuntimeConfig
from software.io.runtime_environment import (
    default_config_path as get_default_runtime_config_path,
)
from software.io.runtime_environment import (
    legacy_config_path as get_legacy_runtime_config_path,
)

__all__ = [
    "_sanitize_filename",
    "build_default_config_filename",
    "load_config",
    "save_config",
]

_JSON_COMMENT_RE = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.DOTALL)


def _sanitize_filename(value: str | None, max_length: int = 80) -> str:
    normalized = "".join(ch for ch in (value or "") if ch.isprintable()).strip().replace(" ", "_")
    sanitized = "".join(ch for ch in normalized if ch not in '\\/:*?"<>|')
    return sanitized[:max_length] if sanitized else "wjx_config"


def _default_config_path() -> str:
    return get_default_runtime_config_path()


def _default_config_read_path() -> str:
    current_path = _default_config_path()
    if os.path.exists(current_path):
        return current_path
    legacy_path = get_legacy_runtime_config_path()
    return legacy_path if legacy_path and os.path.exists(legacy_path) else current_path


def build_default_config_filename(survey_title: str | None = None) -> str:
    title = _sanitize_filename(survey_title or "")
    return f"{title}.json" if title else "wjx_config.json"


def _strip_json_comments(raw_text: str) -> str:
    text = str(raw_text or "").lstrip("\ufeff")
    if not text:
        return ""
    return _JSON_COMMENT_RE.sub(lambda m: m.group(0) if m.group(0).startswith('"') else "", text)


def load_config(path: str | None = None, *, strict: bool = False) -> RuntimeConfig:
    config_path = os.fspath(path or _default_config_read_path())
    if not os.path.exists(config_path):
        return RuntimeConfig()
    try:
        with open(config_path, encoding="utf-8") as fp:
            clean_text = _strip_json_comments(fp.read())
        if not clean_text.strip():
            if not strict and os.path.abspath(config_path) == os.path.abspath(
                _default_config_path()
            ):
                try:
                    with open(config_path, "w", encoding="utf-8") as fp:
                        fp.write("{}\n")
                except Exception as repair_exc:
                    logging.info("自动修复空配置失败: %s -> %s", config_path, repair_exc)
            raise ValueError("配置文件为空")
        payload = json.loads(clean_text)
    except Exception as exc:
        error_message = f"读取配置失败: {config_path} -> {exc}"
        if strict:
            logging.error(error_message)
            raise ValueError(error_message) from exc
        logging.warning(error_message)
        return RuntimeConfig()

    if not isinstance(payload, dict):
        error_message = f"读取配置失败: {config_path} -> JSON 顶层必须是对象"
        if strict:
            raise ValueError(error_message)
        logging.warning(error_message)
        return RuntimeConfig()

    try:
        return deserialize_runtime_config(payload)
    except Exception as exc:
        error_message = f"配置不兼容: {config_path} -> {exc}"
        if strict:
            raise ValueError(error_message) from exc
        logging.warning(error_message)
        return RuntimeConfig()


def save_config(
    config: RuntimeConfig, path: str | None = None, *, include_secrets: bool = False
) -> str:
    config_path = os.fspath(path or _default_config_path())
    parent = os.path.dirname(config_path) or "."
    os.makedirs(parent, exist_ok=True)
    payload = serialize_runtime_config(config, include_secrets=include_secrets)
    descriptor, temporary_path = tempfile.mkstemp(
        prefix=f".{Path(config_path).name}.", suffix=".tmp", dir=parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as fp:
            json.dump(payload, fp, ensure_ascii=False, indent=2)
            fp.write("\n")
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(temporary_path, config_path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(descriptor)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary_path)
        raise
    return config_path
