from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import QByteArray, QEasingCurve, QPoint, QPropertyAnimation, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QListWidgetItem, QWidget
from qfluentwidgets import (
    BodyLabel,
    FluentIcon,
    ListWidget,
    MessageBox,
    PrimaryPushButton,
    SubtitleLabel,
    TransparentToolButton,
    isDarkTheme,
)

from software.app.user_paths import get_legacy_runtime_config_path, get_user_config_directory
from software.ui.helpers.fluent_tooltip import install_tooltip_filter
from software.ui.helpers.layout_helpers import make_card_layout, make_hbox, make_vbox
from software.ui.helpers.theme_style import apply_config_drawer_style, apply_muted_text_color


class _OverlayWidget(QWidget):
    def __init__(self, parent=None, on_click: Callable[[], None] | None = None):
        super().__init__(parent)
        self._on_click = on_click

    def mousePressEvent(self, event):
        if self._on_click:
            self._on_click()
        super().mousePressEvent(event)


class ConfigDrawer(QWidget):
    def __init__(self, parent=None, on_select: Callable[[str], None] | None = None):
        super().__init__(parent)
        self.setObjectName("configDrawer")
        self._on_select = on_select
        self._is_open = False
        self._is_closing = False
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(360)
        self._overlay = _OverlayWidget(parent, self.close_drawer)
        self._overlay.setObjectName("configDrawerOverlay")
        self._overlay.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        main_layout = make_vbox(self)
        self.card, card_layout = make_card_layout(self, margins=(16, 14, 16, 16), spacing=10)
        self.card.setObjectName("configDrawerCard")

        header = make_hbox()
        header.addWidget(SubtitleLabel("配置列表", self.card))
        header.addStretch(1)
        self.close_btn = TransparentToolButton(FluentIcon.CLOSE, self.card)
        self.close_btn.setToolTip("关闭")
        install_tooltip_filter(self.close_btn)
        self.close_btn.setFixedSize(28, 28)
        header.addWidget(self.close_btn)
        card_layout.addLayout(header)

        link_row = make_hbox()
        self.folder_btn = PrimaryPushButton(FluentIcon.FOLDER, "打开配置文件夹", self.card)
        self.folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.folder_btn.setFixedHeight(32)
        link_row.addWidget(self.folder_btn)
        link_row.addStretch(1)
        card_layout.addLayout(link_row)

        self.hint_label = BodyLabel("双击配置文件即可载入", self.card)
        apply_muted_text_color(self.hint_label)
        card_layout.addWidget(self.hint_label)

        self.list_widget = ListWidget(self.card)
        card_layout.addWidget(self.list_widget, 1)

        self.empty_label = BodyLabel("配置文件目录暂无配置文件", self.card)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        apply_muted_text_color(self.empty_label)
        card_layout.addWidget(self.empty_label)
        main_layout.addWidget(self.card)

        self._slide_anim = QPropertyAnimation(self, QByteArray(b"pos"), self)
        self._slide_anim.setDuration(220)
        self._slide_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide_anim.finished.connect(self._on_animation_finished)

        self.close_btn.clicked.connect(self.close_drawer)
        self.folder_btn.clicked.connect(self._open_config_folder)
        self.list_widget.itemDoubleClicked.connect(self._handle_item_triggered)

        self._update_empty_state()
        self._apply_theme()
        self._overlay.hide()
        self.hide()

    def _update_empty_state(self):
        has_items = self.list_widget.count() > 0
        self.hint_label.setVisible(has_items)
        self.list_widget.setVisible(has_items)
        self.empty_label.setVisible(not has_items)

    def refresh(self):
        configs_dir = get_user_config_directory()
        os.makedirs(configs_dir, exist_ok=True)
        files: list[tuple[float, str, str, int]] = []
        for name in os.listdir(configs_dir):
            path = os.path.join(configs_dir, name)
            if os.path.isfile(path) and name.lower().endswith(".json"):
                stat = os.stat(path)
                files.append((stat.st_mtime, name, path, stat.st_size))

        legacy_path = get_legacy_runtime_config_path()
        if os.path.normcase(os.path.abspath(os.path.dirname(legacy_path))) != os.path.normcase(
            os.path.abspath(configs_dir)
        ) and os.path.isfile(legacy_path):
            stat = os.stat(legacy_path)
            files.append(
                (
                    stat.st_mtime,
                    f"{os.path.basename(legacy_path)}（旧位置）",
                    legacy_path,
                    stat.st_size,
                )
            )

        files.sort(key=lambda item: item[0], reverse=True)
        self.list_widget.clear()
        for mtime, name, path, size in files:
            time_str = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")
            item = QListWidgetItem(f"{name}    |    {time_str}    |    {size / 1024:.1f} KB")
            item.setToolTip(f"{name}\n{path}\n{time_str}  |  {size / 1024:.1f} KB")
            item.setData(Qt.ItemDataRole.UserRole, path)
            self.list_widget.addItem(item)
        self._update_empty_state()

    def _open_config_folder(self):
        configs_dir = get_user_config_directory()
        os.makedirs(configs_dir, exist_ok=True)
        try:
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(configs_dir)):
                raise RuntimeError("系统未提供可用的文件管理器")
        except Exception as exc:
            box = MessageBox("打开失败", f"无法打开配置文件夹：{exc}", self)
            box.yesButton.setText("知道了")
            box.cancelButton.hide()
            self._folder_error_box = box
            box.finished.connect(self._clear_folder_error_box_ref)
            box.destroyed.connect(self._clear_folder_error_box_ref)
            box.open()

    def _clear_folder_error_box_ref(self, *_args) -> None:
        self._folder_error_box = None

    def _apply_theme(self):
        apply_config_drawer_style(self, self.card, dark=isDarkTheme())

    def _animate_slide(self, start: QPoint, end: QPoint) -> None:
        self._slide_anim.stop()
        self._slide_anim.setStartValue(start)
        self._slide_anim.setEndValue(end)
        self._slide_anim.start()

    def open_drawer(self):
        self.refresh()
        self._apply_theme()
        host = self.parentWidget()
        if host is None:
            return
        self._is_closing = False
        self._overlay.setGeometry(0, 0, host.width(), host.height())
        self._overlay.show()
        self._overlay.raise_()
        self.setFixedHeight(host.height())
        self.setGeometry(host.width(), 0, self.width(), host.height())
        self.show()
        self.raise_()
        self._animate_slide(QPoint(host.width(), 0), QPoint(host.width() - self.width(), 0))
        self._is_open = True

    def close_drawer(self):
        if not self.isVisible():
            return
        host = self.parentWidget()
        if host is None:
            self.hide()
            self._overlay.hide()
            self._is_open = False
            return
        self._is_closing = True
        start_pos = self.pos()
        self._animate_slide(start_pos, QPoint(host.width(), start_pos.y()))
        self._is_open = False

    def sync_to_parent(self):
        host = self.parentWidget()
        if host is None:
            return
        self.setFixedHeight(host.height())
        self._overlay.setGeometry(0, 0, host.width(), host.height())
        if not self._is_closing and (self.isVisible() or self._is_open):
            self.move(max(0, host.width() - self.width()), 0)

    def _on_animation_finished(self):
        if self._is_closing:
            self._is_closing = False
            self._overlay.hide()
            self.hide()

    def _handle_item_triggered(self, item: QListWidgetItem):
        path = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not path or not os.path.exists(path):
            return
        if self._on_select:
            self._on_select(path)
        self.close_drawer()
