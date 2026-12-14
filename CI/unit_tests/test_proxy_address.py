from __future__ import annotations

from unittest.mock import Mock

import pytest

from software.core.config.codec import (
    build_runtime_config_snapshot,
    normalize_runtime_config_payload,
    serialize_runtime_config,
)
from software.core.config.schema import RuntimeConfig
from software.network.proxy.api import provider
from software.network.proxy.policy import source


@pytest.mark.parametrize("prefix", ["", "https://", "HTTP://", "Bearer ", " https:// "])
def test_proxy_key_never_reaches_network_or_config(monkeypatch, prefix):
    get = Mock()
    monkeypatch.setattr(provider.http_client, "get", get)
    value = prefix + "sk-EXAMPLE-TEST-ONLY"
    cfg = RuntimeConfig(proxy_source="custom", custom_proxy_api=value)
    assert not normalize_runtime_config_payload({"custom_proxy_api": value}).custom_proxy_api
    assert not build_runtime_config_snapshot(cfg).custom_proxy_api
    for include in (False, True):
        assert not serialize_runtime_config(cfg, include_secrets=include)["custom_proxy_api"]
    with pytest.raises(ValueError, match="AI 密钥"):
        source.set_proxy_api_override(value)
    assert provider.test_custom_proxy_api(value) == (False, "代理提取地址不能填写 AI 密钥", [])
    get.assert_not_called()


@pytest.mark.parametrize(
    "url", ["https://sk-proxy.example.test/path", "http://proxy.example.test/?token=sk-id"]
)
def test_regular_proxy_addresses_round_trip(url):
    cfg = RuntimeConfig(proxy_source="custom", custom_proxy_api=url)
    assert normalize_runtime_config_payload(serialize_runtime_config(cfg)).custom_proxy_api == url
