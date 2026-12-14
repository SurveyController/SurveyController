from __future__ import annotations

import contextlib
import logging
from concurrent.futures import Future
from typing import TYPE_CHECKING, Any, cast

from packaging.version import Version
from PySide6.QtCore import QObject, Qt, QThread, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QWidget
from qfluentwidgets import IndeterminateProgressRing, InfoBadge

from software.app.app_info import APP_VERSION
from software.app.config import app_settings, get_bool_from_qsettings
from software.ui.helpers.layout_helpers import make_hbox, make_spinner
from software.ui.helpers.qfluent_compat import QFluentCompat

_BADGE_ATTRS = ("_latest_badge", "_outdated_badge", "_preview_badge", "_unknown_badge")


class MainWindowUpdateMixin:
    _boot_splash: Any = None
    _update_check_thread: QThread | None = None
    _update_check_worker: Any = None
    _startup_update_check_timer: QTimer | None = None
    _startup_update_check_completed: bool = False
    _startup_update_notification_timer: QTimer | None = None
    _startup_update_pending_info: dict | None = None
    _title_bar_status_container: QWidget | None = None
    _title_bar_status_layout: QHBoxLayout | None = None
    _update_checking_spinner: IndeterminateProgressRing | None = None
    _latest_badge: InfoBadge | None = None
    _outdated_badge: InfoBadge | None = None
    _preview_badge: InfoBadge | None = None
    _unknown_badge: InfoBadge | None = None
    update_info: dict[str, str | bool] | None = None

    if TYPE_CHECKING:

        def request_confirm_dialog(self, title: str, message: str, /) -> Future[bool]: ...

        titleBar: Any
        isVisible: Any
        isMinimized: Any
        isActiveWindow: Any

    @staticmethod
    def _is_preview_version() -> bool:
        return Version(APP_VERSION).is_prerelease

    def _check_update_on_startup(self):
        if not get_bool_from_qsettings(app_settings().value("auto_check_update"), True):
            self._startup_update_check_completed = True
            return
        self._schedule_timer(
            "_startup_update_check_timer", self._on_startup_update_check_timeout, 800
        )

    def _schedule_timer(self, attr: str, callback: Any, delay_ms: int) -> None:
        timer = getattr(self, attr, None)
        if timer is None:
            timer = QTimer(cast(QObject, self))
            timer.setSingleShot(True)
            timer.timeout.connect(callback)
            setattr(self, attr, timer)
        timer.start(max(int(delay_ms), 0))

    def _cancel_startup_update_check(self) -> None:
        for timer in (self._startup_update_check_timer, self._startup_update_notification_timer):
            if timer is not None:
                timer.stop()

    def _on_startup_update_check_timeout(self) -> None:
        if not self._startup_update_check_completed:
            self._start_update_check_worker()

    def _can_show_startup_update_notification(self) -> bool:
        splash_screen = getattr(self._boot_splash, "splash_screen", None)
        if not self._startup_update_pending_info:
            return False
        try:
            if splash_screen is not None and splash_screen.isVisible():
                return False
            return bool(self.isVisible() and not self.isMinimized() and self.isActiveWindow())
        except Exception:
            return False

    def _on_startup_update_notification_timeout(self) -> None:
        if not self._startup_update_pending_info:
            return
        if not self._can_show_startup_update_notification():
            self._schedule_timer(
                "_startup_update_notification_timer",
                self._on_startup_update_notification_timeout,
                1500,
            )
            return
        self.update_info = self._startup_update_pending_info
        self._startup_update_pending_info = None
        self._show_outdated_badge()
        QTimer.singleShot(0, cast(QObject, self), self._do_show_update_notification)

    def _start_update_check_worker(self) -> None:
        from software.ui.workers.update_worker import UpdateCheckWorker

        if self._update_check_thread is not None:
            return
        self._show_update_checking_placeholder()
        self._stop_update_check_worker()
        worker = UpdateCheckWorker()
        thread = QThread(cast(QObject, self))
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_update_checked)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._clear_update_check_worker_refs)
        self._update_check_worker, self._update_check_thread = worker, thread
        thread.start()
        logging.debug("已启动后台更新检查")

    def _clear_update_check_worker_refs(self):
        self._update_check_thread = None
        self._update_check_worker = None

    def _stop_update_check_worker(self):
        thread = self._update_check_thread
        if thread is None:
            return
        try:
            if self._update_check_worker is not None:
                with contextlib.suppress(RuntimeError):
                    self._update_check_worker.finished.disconnect(self._on_update_checked)
            with contextlib.suppress(Exception):
                thread.requestInterruption()
            thread.quit()
            if not thread.wait(2500):
                logging.warning("后台更新检查线程未在关闭时及时退出")
        except Exception:
            logging.info("停止后台更新检查线程失败", exc_info=True)
        finally:
            self._clear_update_check_worker_refs()

    def _on_update_checked(self, has_update: bool, update_info: dict):
        self._startup_update_check_completed = True
        self._clear_update_checking_placeholder()
        status = update_info.get("status", "unknown") if update_info else "unknown"
        if status == "unsupported":
            return
        if has_update:
            self._startup_update_pending_info = dict(update_info or {})
            self._show_outdated_badge()
            self._schedule_timer(
                "_startup_update_notification_timer",
                self._on_startup_update_notification_timeout,
                1000,
            )
            return
        if status == "preview":
            self._show_preview_badge()
            return
        self._check_preview_version()
        if not self._preview_badge:
            badge_spec = (
                ("_latest_badge", "最新", "#10b981", "#34d399", "显示最新版徽章失败")
                if status == "latest"
                else ("_unknown_badge", "未知", "#6b7280", "#9ca3af", "显示未知状态徽章失败")
            )
            self._show_status_badge(*badge_spec)

    def _ensure_title_bar_status_container(self) -> QWidget | None:
        if self._title_bar_status_container is not None:
            return self._title_bar_status_container
        title_bar = getattr(self, "titleBar", None)
        layout = getattr(title_bar, "hBoxLayout", None)
        if title_bar is None or layout is None:
            return None

        container = QWidget(title_bar)
        container.hide()
        align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        host_layout = make_hbox(container, margins=(6, 0, 0, 0), align=align)
        title_label = getattr(title_bar, "titleLabel", None)
        if title_label is not None:
            height = max(int(title_label.height() or 0), int(title_label.sizeHint().height() or 0))
            if height > 0:
                container.setFixedHeight(height)
        insert_index = layout.indexOf(title_label) + 1 if title_label is not None else -1
        layout.insertWidget(
            insert_index if insert_index > 0 else max(layout.count() - 1, 0), container, 0, align
        )
        self._title_bar_status_container, self._title_bar_status_layout = container, host_layout
        return container

    def _mount_title_bar_status_widget(self, widget: QWidget) -> bool:
        container = self._ensure_title_bar_status_container()
        host_layout = self._title_bar_status_layout
        if container is None or host_layout is None:
            return False
        if widget.parent() is not container:
            widget.setParent(container)
        if host_layout.indexOf(widget) < 0:
            host_layout.addWidget(
                widget, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
        container.show()
        return True

    def _clear_title_bar_status_widget(self, widget: QWidget | None) -> None:
        host_layout = self._title_bar_status_layout
        if widget is None or host_layout is None:
            return
        host_layout.removeWidget(widget)
        widget.deleteLater()
        if self._title_bar_status_container is not None and host_layout.count() == 0:
            self._title_bar_status_container.hide()

    def _mount_or_discard(self, widget: QWidget) -> bool:
        if self._mount_title_bar_status_widget(widget):
            return True
        widget.deleteLater()
        return False

    def _show_update_checking_placeholder(self):
        if self._update_checking_spinner:
            return
        for attr in _BADGE_ATTRS:
            if (badge := getattr(self, attr, None)) is not None:
                with contextlib.suppress(Exception):
                    self._clear_title_bar_status_widget(badge)
                setattr(self, attr, None)
        try:
            spinner = make_spinner(
                self._ensure_title_bar_status_container() or self.titleBar, hidden=False
            )
            if self._mount_or_discard(spinner):
                QFluentCompat.set_indeterminate_progress_active(spinner, True)
                self._update_checking_spinner = spinner
        except Exception:
            logging.info("显示更新检查占位失败", exc_info=True)

    def _clear_update_checking_placeholder(self):
        spinner, self._update_checking_spinner = self._update_checking_spinner, None
        if spinner is None:
            return
        try:
            QFluentCompat.set_indeterminate_progress_active(spinner, False)
            self._clear_title_bar_status_widget(spinner)
        except Exception:
            logging.info("清理更新检查占位失败", exc_info=True)

    def _do_show_update_notification(self):
        if getattr(self, "update_info", None):
            from software.update.updater import show_update_notification

            show_update_notification(self)

    def _show_status_badge(
        self, attr: str, text: str, light: str, dark: str, err_label: str
    ) -> None:
        if getattr(self, attr, None):
            return
        try:
            badge = InfoBadge.custom(
                text,
                QColor(light),
                QColor(dark),
                parent=self._ensure_title_bar_status_container() or self.titleBar,
            )
            if self._mount_or_discard(badge):
                setattr(self, attr, badge)
        except Exception:
            logging.info(err_label, exc_info=True)

    def _show_outdated_badge(self):
        if self._outdated_badge:
            return
        if self._preview_badge:
            with contextlib.suppress(Exception):
                self._clear_title_bar_status_widget(self._preview_badge)
            self._preview_badge = None
        self._show_status_badge(
            "_outdated_badge", "过时", "#ef4444", "#fd3c3c", "显示可更新徽章失败"
        )

    def _check_preview_version(self):
        if self._is_preview_version():
            self._show_preview_badge()

    def _show_preview_badge(self):
        if self._update_checking_spinner:
            self._clear_update_checking_placeholder()
        self._show_status_badge(
            "_preview_badge", "预览", "#f59e0b", "#fbbf24", "显示预览版徽章失败"
        )
