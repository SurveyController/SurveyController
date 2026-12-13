from __future__ import annotations

import sys

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QStackedWidget, QWidget
from qfluentwidgets import (
    FluentIcon,
    FluentStyleSheet,
    HorizontalSeparator,
    PopUpAniStackedWidget,
    SubtitleLabel,
    TransparentToolButton,
    qconfig,
)
from qfluentwidgets.window.fluent_window import FluentWidget, FluentWidgetTitleBar
from qframelesswindow import TitleBarButton

from software.ui.helpers.fluent_tooltip import install_tooltip_filter
from software.ui.helpers.layout_helpers import make_hbox, make_vbox
from software.ui.helpers.theme_style import (
    apply_transparent_stacked_widget,
    apply_transparent_surface,
)
from software.ui.shell.wizard_step_bar import STEP_BAR_HEIGHT, WizardStepBar


class TopFluentTitleBar(FluentWidgetTitleBar):
    settings_btn: TransparentToolButton
    community_btn: TransparentToolButton
    more_btn: TransparentToolButton

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        if sys.platform != "darwin":
            self.setFixedHeight(42)
            self.hBoxLayout.setContentsMargins(16, 0, 0, 0)
            self.hBoxLayout.setSpacing(8)

        self.toolbar_widget = QWidget(self)
        apply_transparent_surface(self.toolbar_widget)
        self.toolbar_layout = make_hbox(self.toolbar_widget, margins=(0, 0, 8, 0), spacing=4)

        for attr, icon, tip in (
            ("settings_btn", FluentIcon.SETTING, "设置"),
            ("community_btn", FluentIcon.CHAT, "社区"),
            ("more_btn", FluentIcon.MORE, "更多"),
        ):
            btn = TransparentToolButton(icon, self.toolbar_widget)
            btn.setFixedSize(32, 30)
            btn.setIconSize(QSize(14, 14))
            btn.setToolTip(tip)
            install_tooltip_filter(btn)
            setattr(self, attr, btn)
            self.toolbar_layout.addWidget(btn)

        self.hBoxLayout.insertWidget(
            max(self.hBoxLayout.count() - 1, 0),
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
        self.setFixedHeight(STEP_BAR_HEIGHT)
        layout = make_hbox(self, margins=(20, 8, 20, 8), spacing=10)

        self.back_btn = TransparentToolButton(FluentIcon.RETURN, self)
        self.back_btn.setFixedSize(34, 34)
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

        self.root_layout = make_vbox(self, margins=(0, self.top_title_bar.height(), 0, 0))
        self.header_stack = QStackedWidget(self)
        apply_transparent_stacked_widget(self.header_stack)
        self.header_stack.setFixedHeight(STEP_BAR_HEIGHT)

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

    def _ensure_in_stack(self, widget: QWidget) -> None:
        if self.stackedWidget.indexOf(widget) == -1:
            self.stackedWidget.addWidget(widget, deltaX=0, deltaY=36)

    def set_workbench_widget(self, widget: QWidget) -> None:
        self._workbench_widget = widget
        self._ensure_in_stack(widget)
        self.stackedWidget.setCurrentWidget(widget, needPopOut=False)
        self.header_stack.setCurrentWidget(self.step_bar)

    def register_auxiliary_page(self, widget: QWidget, title: str) -> None:
        self._page_titles[widget] = title
        self._ensure_in_stack(widget)

    def switchTo(self, interface: QWidget) -> None:
        self._ensure_in_stack(interface)
        self.stackedWidget.setCurrentWidget(interface, needPopOut=False)
        if interface is self._workbench_widget:
            self.header_stack.setCurrentWidget(self.step_bar)
        else:
            self.aux_header.set_title(self._page_titles.get(interface, ""))
            self.header_stack.setCurrentWidget(self.aux_header)

    def return_to_workbench(self) -> None:
        if self._workbench_widget is not None:
            self.switchTo(self._workbench_widget)
