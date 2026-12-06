import threading
import webbrowser
from datetime import datetime
import logging
from typing import Any, cast
from software.logging.action_logger import log_action
from software.logging.log_utils import log_suppressed_exception
from software.ui.helpers.theme_style import (
    apply_muted_text_color,
    apply_transparent_scroll_area,
    apply_transparent_surface,
)

from PySide6.QtCore import Signal, Qt, Slot
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QSizePolicy,
)
from qfluentwidgets import (
    ScrollArea,
    BodyLabel,
    CaptionLabel,
    TitleLabel,
    PushButton,
    PrimaryPushButton,
    HyperlinkButton,
    IndeterminateProgressRing,
    InfoBarIcon,
    InfoBarPosition,
    ImageLabel,
    CardWidget,
    StrongBodyLabel,
    FluentIcon,
    FlowLayout,
)

from software.app.app_info import APP_VERSION
from software.app.project_links import REPOSITORY_URL
from software.ui.widgets.full_width_infobar import FullWidthInfoBar
from software.ui.helpers.message_bar import InfoBar
from software.app.runtime_paths import get_resource_path
from software.ui.helpers.qfluent_compat import (
    QFluentCompat,
)
from shiboken6 import isValid


class AboutPage(ScrollArea):
    _updateCheckFinished = Signal(object)
    _updateCheckError = Signal(str)
    _publishTimeLoaded = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._updateCheckFinished.connect(
            self._on_update_result, Qt.ConnectionType.QueuedConnection
        )
        self._updateCheckError.connect(self._on_update_error, Qt.ConnectionType.QueuedConnection)

        self.view = QWidget(self)
        self.view.setObjectName("view")
        apply_transparent_surface(self.view)
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        apply_transparent_scroll_area(self)

        self._checking_update = False
        self._terms_dialog = None

        self._build_ui()

    def _build_ui(self):
        host_layout = QHBoxLayout(self.view)
        host_layout.setContentsMargins(20, 12, 20, 20)
        host_layout.addStretch(1)

        content_widget = QWidget(self.view)
        content_widget.setObjectName("about_content")
        apply_transparent_surface(content_widget)
        content_widget.setMaximumWidth(860)
        content_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        host_layout.addWidget(content_widget, 1000)
        host_layout.addStretch(1)

        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(0, 8, 0, 16)
        content_layout.setSpacing(16)
        content_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        hero_widget = QWidget()
        hero_layout = QVBoxLayout(hero_widget)
        hero_layout.setSpacing(10)
        hero_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        logo_path = get_resource_path("assets/icon.png")
        self.logo = ImageLabel(logo_path, self)
        self.logo.setFixedSize(96, 96)
        self.logo.scaledToHeight(96)

        title = TitleLabel("SurveyController", self)

        desc = BodyLabel("SurveyController - 高效的自动化问卷填写工具", self)
        apply_muted_text_color(desc)

        hero_layout.addWidget(self.logo, 0, Qt.AlignmentFlag.AlignHCenter)
        hero_layout.addWidget(title, 0, Qt.AlignmentFlag.AlignHCenter)
        hero_layout.addWidget(desc, 0, Qt.AlignmentFlag.AlignHCenter)

        content_layout.addWidget(hero_widget)
        content_layout.addSpacing(10)

        disclaimer_bar = FullWidthInfoBar(
            icon=InfoBarIcon.WARNING,
            title="",
            content="本项目仅供学习交流使用，开源以供研究软件原理，禁止用于任何恶意滥用行为",
            orient=Qt.Orientation.Horizontal,
            isClosable=False,
            position=InfoBarPosition.NONE,
            duration=-1,
            parent=content_widget,
        )
        disclaimer_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        disclaimer_bar.setMinimumWidth(0)
        disclaimer_bar.setMaximumWidth(16777215)
        content_layout.addWidget(disclaimer_bar)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(16)

        version_card = CardWidget(self)
        version_layout = QVBoxLayout(version_card)
        version_layout.setContentsMargins(20, 16, 20, 16)
        version_layout.setSpacing(8)
        version_layout.addWidget(StrongBodyLabel("当前版本", self))

        version_row = QHBoxLayout()
        v_num = BodyLabel(f"v{APP_VERSION}", self)
        self.publish_time_label = CaptionLabel("", self)
        apply_muted_text_color(self.publish_time_label, subtle=True)
        version_row.addWidget(v_num)
        version_row.addWidget(self.publish_time_label)
        version_row.addStretch(1)
        self.update_spinner = IndeterminateProgressRing(self, start=False)
        self.update_spinner.setFixedSize(16, 16)
        self.update_spinner.setStrokeWidth(2)
        self.update_spinner.hide()
        self.update_btn = PrimaryPushButton("检查更新", self)
        self.update_btn.setIcon(FluentIcon.UPDATE)
        version_row.addWidget(self.update_spinner)
        version_row.addWidget(self.update_btn)
        version_layout.addLayout(version_row)

        links_card = CardWidget(self)
        links_layout = QVBoxLayout(links_card)
        links_layout.setContentsMargins(20, 16, 20, 16)
        links_layout.setSpacing(8)
        links_layout.addWidget(StrongBodyLabel("相关链接", self))

        self.github_btn = PushButton("GitHub 仓库", self)
        self.github_btn.setIcon(FluentIcon.GITHUB)
        icon_path = get_resource_path("icon.ico")
        self.website_btn = PushButton("官方文档", self)
        self.website_btn.setIcon(QIcon(icon_path))

        links_row = QHBoxLayout()
        links_row.setSpacing(12)
        links_row.addWidget(self.github_btn)
        links_row.addWidget(self.website_btn)
        links_row.addStretch(1)
        links_layout.addLayout(links_row)
        links_layout.addStretch(1)

        cards_row.addWidget(version_card, 1)
        cards_row.addWidget(links_card, 1)

        content_layout.addLayout(cards_row)

        credit_card = CardWidget(self)
        credit_layout = QVBoxLayout(credit_card)
        credit_layout.setContentsMargins(20, 16, 20, 16)
        credit_layout.setSpacing(12)

        license_layout = QHBoxLayout()
        license_layout.addWidget(BodyLabel("License：", self))
        license_layout.addWidget(BodyLabel("GPL-3.0 License", self))
        license_layout.addStretch(1)
        credit_layout.addLayout(license_layout)

        contributors_widget = QWidget(credit_card)
        contributors_layout = QVBoxLayout(contributors_widget)
        contributors_layout.setContentsMargins(0, 0, 0, 0)
        contributors_layout.setSpacing(6)
        contributors_layout.addWidget(BodyLabel("贡献者：", contributors_widget))
        contributors = (
            ("https://github.com/hungryM0", "@HUNGRY_M0"),
            ("https://github.com/shiaho777", "@shiaho777"),
            ("https://github.com/BingBuLiang", "@BingBuLiang"),
            ("https://github.com/dAwn-Rebirth", "@dAwn-Rebirth"),
            ("https://github.com/qintaiyang", "@qintaiyang"),
            ("https://github.com/Quchaosheng", "@Quchaosheng"),
            ("https://github.com/usuvy666-dot", "@usuvy666-dot"),
            ("https://github.com/kaixinol", "@kaixinol"),
        )
        links_widget = QWidget(contributors_widget)
        links_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        links_layout = FlowLayout(links_widget, needAni=False, isTight=True)
        links_layout.setContentsMargins(0, 0, 0, 0)
        links_layout.setHorizontalSpacing(8)
        links_layout.setVerticalSpacing(4)
        for url, label in contributors:
            links_layout.addWidget(HyperlinkButton(url, label, links_widget))
        contributors_layout.addWidget(links_widget)
        credit_layout.addWidget(contributors_widget)

        terms_layout = QHBoxLayout()
        terms_layout.addWidget(BodyLabel("服务条款与隐私声明：", self))
        self.terms_btn = HyperlinkButton("", "查看详情", self)
        self.terms_btn.clicked.connect(self._show_terms_of_service)
        terms_layout.addWidget(self.terms_btn)
        terms_layout.addStretch(1)
        credit_layout.addLayout(terms_layout)

        content_layout.addWidget(credit_card)

        footer_layout = QHBoxLayout()
        footer_layout.setSpacing(8)
        copyright_text = CaptionLabel("Copyright © 2026 HUNGRY_M0. All rights reserved.", self)
        apply_muted_text_color(copyright_text, subtle=True)
        footer_layout.addStretch(1)
        footer_layout.addWidget(copyright_text)
        footer_layout.addStretch(1)
        content_layout.addSpacing(8)
        content_layout.addLayout(footer_layout)
        content_layout.addStretch(1)

        self.update_btn.clicked.connect(self._check_updates)
        self.github_btn.clicked.connect(lambda: webbrowser.open(REPOSITORY_URL))
        self.website_btn.clicked.connect(lambda: webbrowser.open("https://surveydoc.hungrym0.com/"))

        self._load_publish_time()

    def _set_update_loading(self, loading: bool):
        self._checking_update = loading
        self.update_btn.setEnabled(not loading)
        if loading:
            self.update_btn.setText("检查中...")
        else:
            self.update_btn.setText("检查更新")
        QFluentCompat.set_indeterminate_progress_active(self.update_spinner, loading)

    @Slot(object)
    def _on_update_result(self, update_info):

        self._set_update_loading(False)
        win = self.window()
        status = update_info.get("status", "unknown") if update_info else "unknown"
        log_action(
            "UPDATE",
            "check_updates",
            "update_btn",
            "about",
            result=status,
            payload={"version": (update_info or {}).get("version", "unknown")},
        )
        if status == "outdated":
            if hasattr(win, "update_info"):
                cast(Any, win).update_info = update_info
            from software.update.updater import show_update_notification

            show_update_notification(win)
        elif status == "latest":
            InfoBar.success(
                "",
                f"当前已是最新版本 v{APP_VERSION}",
                parent=win,
                position=InfoBarPosition.TOP,
                duration=3000,
            )
        elif status == "preview":
            latest = update_info.get("latest_version", "?") if update_info else "?"
            InfoBar.warning(
                "",
                f"远端最新版是 v{latest}，当前安装的是 v{APP_VERSION}",
                parent=win,
                position=InfoBarPosition.TOP,
                duration=4000,
            )
        else:
            InfoBar.warning(
                "",
                "检查更新失败，请检查网络连接后重试",
                parent=win,
                position=InfoBarPosition.TOP,
                duration=4000,
            )

    @Slot(str)
    def _on_update_error(self, error_msg: str):

        self._set_update_loading(False)
        InfoBar.error(
            "",
            f"检查更新失败：{error_msg}",
            parent=self.window(),
            position=InfoBarPosition.TOP,
            duration=3000,
        )

    def _check_updates(self):
        if self._checking_update:
            return
        self._set_update_loading(True)
        log_action("UPDATE", "check_updates", "update_btn", "about", result="started")

        def _do_check():
            try:
                from software.update.updater import UpdateManager

                update_info = UpdateManager.check_updates()
                self._updateCheckFinished.emit(update_info)
            except Exception as exc:
                self._updateCheckError.emit(str(exc))

        threading.Thread(target=_do_check, daemon=True).start()

    def _load_publish_time(self):

        self._publishTimeLoaded.connect(
            self._on_publish_time_loaded, Qt.ConnectionType.QueuedConnection
        )

        def _do_load():
            try:
                from software.update.updater import UpdateManager

                releases = UpdateManager.get_all_releases()
                for r in releases:
                    if r.get("version") == APP_VERSION:
                        published_at = r.get("published_at", "")
                        if published_at:
                            dt = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
                            self._publishTimeLoaded.emit(dt.strftime("%Y-%m-%d"))
                        return
            except Exception as exc:
                context = "_do_load: from software.update.updater import UpdateManager"
                log_suppressed_exception(
                    context,
                    exc,
                    level=logging.WARNING,
                )

        threading.Thread(target=_do_load, daemon=True).start()

    @Slot(str)
    def _on_publish_time_loaded(self, time_str: str):

        self.publish_time_label.setText(f"({time_str})")

    def _show_terms_of_service(self):

        dialog = getattr(self, "_terms_dialog", None)
        if dialog is not None and isValid(dialog):
            dialog.raise_()
            dialog.activateWindow()
            return
        from software.ui.dialogs.terms_of_service import TermsOfServiceDialog

        dlg = TermsOfServiceDialog(self.window())
        self._terms_dialog = dlg
        dlg.finished.connect(self._clear_terms_dialog_ref)
        dlg.destroyed.connect(self._clear_terms_dialog_ref)
        dlg.open()

    def _clear_terms_dialog_ref(self, *_args) -> None:
        self._terms_dialog = None
