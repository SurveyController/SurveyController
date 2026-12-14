from __future__ import annotations

from collections.abc import Callable, Mapping

from software.application.ports import PreferencesStorePort
from software.io.runtime_environment import preference_store

AI_PROVIDERS = {"custom": {"label": "OpenAI 兼容"}}

CUSTOM_API_PROTOCOLS = {
    "auto": {
        "label": "自动识别（兼容旧配置）",
        "description": "自动识别完整端点；只填 /v1 时自动尝试兼容协议",
    },
    "chat_completions": {
        "label": "OpenAI Chat Completions 协议",
        "description": "兼容 /chat/completions 协议",
    },
    "responses": {
        "label": "OpenAI Responses 协议",
        "description": "兼容 /responses 协议",
    },
}

UI_AI_PROTOCOLS: tuple[tuple[str, str], ...] = (
    ("chat_completions", "OpenAI Chat Completions 协议"),
    ("responses", "OpenAI Responses 协议"),
)

AI_MODE_PROVIDER = "provider"
QUESTION_TYPE_FILL = "fill_blank"
QUESTION_TYPE_MULTI = "multi_fill_blank"

_SYSTEM_PROMPT_BASE = (
    "你现在不是AI助手，而是一名有实际使用经验但不专业的普通用户。\n"
    "请按照“填写问卷/填空题”的方式作答，而不是进行解释或对话。\n\n"
    "回答规则：\n"
    "1. 只给出答案本身，不要解释原因，不要分析，不要教学\n"
    "2. 以个人体验和模糊印象为主，可以不确定、可以用模糊一些的表达\n"
    "3. 回答尽量简短，避免长句\n"
    "4. 不要使用专业术语或严谨表述\n\n"
    "请注意：\n"
    "- 不要像AI助手一样分点说明\n"
    "- 不要补充背景知识\n"
    "- 不要解释题目\n"
    "- 不要自称“作为AI”\n\n"
    "如果你的回答开始变得专业、详细或像在解释，请立即改回普通用户的随意回答风格。"
)

DEFAULT_SYSTEM_PROMPT_PROVIDER = (
    _SYSTEM_PROMPT_BASE + "\n\n多项填空补充规则：\n"
    '6. 当题目有多个空位时，按顺序只输出 JSON 字符串数组（示例：["答案1", "答案2"]）'
)

_DEFAULT_AI_SETTINGS: dict[str, str] = {
    "ai_mode": AI_MODE_PROVIDER,
    "provider": "custom",
    "api_key": "",
    "base_url": "",
    "api_protocol": "auto",
    "model": "",
    "system_prompt": DEFAULT_SYSTEM_PROMPT_PROVIDER,
}
_RUNTIME_AI_SETTINGS: dict[str, str] | None = None
_AI_SETTINGS_KEY_PREFIX = "ai/"
_PERSISTED_FIELDS: tuple[tuple[str, str], ...] = (
    ("mode", "ai_mode"),
    ("provider", "provider"),
    ("base_url", "base_url"),
    ("api_protocol", "api_protocol"),
    ("model", "model"),
    ("system_prompt", "system_prompt"),
)
_SETTINGS_STORE_FACTORY: Callable[[], PreferencesStorePort] | None = None

__all__ = [
    "AI_MODE_PROVIDER",
    "AI_PROVIDERS",
    "CUSTOM_API_PROTOCOLS",
    "DEFAULT_SYSTEM_PROMPT_PROVIDER",
    "QUESTION_TYPE_FILL",
    "QUESTION_TYPE_MULTI",
    "UI_AI_PROTOCOLS",
    "_normalize_custom_api_protocol",
    "configure_ai_settings_store",
    "get_ai_readiness_error",
    "get_ai_settings",
    "get_default_system_prompt",
    "reset_ai_settings",
    "save_ai_settings",
    "update_ai_session",
]


def get_default_system_prompt() -> str:
    return DEFAULT_SYSTEM_PROMPT_PROVIDER


def configure_ai_settings_store(
    store_factory: Callable[[], PreferencesStorePort] | None,
) -> None:
    global _SETTINGS_STORE_FACTORY, _RUNTIME_AI_SETTINGS
    _SETTINGS_STORE_FACTORY = store_factory
    _RUNTIME_AI_SETTINGS = None


