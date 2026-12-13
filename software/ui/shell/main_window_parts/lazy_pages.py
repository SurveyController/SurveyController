from __future__ import annotations

import webbrowser
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import QWidget
from qfluentwidgets import Action, FluentIcon, MenuAnimationType, RoundMenu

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

    def _get_lazy_page(self, attr: str, object_name: str, factory: Callable[[], QWidget]):
        page = getattr(self, attr, None)
        if page is None:
            page = factory()
            page.setObjectName(object_name)
            setattr(self, attr, page)
        return page

    def _get_settings_page(self):
        def _create():
            from software.ui.pages.settings.settings import SettingsPage

            ctrl = getattr(self, "controller", None)
            return SettingsPage(
                self,
                ai_settings=getattr(ctrl, "ai_settings", None),
                preferences=getattr(ctrl, "preferences", None),
            )

        return self._get_lazy_page("_settings_page", "settings", _create)

    def _get_community_page(self):
        from software.ui.pages.community import CommunityPage

        return self._get_lazy_page("_community_page", "community", lambda: CommunityPage(self))

    def _get_about_page(self):
        from software.ui.pages.more.about import AboutPage

        return self._get_lazy_page("_about_page", "about", lambda: AboutPage(self))

    def _get_donate_page(self):
        from software.ui.pages.more.donate import DonatePage

        return self._get_lazy_page("_donate_page", "donate", lambda: DonatePage(self))

    def _show_about_menu(self):
        from software.app.app_info import APP_VERSION

        menu = RoundMenu(parent=self)
        version_action = Action(FluentIcon.INFO, f"SurveyController v{APP_VERSION}")
        version_action.setEnabled(False)
        menu.addAction(version_action)
        menu.addSeparator()

        items = (
            (FluentIcon.HISTORY, "更新日志", self._open_changelog_releases),
            (FluentIcon.LIBRARY, "使用教程", self._open_usage_tutorial),
            (
                FluentIcon.HEART,
                "捐助",
                lambda: self._switch_to_auxiliary_page("捐助", self._get_donate_page()),
            ),
            (
                FluentIcon.INFO,
                "关于",
                lambda: self._switch_to_auxiliary_page("关于", self._get_about_page()),
            ),
        )
        for icon, label, handler in items:
            action = Action(icon, label)
            action.triggered.connect(handler)
            menu.addAction(action)

        menu.addSeparator()
        quit_action = Action(FluentIcon.CLOSE, "退出程序")
        quit_action.triggered.connect(self.close)
        menu.addAction(quit_action)

        anchor = self.top_title_bar.more_btn
        menu.exec(
            anchor.mapToGlobal(anchor.rect().bottomLeft()), aniType=MenuAnimationType.DROP_DOWN
        )

    def _open_changelog_releases(self) -> None:
        from software.app.project_links import GITHUB_RELEASES_PAGE_URL

        webbrowser.open(GITHUB_RELEASES_PAGE_URL)

    def _open_usage_tutorial(self) -> None:
        webbrowser.open("https://surveydoc.hungrym0.com/")
