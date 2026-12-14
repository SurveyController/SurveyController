import logging
import threading
import webbrowser
from datetime import datetime

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QSizePolicy, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FlowLayout,
    FluentIcon,
    HyperlinkButton,
    ImageLabel,
    InfoBarIcon,
    InfoBarPosition,
    PrimaryPushButton,
    PushButton,
    ScrollArea,
    StrongBodyLabel,
    TitleLabel,
)
from shiboken6 import isValid

from software.app.app_info import APP_VERSION
from software.app.project_links import REPOSITORY_URL
from software.app.runtime_paths import get_resource_path
from software.logging.action_logger import log_action
from software.logging.log_utils import log_suppressed_exception
from software.ui.helpers.layout_helpers import (
    make_card_layout,
    make_hbox,
    make_spinner,
    make_vbox,
    setup_centered_scroll_page,
)
from software.ui.helpers.message_bar import show_message_bar
from software.ui.helpers.qfluent_compat import QFluentCompat
from software.ui.helpers.theme_style import apply_muted_text_color
from software.ui.widgets.full_width_infobar import FullWidthInfoBar

_CONTRIBUTORS = (
    ("https://github.com/hungryM0", "@HUNGRY_M0"),
    ("https://github.com/shiaho777", "@shiaho777"),
    ("https://github.com/BingBuLiang", "@BingBuLiang"),
    ("https://github.com/dAwn-Rebirth", "@dAwn-Rebirth"),
    ("https://github.com/qintaiyang", "@qintaiyang"),
    ("https://github.com/Quchaosheng", "@Quchaosheng"),
    ("https://github.com/usuvy666-dot", "@usuvy666-dot"),
    ("https://github.com/kaixinol", "@kaixinol"),
)