def _get_settings_store() -> PreferencesStorePort:
    return preference_store() if _SETTINGS_STORE_FACTORY is None else _SETTINGS_STORE_FACTORY()


def _normalize_ai_settings(settings: dict[str, str]) -> dict[str, str]:
    provider = str(settings.get("provider") or "custom").strip()
    prompt = str(settings.get("system_prompt") or "").strip()
    settings["ai_mode"] = AI_MODE_PROVIDER
    settings["provider"] = provider if provider in AI_PROVIDERS else "custom"
    settings["api_key"] = str(settings.get("api_key") or "")
    settings["base_url"] = str(settings.get("base_url") or "").strip()
    settings["api_protocol"] = _normalize_custom_api_protocol(settings.get("api_protocol"))
    settings["model"] = str(settings.get("model") or "").strip()
    settings["system_prompt"] = (
        DEFAULT_SYSTEM_PROMPT_PROVIDER if not prompt or prompt == _SYSTEM_PROMPT_BASE else prompt
    )
    return settings


def _load_ai_settings_from_store() -> dict[str, str]:
    settings = dict(_DEFAULT_AI_SETTINGS)
    store = _get_settings_store()
    for store_key, field_key in _PERSISTED_FIELDS[1:]:
        settings[field_key] = str(
            store.value(f"{_AI_SETTINGS_KEY_PREFIX}{store_key}", settings[field_key]) or ""
        )
    return _normalize_ai_settings(settings)


def _ensure_runtime_settings() -> dict[str, str]:
    global _RUNTIME_AI_SETTINGS
    if _RUNTIME_AI_SETTINGS is None:
        _RUNTIME_AI_SETTINGS = _load_ai_settings_from_store()
    return _RUNTIME_AI_SETTINGS


def _persist_ai_settings(settings: dict[str, str]) -> None:
    store = _get_settings_store()
    for store_key, field_key in _PERSISTED_FIELDS:
        store.setValue(f"{_AI_SETTINGS_KEY_PREFIX}{store_key}", settings[field_key])
    store.sync()


def get_ai_settings() -> dict[str, str]:
    return _normalize_ai_settings(dict(_ensure_runtime_settings()))


def update_ai_session(config: dict[str, str]) -> dict[str, str]:
    global _RUNTIME_AI_SETTINGS
    normalized = _normalize_ai_settings({**_DEFAULT_AI_SETTINGS, **config})
    _RUNTIME_AI_SETTINGS = normalized
    _persist_ai_settings(normalized)
    return dict(normalized)


def save_ai_settings(
    ai_mode: str | None = None,
    provider: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    api_protocol: str | None = None,
    model: str | None = None,
    system_prompt: str | None = None,
) -> None:
    del ai_mode
    settings = _ensure_runtime_settings()
    for key, val in (
        ("provider", provider),
        ("api_key", api_key),
        ("base_url", base_url),
        ("api_protocol", api_protocol),
        ("model", model),
        ("system_prompt", system_prompt),
    ):
        if val is not None:
            settings[key] = str(val)
    _normalize_ai_settings(settings)
    _persist_ai_settings(settings)


def reset_ai_settings() -> None:
    global _RUNTIME_AI_SETTINGS
    store = _get_settings_store()
    for store_key, _ in _PERSISTED_FIELDS:
        store.remove(f"{_AI_SETTINGS_KEY_PREFIX}{store_key}")
    store.sync()
    _RUNTIME_AI_SETTINGS = dict(_DEFAULT_AI_SETTINGS)


def get_ai_readiness_error(config: Mapping[str, object] | None = None) -> str:
    settings = get_ai_settings() if config is None else dict(config)
    provider = str(settings.get("provider") or "custom").strip() or "custom"
    if provider not in AI_PROVIDERS:
        return "服务提供商无效"
    missing = [
        label
        for field, label in (("api_key", "API Key"), ("base_url", "Base URL"), ("model", "模型 ID"))
        if not str(settings.get(field) or "").strip()
    ]
    return f"缺少 {'、'.join(missing)}" if missing else ""


def _normalize_custom_api_protocol(value: object) -> str:
    protocol = str(value or "auto").strip().lower()
    return protocol if protocol in CUSTOM_API_PROTOCOLS else "auto"
