from __future__ import annotations

import contextlib
import os

from PySide6.QtCore import QSize, Qt, QThread, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QWidget
from qfluentwidgets import CaptionLabel, SplashScreen, TitleLabel, isDarkTheme

from software.app.app_info import APP_VERSION
from software.app.runtime_paths import get_resource_path
from software.ui.helpers.theme_style import apply_splash_label_styles
from software.ui.widgets.indeterminate_progress import IndeterminateProgressBar

__all__ = ["BootSplash", "create_boot_splash", "finish_boot_splash"]


class BootSplash:
    def __init__(self, window: QWidget):
        self.window = window
        icon_path = get_resource_path(os.path.join("assets", "icon.png"))
        self._boot_icon = QIcon(icon_path) if os.path.exists(icon_path) else window.windowIcon()
        self.splash_screen = SplashScreen(self._boot_icon, window)
        self.splash_screen.setIconSize(QSize(64, 64))
        self._finish_timer: QTimer | None = None
        self._icon_size = 64
        self._scale = 1.0

        is_dark = isDarkTheme()
        self._title_color = "#ffffff" if is_dark else "#1f2937"
        self._version_color = "#a1a1aa" if is_dark else "#6b7280"
        self._badge_bg = "rgba(255, 255, 255, 0.1)" if is_dark else "rgba(0, 0, 0, 0.08)"

        self.title_label = TitleLabel("SurveyController", self.splash_screen)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.version_label = CaptionLabel(f"v{APP_VERSION}", self.splash_screen)
        self.version_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.progress_bar = IndeterminateProgressBar(self.splash_screen)
        self.progress_bar.start()
        for widget in (self.title_label, self.version_label, self.progress_bar):
            widget.show()
        self.update_layout(window.width(), window.height())
        self.splash_screen.raise_()

    def _apply_scale(self, width: int, height: int):
        scale = min(max(width, 900) / 1180, max(height, 640) / 780)
        self._scale = max(1.0, min(scale, 1.45))
        self._icon_size = int(220 * self._scale)
        self.splash_screen.setIconSize(QSize(self._icon_size, self._icon_size))

        apply_splash_label_styles(
            self.title_label,
            self.version_label,
            title_color=self._title_color,
            title_font_size=int(28 * self._scale),
            version_color=self._version_color,
            version_font_size=int(14 * self._scale),
            badge_bg=self._badge_bg,
            badge_radius=max(12, int(13 * self._scale)),
            pad_vertical=max(4, int(4 * self._scale)),
            pad_horizontal=max(12, int(14 * self._scale)),
        )
        self.title_label.adjustSize()
        self.version_label.adjustSize()

    def update_layout(self, width: int, height: int):
        self.splash_screen.resize(width, height)
        self._apply_scale(width, height)

        icon_bottom = height // 2 + self._icon_size // 2 + int(18 * self._scale)
        self.title_label.move((width - self.title_label.width()) // 2, icon_bottom)

        title_bottom = icon_bottom + self.title_label.height() + int(10 * self._scale)
        self.version_label.move((width - self.version_label.width()) // 2, title_bottom)

        bar_width = int(max(340, min(width * 0.34, 520)))
        bar_height = max(4, int(5 * self._scale))
        self.progress_bar.setGeometry(
            (width - bar_width) // 2,
            height - int(82 * self._scale),
            bar_width,
            bar_height,
        )

    def finish(self):
        self.cleanup()
        with contextlib.suppress(RuntimeError):
            self.splash_screen.finish()

    def cleanup(self):
        self._stop_finish_timer()
        with contextlib.suppress(RuntimeError):
            if self.progress_bar.thread() is QThread.currentThread():
                self.progress_bar.stop()

    def _stop_finish_timer(self) -> None:
        timer, self._finish_timer = self._finish_timer, None
        if timer is None:
            return
        with contextlib.suppress(RuntimeError):
            if timer.thread() is QThread.currentThread() and timer.isActive():
                timer.stop()
            timer.deleteLater()


_boot_splash: BootSplash | None = None


def create_boot_splash(window: QWidget) -> BootSplash:
    global _boot_splash
    _boot_splash = BootSplash(window)
    return _boot_splash


def finish_boot_splash(delay_ms: int = 1500):
    if _boot_splash:
        _boot_splash._stop_finish_timer()
        timer = QTimer(_boot_splash.splash_screen)
        timer.setSingleShot(True)
        timer.timeout.connect(_boot_splash.finish)
        timer.start(delay_ms)
        _boot_splash._finish_timer = timer
