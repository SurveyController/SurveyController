from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Signal

from software.ui.helpers.proxy_access import (
    load_benefit_supported_areas,
    test_custom_proxy_api,
)


class _BenefitAreaPrefetchWorker(QObject):
    finished = Signal(bool, str)

    def __init__(
        self,
        force_refresh: bool = False,
        *,
        loader: Callable[..., Any] | None = None,
    ):
        super().__init__()
        self._force_refresh = bool(force_refresh)
        self._loader = loader or load_benefit_supported_areas

    def run(self):
        try:
            self._loader(force_refresh=self._force_refresh)
            self.finished.emit(True, "")
        except Exception as exc:
            self.finished.emit(False, str(exc))


class _ProxyApiTestWorker(QObject):
    finished = Signal(bool, str, list)

    def __init__(
        self,
        url: str,
        *,
        tester: Callable[[str], tuple[bool, str, list[Any]]] | None = None,
    ):
        super().__init__()
        self.url = str(url or "")
        self._tester = tester or test_custom_proxy_api

    def run(self):
        success, error, proxies = self._tester(self.url)
        self.finished.emit(success, error, proxies)
