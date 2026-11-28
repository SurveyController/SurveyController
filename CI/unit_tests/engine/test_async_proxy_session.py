from __future__ import annotations

import asyncio
from types import SimpleNamespace

import software.core.engine.async_proxy_session as proxy_session_module
from software.core.engine.async_proxy_session import AsyncProxySession
from software.core.task import ExecutionConfig, ExecutionState


class AsyncProxySessionTests:
    def test_select_user_agent_caches_selected_profile(self, monkeypatch) -> None:
        profile = SimpleNamespace(category="mobile", ua="UA", label="安卓手机浏览器")
        monkeypatch.setattr(
            proxy_session_module,
            "_select_user_agent_for_session",
            lambda *_args, **_kwargs: profile,
            raising=False,
        )

        config = ExecutionConfig(random_user_agent_enabled=True)
        state = ExecutionState(config=config)
        session = AsyncProxySession(state=state)

        ua = asyncio.run(session.select_user_agent())

        assert ua == "UA"
        assert session.user_agent_profile is profile
