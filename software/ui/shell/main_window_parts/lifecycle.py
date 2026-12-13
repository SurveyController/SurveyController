from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFileDialog, QWidget
from qfluentwidgets import MessageBox, PushButton

from software.app.config import app_settings, get_bool_from_qsettings
from software.app.user_paths import get_user_config_directory, get_user_local_data_root
from software.core.config.schema import RuntimeConfig
from software.logging.log_utils import finalize_session_log_persistence, log_suppressed_exception


class MainWindowLifecycleMixin:
    _is_closing: bool = False
    _close_request_pending: bool = False
    _close_request_confirmed: bool = False
    _quota_redeem_dialog: Any = None
    _async_dialog_refs: list[Any]
    dashboard: Any = None

    if TYPE_CHECKING:
        _boot_splash: Any
        _random_ip_quota_auto_sync_timer: Any
        _skip_save_on_close: bool
        _base_window_title: str
        workbench: Any
        controller: Any

        def close(self) -> bool: ...
        def _stop_update_check_worker(self) -> None: ...
        def _cancel_startup_update_check(self) -> None: ...

    def _cleanup_runtime_resources_on_close(self) -> None:
        self._is_closing = True
        for label, action in (
            (
                "closeEvent: mark dashboard closing",
                lambda: setattr(self.dashboard, "_is_closing", True) if self.dashboard else None,
            ),
            (
                "closeEvent: self._random_ip_quota_auto_sync_timer.stop()",
                lambda: self._random_ip_quota_auto_sync_timer.stop(),
            ),
            (
                "closeEvent: self.controller.request_shutdown_for_close()",
                lambda: self.controller.request_shutdown_for_close(),
            ),
            (
                "closeEvent: self._boot_splash.cleanup()",
                lambda: self._boot_splash.cleanup() if self._boot_splash else None,
            ),
            (
                "closeEvent: execution_panel.cleanup()",
                lambda: (
                    panel.cleanup()
                    if (panel := getattr(self.dashboard, "execution_panel", None)) is not None
                    and hasattr(panel, "cleanup")
                    else None
                ),
            ),
            (
                "closeEvent: self._stop_update_check_worker()",
                lambda: self._stop_update_check_worker(),
            ),
            (
                "closeEvent: self._cancel_startup_update_check()",
                lambda: self._cancel_startup_update_check(),
            ),
            (
                "closeEvent: self._quota_redeem_dialog.close()",
                lambda: self._quota_redeem_dialog.close() if self._quota_redeem_dialog else None,
            ),
        ):
            try:
                action()
            except Exception as exc:
                log_suppressed_exception(label, exc)

        try:
            for dialog in list(getattr(self, "_async_dialog_refs", []) or []):
                try:
                    dialog.close()
                except Exception as dialog_exc:
                    log_suppressed_exception("closeEvent: async_dialog.close()", dialog_exc)
        except Exception as exc:
            log_suppressed_exception("closeEvent: async dialogs cleanup", exc)

    def _persist_last_session_log(self) -> None:
        try:
            finalize_session_log_persistence(get_user_local_data_root())
        except Exception as exc:
            logging.warning("保存日志失败: %s", exc)

    def _collect_current_config_snapshot(self):
        return self.workbench.build_current_config_snapshot()

    def _confirm_exit_box(self, title: str, content: str) -> bool:
        box = MessageBox(title, content, cast(QWidget, self))
        box.yesButton.setText("退出")
        box.cancelButton.setText("取消")
        return bool(box.exec())

    def _save_config_via_dialog(self, cfg) -> bool:
        configs_dir = get_user_config_directory()
        os.makedirs(configs_dir, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(
            cast(QWidget, self), "保存配置", configs_dir, "JSON 文件 (*.json);;所有文件 (*.*)"
        )
        if not path:
            return self._confirm_exit_box("确认", "未保存配置，是否继续退出？")
        from software.io.config.store import save_config

        save_config(cfg, path, include_secrets=True)
        logging.info("配置已保存到: %s", path)
        return True

    def _confirm_close_with_optional_save(self) -> bool:
        if self._skip_save_on_close or not get_bool_from_qsettings(
            app_settings().value("ask_save_on_close"), True
        ):
            self._persist_last_session_log()
            return True

        box = MessageBox("保存配置", "是否保存当前配置？", cast(QWidget, self))
        box.yesButton.setText("保存")
        box.cancelButton.setText("取消")
        no_btn = PushButton("不保存", getattr(box, "buttonGroup", box))
        box.buttonLayout.insertWidget(1, no_btn)
        no_btn.clicked.connect(lambda: box.done(2))
        if (widget := getattr(box, "widget", None)) is not None and hasattr(widget, "raise_"):
            widget.raise_()
        reply = box.exec()
        if reply == 0 or not reply:
            return False

        try:
            ctrl = self.controller
            if (
                getattr(ctrl, "running", False)
                or getattr(ctrl, "_starting", False)
                or getattr(ctrl, "is_initializing", lambda: False)()
            ):
                ctrl.stop_run()
        except Exception as exc:
            log_suppressed_exception(
                "_confirm_close_with_optional_save: stop_run", exc, level=logging.WARNING
            )

        if reply == 1 or reply is True:
            try:
                if not self._save_config_via_dialog(self._collect_current_config_snapshot()):
                    return False
            except Exception as exc:
                logging.error("保存配置失败: %s", exc, exc_info=True)
                if not self._confirm_exit_box("错误", f"保存配置失败：{exc}\n\n是否继续退出？"):
                    return False

        self._persist_last_session_log()
        return True

    def _schedule_deferred_close_confirmation(self) -> None:
        if self._close_request_pending or self._close_request_confirmed:
            return
        self._close_request_pending = True

        def _continue_close() -> None:
            self._close_request_pending = False
            if not self._confirm_close_with_optional_save():
                return
            self._close_request_confirmed = True
            try:
                self.close()
            except Exception as exc:
                self._close_request_confirmed = False
                log_suppressed_exception(
                    "_schedule_deferred_close_confirmation: self.close()",
                    exc,
                    level=logging.WARNING,
                )

        QTimer.singleShot(0, cast(QWidget, self), _continue_close)

    def _finalize_confirmed_close(self) -> None:
        self._close_request_confirmed = False
        self._cleanup_runtime_resources_on_close()

    def _load_saved_config(self):
        try:
            cfg = self.controller.load_saved_config(strict=False)
        except Exception as exc:
            logging.warning("加载默认配置失败: %s", exc)
            cfg = RuntimeConfig()
        self.workbench.apply_config(cfg)
        self.controller.refresh_random_ip_counter(ensure_account_session=True)

    def _on_random_ip_counter_update(self, count: float, limit: float, custom_api: bool) -> None:
        self._refresh_title_random_ip_user_id()

    def _refresh_title_random_ip_user_id(self) -> None:
        user_id, authenticated = 0, False
        try:
            snapshot = self.controller.get_proxy_session_snapshot()
            authenticated = bool(snapshot.get("authenticated"))
            user_id = int(snapshot.get("user_id") or 0)
        except Exception as exc:
            log_suppressed_exception(
                "_refresh_title_random_ip_user_id snapshot", exc, level=logging.WARNING
            )
        title_label = getattr(getattr(self, "titleBar", None), "titleLabel", None)
        if title_label is None:
            return
        suffix = (
            f" <span style='color:#8A8A8A;'>({user_id})</span>"
            if authenticated and user_id > 0
            else ""
        )
        try:
            title_label.setTextFormat(Qt.TextFormat.RichText)
            title_label.setText(f"{self._base_window_title}{suffix}")
            title_label.adjustSize()
        except Exception as exc:
            log_suppressed_exception(
                "_refresh_title_random_ip_user_id render", exc, level=logging.WARNING
            )
