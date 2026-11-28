from __future__ import annotations

from typing import Optional

from surveycore.core.user_agent import UserAgentProfile

from software.core.task import ExecutionState
from software.network.session_policy import (
    _select_user_agent_for_session,
)


class AsyncProxySession:
    def __init__(self, *, state: ExecutionState) -> None:
        self.state = state
        self.proxy_address: Optional[str] = None
        self.user_agent_profile: Optional[UserAgentProfile] = None

    async def select_user_agent(self) -> Optional[str]:
        profile = _select_user_agent_for_session(self.state)
        self.user_agent_profile = profile
        return profile.ua if profile is not None else None

    def set_current_submit_proxy(self, proxy_address: str | None) -> None:
        self.proxy_address = str(proxy_address or "").strip() or None

    def clear_current_submit_proxy(self) -> None:
        self.proxy_address = None
        self.user_agent_profile = None

    def release_current_proxy(self) -> None:
        self.clear_current_submit_proxy()


__all__ = ["AsyncProxySession"]
