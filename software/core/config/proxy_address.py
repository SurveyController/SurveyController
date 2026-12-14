"""代理地址输入的本地保护，供界面、配置和网络入口共用。"""

from __future__ import annotations

import re

_AI_KEY = re.compile(r"^(?:https?://\s*)?(?:bearer\s+)?sk-", re.IGNORECASE)
_SK_DOMAIN = re.compile(r"^https?://sk-[\w-]+\.[\w.-]+(?=[:/?#]|$)", re.IGNORECASE)


def looks_like_ai_key(value: str) -> bool:
    """识别直接粘贴的密钥，以及误按提示给密钥添加协议头的情况。"""
    text = value.strip()
    return bool(_AI_KEY.match(text) and not _SK_DOMAIN.match(text))


def safe_proxy_address(value: str | None) -> str:
    text = (value or "").strip()
    return "" if looks_like_ai_key(text) else text
