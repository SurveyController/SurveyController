from __future__ import annotations

from typing import Any, Callable, Protocol

from PySide6.QtCore import QThread, QTimer
from PySide6.QtWidgets import QHBoxLayout, QWidget


class MainWindowHostProtocol(Protocol):
    titleBar: Any
    dashboard: Any
    workbench: Any
    workbench_state: Any
    strategy_page: Any
    controller: Any
    update_info: dict[str, Any] | None
    _boot_splash: Any
    _log_page: Any
    _settings_page: Any
    _quota_redeem_dialog: Any
    _async_dialog_refs: list[Any]
    _random_ip_quota_auto_sync_timer: QTimer
    _update_check_thread: QThread | None
    _update_check_worker: Any
    _startup_update_check_timer: QTimer | None
    _startup_update_check_completed: bool
    _startup_update_notification_timer: QTimer | None
    _startup_update_pending_info: dict[str, Any] | None
    _title_bar_status_container: QWidget | None
    _title_bar_status_layout: QHBoxLayout | None
    _unknown_badge: Any
    _skip_save_on_close: bool
    _base_window_title: str
    _is_closing: bool
    _close_request_pending: bool
    _close_request_confirmed: bool
    _toast: Callable[..., Any]

    def close(self) -> bool: ...
    def isVisible(self) -> bool: ...
    def isMinimized(self) -> bool: ...
    def isActiveWindow(self) -> bool: ...
    def request_confirm_dialog(self, *args: Any, **kwargs: Any) -> Any: ...
    def show_message_dialog(self, *args: Any, **kwargs: Any) -> Any: ...
    def _stop_update_check_worker(self) -> None: ...
    def _cancel_startup_update_check(self) -> None: ...