class AboutPage(ScrollArea):
    _updateCheckFinished = Signal(object)
    _updateCheckError = Signal(str)
    _publishTimeLoaded = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        queued = Qt.ConnectionType.QueuedConnection
        self._updateCheckFinished.connect(self._on_update_result, queued)
        self._updateCheckError.connect(self._on_update_error, queued)
        self._publishTimeLoaded.connect(self._on_publish_time_loaded, queued)
        self._checking_update = False
        self._terms_dialog = None
        self._build_ui()

    def _build_ui(self):
        self.view, content_widget, content_layout = setup_centered_scroll_page(
            self,
            host_margins=(20, 12, 20, 20),
            content_margins=(0, 8, 0, 16),
            spacing=16,
            align=Qt.AlignmentFlag.AlignTop,
            view_name="view",
            content_name="about_content",
        )

        hero_widget = QWidget()
        hero_layout = make_vbox(hero_widget, spacing=10, align=Qt.AlignmentFlag.AlignHCenter)
        self.logo = ImageLabel(get_resource_path("assets/icon.png"), self)
        self.logo.setFixedSize(96, 96)
        self.logo.scaledToHeight(96)
        desc = BodyLabel("SurveyController - 高效的自动化问卷填写工具", self)
        apply_muted_text_color(desc)
        for widget in (self.logo, TitleLabel("SurveyController", self), desc):
            hero_layout.addWidget(widget, 0, Qt.AlignmentFlag.AlignHCenter)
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
        content_layout.addWidget(disclaimer_bar)

        cards_row = make_hbox(spacing=16)
        version_card, version_layout = make_card_layout(self)
        version_layout.addWidget(StrongBodyLabel("当前版本", self))
        version_row = make_hbox(spacing=6)
        self.publish_time_label = CaptionLabel("", self)
        apply_muted_text_color(self.publish_time_label, subtle=True)
        self.update_spinner = make_spinner(self)
        self.update_btn = PrimaryPushButton("检查更新", self)
        self.update_btn.setIcon(FluentIcon.UPDATE)
        for widget in (
            BodyLabel(f"v{APP_VERSION}", self),
            self.publish_time_label,
        ):
            version_row.addWidget(widget)
        version_row.addStretch(1)
        version_row.addWidget(self.update_spinner)
        version_row.addWidget(self.update_btn)
        version_layout.addLayout(version_row)

        links_card, links_layout = make_card_layout(self)
        links_layout.addWidget(StrongBodyLabel("相关链接", self))
        self.github_btn = PushButton(FluentIcon.GITHUB, "GitHub 仓库", self)
        self.website_btn = PushButton(QIcon(get_resource_path("icon.ico")), "官方文档", self)
        links_row = make_hbox(spacing=12)
        links_row.addWidget(self.github_btn)
        links_row.addWidget(self.website_btn)
        links_row.addStretch(1)
        links_layout.addLayout(links_row)
        links_layout.addStretch(1)

        cards_row.addWidget(version_card, 1)
        cards_row.addWidget(links_card, 1)
        content_layout.addLayout(cards_row)

        credit_card, credit_layout = make_card_layout(self, spacing=12)
        license_layout = make_hbox(spacing=6)
        license_layout.addWidget(BodyLabel("License：GPL-3.0 License", self))
        license_layout.addStretch(1)
        credit_layout.addLayout(license_layout)

        contributors_widget = QWidget(credit_card)
        contributors_layout = make_vbox(contributors_widget, spacing=6)
        contributors_layout.addWidget(BodyLabel("贡献者：", contributors_widget))
        links_widget = QWidget(contributors_widget)
        links_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        flow_layout = FlowLayout(links_widget, needAni=False, isTight=True)
        flow_layout.setContentsMargins(0, 0, 0, 0)
        flow_layout.setHorizontalSpacing(8)
        flow_layout.setVerticalSpacing(4)
        for url, label in _CONTRIBUTORS:
            flow_layout.addWidget(HyperlinkButton(url, label, links_widget))
        contributors_layout.addWidget(links_widget)
        credit_layout.addWidget(contributors_widget)

        terms_layout = make_hbox(spacing=6)
        terms_layout.addWidget(BodyLabel("服务条款与隐私声明：", self))
        self.terms_btn = HyperlinkButton("", "查看详情", self)
        self.terms_btn.clicked.connect(self._show_terms_of_service)
        terms_layout.addWidget(self.terms_btn)
        terms_layout.addStretch(1)
        credit_layout.addLayout(terms_layout)
        content_layout.addWidget(credit_card)

        copyright_text = CaptionLabel("Copyright © 2026 HUNGRY_M0. All rights reserved.", self)
        apply_muted_text_color(copyright_text, subtle=True)
        footer_layout = make_hbox(spacing=8)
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
        self.update_btn.setText("检查中..." if loading else "检查更新")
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
            from software.ui.shell.main_window import MainWindow
            from software.update.updater import show_update_notification

            if isinstance(win, MainWindow):
                win.update_info = update_info
                show_update_notification(win)
            return
        latest = update_info.get("latest_version", "?") if update_info else "?"
        msg, level, duration = {
            "latest": (f"当前已是最新版本 v{APP_VERSION}", "success", 3000),
            "preview": (f"远端最新版是 v{latest}，当前安装的是 v{APP_VERSION}", "warning", 4000),
        }.get(status, ("检查更新失败，请检查网络连接后重试", "warning", 4000))
        show_message_bar(parent=win, message=msg, level=level, duration=duration)

    @Slot(str)
    def _on_update_error(self, error_msg: str):
        self._set_update_loading(False)
        show_message_bar(
            parent=self.window(), message=f"检查更新失败：{error_msg}", level="error", duration=3000
        )

    def _check_updates(self):
        if self._checking_update:
            return
        self._set_update_loading(True)
        log_action("UPDATE", "check_updates", "update_btn", "about", result="started")

        def _do_check():
            try:
                from software.update.updater import UpdateManager

                self._updateCheckFinished.emit(UpdateManager.check_updates())
            except Exception as exc:
                self._updateCheckError.emit(str(exc))

        threading.Thread(target=_do_check, daemon=True).start()

    def _load_publish_time(self):
        def _do_load():
            try:
                from software.update.updater import UpdateManager

                for release in UpdateManager.get_all_releases():
                    if release.get("version") == APP_VERSION and (
                        published := release.get("published_at", "")
                    ):
                        dt = datetime.fromisoformat(published.replace("Z", "+00:00"))
                        self._publishTimeLoaded.emit(dt.strftime("%Y-%m-%d"))
                        return
            except Exception as exc:
                log_suppressed_exception(
                    "_do_load: from software.update.updater import UpdateManager",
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
