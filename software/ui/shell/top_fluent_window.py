from __future__ import annotations

import sys

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import (
    FluentIcon,
    FluentStyleSheet,
    HorizontalSeparator,
    PopUpAniStackedWidget,
    SubtitleLabel,
    TransparentDropDownPushButton,
    TransparentToolButton,
    qconfig,
)
from qfluentwidgets.window.fluent_window import FluentWidget, FluentWidgetTitleBar
from qframelesswindow import TitleBarButton

from software.ui.helpers.fluent_tooltip import install_tooltip_filter
from software.ui.helpers.theme_style import (
    apply_transparent_stacked_widget,
    apply_transparent_surface,
)
from software.ui.shell.wizard_step_bar import WizardStepBar


class TopFluentTitleBar(FluentWidgetTitleBar):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        if sys.platform != "darwin":
            self.setFixedHeight(42)
            self.hBoxLayout.setContentsMargins(16, 0, 0, 0)
            self.hBoxLayout.setSpacing(8)

        self.toolbar_widget = QWidget(self)
        apply_transparent_surface(self.toolbar_widget)
        self.toolbar_layout = QHBoxLayout(self.toolbar_widget)
        self.toolbar_layout.setContentsMargins(0, 0, 8, 0)
        self.toolbar_layout.setSpacing(4)

        self.config_btn = TransparentDropDownPushButton(
            FluentIcon.DOCUMENT, "配置", self.toolbar_widget
        )
        self.config_btn.setFixedHeight(30)
        self.config_btn.setIconSize(QSize(14, 14))
        self.toolbar_layout.addWidget(self.config_btn)

        self.settings_btn = TransparentToolButton(FluentIcon.SETTING, self.toolbar_widget)
        self.settings_btn.setFixedSize(32, 30)
        self.settings_btn.setIconSize(QSize(14, 14))
        self.settings_btn.setToolTip("设置")
        install_tooltip_filter(self.settings_btn)
        self.toolbar_layout.addWidget(self.settings_btn)

        self.community_btn = TransparentToolButton(FluentIcon.CHAT, self.toolbar_widget)
        self.community_btn.setFixedSize(32, 30)
        self.community_btn.setIconSize(QSize(14, 14))
        self.community_btn.setToolTip("社区")
        install_tooltip_filter(self.community_btn)
        self.toolbar_layout.addWidget(self.community_btn)

        self.more_btn = TransparentToolButton(FluentIcon.MORE, self.toolbar_widget)
        self.more_btn.setFixedSize(32, 30)
        self.more_btn.setIconSize(QSize(14, 14))
        self.more_btn.setToolTip("更多")
        install_tooltip_filter(self.more_btn)
        self.toolbar_layout.addWidget(self.more_btn)

        insert_pos = max(self.hBoxLayout.count() - 1, 0)
        self.hBoxLayout.insertWidget(
            insert_pos,
            self.toolbar_widget,
            0,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        )

        self._apply_title_button_theme()
        qconfig.themeChanged.connect(self._apply_title_button_theme)

    def _apply_title_button_theme(self, *_args) -> None:
        FluentStyleSheet.FLUENT_WINDOW.apply(self)
        for button in self.findChildren(TitleBarButton):
            FluentStyleSheet.FLUENT_WINDOW.apply(button)


class AuxiliaryPageHeader(QWidget):
    backRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        apply_transparent_surface(self)
        self.setFixedHeight(40)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 4, 16, 4)
        layout.setSpacing(10)

        self.back_btn = TransparentToolButton(FluentIcon.RETURN, self)
        self.back_btn.setFixedSize(30, 30)
        self.back_btn.setToolTip("返回工作台")
        install_tooltip_filter(self.back_btn)
        self.back_btn.clicked.connect(self.backRequested.emit)
        layout.addWidget(self.back_btn)

        self.title_label = SubtitleLabel("", self)
        layout.addWidget(self.title_label)
        layout.addStretch(1)

    def set_title(self, title: str) -> None:
        self.title_label.setText(str(title or "").strip())


class TopFluentWindow(FluentWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent=parent)
        self.top_title_bar = TopFluentTitleBar(self)
        self.setTitleBar(self.top_title_bar)

        self.root_layout = QVBoxLayout(self)
        self.root_layout.setContentsMargins(0, self.top_title_bar.height(), 0, 0)
        self.root_layout.setSpacing(0)

        self.header_stack = QStackedWidget(self)
        apply_transparent_stacked_widget(self.header_stack)
        self.header_stack.setFixedHeight(40)

        self.step_bar = WizardStepBar(parent=self.header_stack)
        self.aux_header = AuxiliaryPageHeader(parent=self.header_stack)
        self.header_stack.addWidget(self.step_bar)
        self.header_stack.addWidget(self.aux_header)
        self.header_stack.setCurrentWidget(self.step_bar)
        self.root_layout.addWidget(self.header_stack)

        self.header_separator = HorizontalSeparator(self)
        self.root_layout.addWidget(self.header_separator)

        self.stackedWidget = PopUpAniStackedWidget(self)
        apply_transparent_stacked_widget(self.stackedWidget)
        self.root_layout.addWidget(self.stackedWidget, 1)

        self._workbench_widget: QWidget | None = None
        self._page_titles: dict[QWidget, str] = {}
        self.aux_header.backRequested.connect(self.return_to_workbench)

    def set_workbench_widget(self, widget: QWidget) -> None:
        self._workbench_widget = widget
        if self.stackedWidget.indexOf(widget) == -1:
            self.stackedWidget.addWidget(widget, deltaX=0, deltaY=36)
        self.stackedWidget.setCurrentWidget(widget, needPopOut=False)
        self.header_stack.setCurrentWidget(self.step_bar)

    def register_auxiliary_page(self, widget: QWidget, title: str) -> None:
        self._page_titles[widget] = title
        if self.stackedWidget.indexOf(widget) == -1:
            self.stackedWidget.addWidget(widget, deltaX=0, deltaY=36)

    def switchTo(self, interface: QWidget) -> None:
        if self.stackedWidget.indexOf(interface) == -1:
            self.stackedWidget.addWidget(interface, deltaX=0, deltaY=36)
        self.stackedWidget.setCurrentWidget(interface, needPopOut=False)
        if interface is self._workbench_widget:
            self.header_stack.setCurrentWidget(self.step_bar)
        else:
            title = self._page_titles.get(interface, "")
            self.aux_header.set_title(title)
            self.header_stack.setCurrentWidget(self.aux_header)

    def return_to_workbench(self) -> None:
        if self._workbench_widget is not None:
            self.switchTo(self._workbench_widget)
