from __future__ import annotations

import webbrowser
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    Action,
    FluentIcon,
    MenuAnimationType,
    RoundMenu,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QStackedWidget
    from software.ui.pages.workbench.dashboard.page import DashboardPage
    from software.ui.shell.top_fluent_window import TopFluentTitleBar


class MainWindowLazyPagesMixin:
    if TYPE_CHECKING:
        dashboard: DashboardPage
        stackedWidget: QStackedWidget
        top_title_bar: TopFluentTitleBar
        set_workbench_widget: Any
        register_auxiliary_page: Any
        switchTo: Any
        close: Any

    def _init_top_navigation(self) -> None:
        self.set_workbench_widget(self.dashboard)

        config_menu = RoundMenu(parent=self)
        config_menu.addAction(self.dashboard.config_list_action)
        config_menu.addAction(self.dashboard.load_cfg_action)
        config_menu.addAction(self.dashboard.save_cfg_action)
        self.top_title_bar.config_btn.setMenu(config_menu)
        self._config_menu = config_menu

        self.top_title_bar.settings_btn.clicked.connect(
            lambda: self._switch_to_auxiliary_page("设置", self._get_settings_page())
        )
        self.top_title_bar.community_btn.clicked.connect(
            lambda: self._switch_to_auxiliary_page("社区", self._get_community_page())
        )
        self.top_title_bar.more_btn.clicked.connect(self._show_about_menu)

    def _switch_to_auxiliary_page(self, title: str, page: QWidget) -> None:
        self.register_auxiliary_page(page, title)
        self.switchTo(page)

    def _get_settings_page(self):
        if self._settings_page is None:
            from software.ui.pages.settings.settings import SettingsPage

            self._settings_page = SettingsPage(
                self,
                ai_settings=getattr(getattr(self, "controller", None), "ai_settings", None),
                preferences=getattr(getattr(self, "controller", None), "preferences", None),
            )
            self._settings_page.setObjectName("settings")
        return self._settings_page

    def _get_community_page(self):
        if self._community_page is None:
            from software.ui.pages.community import CommunityPage

            self._community_page = CommunityPage(self)
            self._community_page.setObjectName("community")
        return self._community_page

    def _get_about_page(self):
        if self._about_page is None:
            from software.ui.pages.more.about import AboutPage

            self._about_page = AboutPage(self)
            self._about_page.setObjectName("about")
        return self._about_page

    def _get_donate_page(self):
        if self._donate_page is None:
            from software.ui.pages.more.donate import DonatePage

            self._donate_page = DonatePage(self)
            self._donate_page.setObjectName("donate")
        return self._donate_page

    def _show_about_menu(self):
        from software.app.app_info import APP_VERSION

        menu = RoundMenu(parent=self)

        version_action = Action(FluentIcon.INFO, f"SurveyController v{APP_VERSION}")
        version_action.setEnabled(False)
        menu.addAction(version_action)

        menu.addSeparator()

        changelog_action = Action(FluentIcon.HISTORY, "更新日志")
        changelog_action.triggered.connect(self._open_changelog_releases)
        menu.addAction(changelog_action)

        tutorial_action = Action(FluentIcon.LIBRARY, "使用教程")
        tutorial_action.triggered.connect(self._open_usage_tutorial)
        menu.addAction(tutorial_action)

        donate_action = Action(FluentIcon.HEART, "捐助")
        donate_action.triggered.connect(
            lambda: self._switch_to_auxiliary_page("捐助", self._get_donate_page())
        )
        menu.addAction(donate_action)

        about_action = Action(FluentIcon.INFO, "关于")
        about_action.triggered.connect(
            lambda: self._switch_to_auxiliary_page("关于", self._get_about_page())
        )
        menu.addAction(about_action)

        menu.addSeparator()

        quit_action = Action(FluentIcon.CLOSE, "退出程序")
        quit_action.triggered.connect(self.close)
        menu.addAction(quit_action)

        anchor = self.top_title_bar.more_btn
        pos = anchor.mapToGlobal(anchor.rect().bottomLeft())
        menu.exec(pos, aniType=MenuAnimationType.DROP_DOWN)

    def _open_changelog_releases(self) -> None:
        from software.app.project_links import GITHUB_RELEASES_PAGE_URL

        webbrowser.open(GITHUB_RELEASES_PAGE_URL)

    def _open_usage_tutorial(self) -> None:
        webbrowser.open("https://surveydoc.hungrym0.com/")
