from __future__ import annotations

import json
from pathlib import Path

import pytest

import software.io.config.store as config_store
from software.core.config.schema import RuntimeConfig


def _patch_default_paths(monkeypatch, default_path: Path, legacy_path: Path | None = None) -> None:
    monkeypatch.setattr(config_store, "_default_config_path", lambda: str(default_path))
    monkeypatch.setattr(
        config_store,
        "get_legacy_runtime_config_path",
        lambda: str(legacy_path) if legacy_path is not None else None,
    )


def test_sanitize_comments_and_load_paths(monkeypatch, tmp_path: Path) -> None:
    sanitized = config_store._sanitize_filename('  A / B: C*? "<>|  ')
    assert sanitized == "A__B_C_" and not any(ch in sanitized for ch in '\\/:*?"<>|')
    assert config_store._sanitize_filename("x" * 100, max_length=8) == "x" * 8
    assert config_store._sanitize_filename(" \n\t ") == "wjx_config"
    assert config_store._sanitize_filename(None) == "wjx_config"
    assert config_store.build_default_config_filename("问卷 / 标题") == "问卷__标题.json"
    assert config_store.build_default_config_filename("") == "wjx_config.json"

    raw = '{"url": "https://example.com/a//b", "note": "/* keep */"} // remove me\n'
    assert json.loads(config_store._strip_json_comments(raw)) == {
        "url": "https://example.com/a//b",
        "note": "/* keep */",
    }
    p = tmp_path / "config.json"
    p.write_text(
        '{\n  // 注释\n  "url": "https://www.wjx.cn/vm/demo.aspx",\n  "target": "9",\n  "threads": 3\n}\n',
        encoding="utf-8",
    )
    cfg = config_store.load_config(str(p), strict=True)
    assert (cfg.url, cfg.target, cfg.threads) == ("https://www.wjx.cn/vm/demo.aspx", 9, 3)

    missing = config_store.load_config(str(tmp_path / "missing.json"))
    assert isinstance(missing, RuntimeConfig) and missing.url == ""
    bad_p = tmp_path / "bad.json"
    bad_p.write_text("{bad json", encoding="utf-8")
    assert config_store.load_config(str(bad_p), strict=False).url == ""

    empty_p = tmp_path / "empty.json"
    empty_p.write_text("", encoding="utf-8")
    _patch_default_paths(monkeypatch, empty_p)
    assert isinstance(config_store.load_config(strict=False), RuntimeConfig)
    assert empty_p.read_text(encoding="utf-8") == "{}\n"

    unk = tmp_path / "legacy_keys.json"
    unk.write_text('{"url": "https://example.test", "random_proxy_api": "old"}', encoding="utf-8")
    assert config_store.load_config(str(unk), strict=True).url == "https://example.test"


@pytest.mark.parametrize(
    ("content", "match"), [("{bad json", "读取配置失败"), ("[]", "JSON 顶层必须是对象")]
)
def test_load_config_strict_rejects_invalid_payloads(
    tmp_path: Path, content: str, match: str
) -> None:
    path = tmp_path / "bad.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        config_store.load_config(str(path), strict=True)


def test_default_legacy_save_secrets_and_atomic_failure(monkeypatch, tmp_path: Path) -> None:
    default_p, legacy_p = tmp_path / "configs" / "config.json", tmp_path / "config.json"
    legacy_txt = '{"url": "https://legacy.test"}\n'
    legacy_p.write_text(legacy_txt, encoding="utf-8")
    _patch_default_paths(monkeypatch, default_p, legacy_p)

    assert config_store.load_config(strict=True).url == "https://legacy.test"
    assert legacy_p.read_text(encoding="utf-8") == legacy_txt and not default_p.exists()
    assert config_store.save_config(RuntimeConfig(url="https://new.test")) == str(default_p)
    assert config_store.load_config(str(default_p), strict=True).url == "https://new.test"
    assert legacy_p.read_text(encoding="utf-8") == legacy_txt

    default_p.write_text('{"url": "https://current.test"}\n', encoding="utf-8")
    assert config_store.load_config(strict=True).url == "https://current.test"
    assert legacy_p.read_text(encoding="utf-8") == legacy_txt

    nested = tmp_path / "nested" / "config.json"
    assert config_store.save_config(
        RuntimeConfig(url="https://example.test", target=12, ai_api_key="export-only"), str(nested)
    ) == str(nested)
    payload = json.loads(nested.read_text(encoding="utf-8"))
    assert payload["url"] == "https://example.test" and "ai_api_key" not in payload
    assert config_store.load_config(str(nested), strict=True).target == 12

    export_p = tmp_path / "export.json"
    config_store.save_config(
        RuntimeConfig(ai_api_key="export-only"), str(export_p), include_secrets=True
    )
    assert json.loads(export_p.read_text(encoding="utf-8"))["ai_api_key"] == "export-only"

    existing = tmp_path / "existing.json"
    orig = '{"url": "https://existing.test"}\n'
    existing.write_text(orig, encoding="utf-8")
    monkeypatch.setattr(
        config_store.os,
        "replace",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("replace failed")),
    )
    with pytest.raises(OSError, match="replace failed"):
        config_store.save_config(RuntimeConfig(url="https://new.test"), str(existing))
    assert existing.read_text(encoding="utf-8") == orig and list(tmp_path.glob("*.tmp")) == []
