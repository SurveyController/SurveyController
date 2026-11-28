from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    Action,
    CommandBar,
    FluentIcon,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    ScrollArea,
)

from software.ui.helpers.fluent_tooltip import install_tooltip_filter
from software.ui.pages.workbench.dashboard.execution_panel import DashboardExecutionPanel
from software.ui.pages.workbench.dashboard.run_setup_panel import DashboardRunSetupPanel
from software.ui.widgets.paste_only_menu import PasteOnlyMenu
from software.ui.widgets.slide_stacked_widget import HorizontalSlideStackedWidget


def build_dashboard_page_ui(page: Any) -> None:
    root_layout = QVBoxLayout(page)
    root_layout.setContentsMargins(0, 0, 0, 0)
    root_layout.setSpacing(0)

    main_stack = HorizontalSlideStackedWidget(page)
    main_stack.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    main_stack.setAutoFillBackground(False)
    main_stack.setStyleSheet(
        "HorizontalSlideStackedWidget { background: transparent; border: none; }"
    )
    page.main_stack = main_stack
    root_layout.addWidget(main_stack, 1)

    home_view = QWidget(main_stack)
    home_view.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    home_view.setAutoFillBackground(False)
    page.home_view = home_view
    outer = QVBoxLayout(home_view)
    outer.setContentsMargins(24, 14, 24, 18)

    scroll = ScrollArea(home_view)
    scroll.setWidgetResizable(True)
    inner = QWidget(home_view)
    inner.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    inner.setAutoFillBackground(False)
    scroll.setWidget(inner)
    scroll.enableTransparentBackground()
    scroll.viewport().setAutoFillBackground(False)
    scroll.viewport().setStyleSheet("background: transparent;")
    layout = QVBoxLayout(inner)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)

    actions_row = QHBoxLayout()
    actions_row.setContentsMargins(0, 0, 0, 0)
    actions_row.addStretch(1)
    page.config_command_bar = CommandBar(inner)
    page.config_command_bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    page.config_list_action = Action(FluentIcon.MENU, "配置列表", page.config_command_bar)
    page.load_cfg_action = Action(FluentIcon.DOCUMENT, "载入配置", page.config_command_bar)
    page.save_cfg_action = Action(FluentIcon.SAVE, "保存配置", page.config_command_bar)
    page.config_command_bar.addActions(
        [page.config_list_action, page.load_cfg_action, page.save_cfg_action]
    )
    page.config_command_bar.resizeToSuitableWidth()
    actions_row.addWidget(page.config_command_bar)
    layout.addLayout(actions_row)

    content = QWidget(inner)
    content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    content.setAutoFillBackground(False)
    content_layout = QVBoxLayout(content)
    content_layout.setContentsMargins(0, 0, 0, 0)
    content_layout.setSpacing(0)
    content_layout.addStretch(1)

    entry_row = QHBoxLayout()
    entry_row.setContentsMargins(0, 0, 0, 0)
    entry_row.addStretch(1)

    entry_container = QWidget(content)
    entry_container.setAcceptDrops(True)
    entry_container.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    entry_container.setStyleSheet("background: transparent; border: none;")
    entry_container.setMaximumWidth(760)
    entry_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    entry_layout = QVBoxLayout(entry_container)
    entry_layout.setContentsMargins(0, 0, 0, 0)
    entry_layout.setSpacing(20)

    url_edit = LineEdit(entry_container)
    url_edit.setPlaceholderText("在此拖入/粘贴问卷二维码图片或输入问卷链接")
    url_edit.setClearButtonEnabled(True)
    url_edit.setAcceptDrops(True)
    url_edit.setFixedHeight(50)
    url_font = url_edit.font()
    url_font.setPointSize(11)
    url_edit.setFont(url_font)
    paste_only_menu = PasteOnlyMenu(entry_container)
    url_edit.installEventFilter(paste_only_menu)
    entry_layout.addWidget(url_edit)

    action_row = QHBoxLayout()
    action_row.setContentsMargins(0, 0, 0, 0)
    action_row.setSpacing(16)
    action_row.addStretch(1)

    qr_btn = PushButton(FluentIcon.QRCODE, "上传二维码", entry_container)
    qr_btn.setFixedHeight(44)
    qr_btn.setMinimumWidth(148)
    qr_btn.setIconSize(QSize(18, 18))
    qr_btn.setToolTip("上传问卷二维码图片")
    install_tooltip_filter(qr_btn)
    action_row.addWidget(qr_btn)

    parse_btn = PrimaryPushButton(FluentIcon.PLAY, "自动配置问卷", entry_container)
    parse_btn.setFixedHeight(44)
    parse_btn.setMinimumWidth(176)
    parse_btn.setIconSize(QSize(18, 18))
    action_row.addWidget(parse_btn)

    action_row.addStretch(1)
    entry_layout.addLayout(action_row)

    page.link_card = entry_container
    page.qr_btn = qr_btn
    page.url_edit = url_edit
    page.parse_btn = parse_btn
    page._paste_only_menu = paste_only_menu
    page._link_entry_widgets = (entry_container, qr_btn, url_edit, parse_btn)
    for widget in page._link_entry_widgets:
        widget.installEventFilter(page)

    entry_row.addWidget(entry_container, 8)
    entry_row.addStretch(1)
    content_layout.addLayout(entry_row)

    content_layout.addStretch(1)
    layout.addWidget(content, 1)
    outer.addWidget(scroll, 1)

    wizard_host = QWidget(main_stack)
    wizard_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    wizard_host.setAutoFillBackground(False)
    wizard_host_layout = QVBoxLayout(wizard_host)
    wizard_host_layout.setContentsMargins(0, 0, 0, 0)
    wizard_host_layout.setSpacing(0)
    page.wizard_host = wizard_host

    run_setup_host = QWidget(main_stack)
    run_setup_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    run_setup_host.setAutoFillBackground(False)
    run_setup_host_layout = QVBoxLayout(run_setup_host)
    run_setup_host_layout.setContentsMargins(0, 0, 0, 0)
    run_setup_host_layout.setSpacing(0)
    run_setup_panel = DashboardRunSetupPanel(page, run_setup_host)
    run_setup_host_layout.addWidget(run_setup_panel, 1)
    page.run_setup_host = run_setup_host
    page.run_setup_panel = run_setup_panel

    run_setup_panel.backRequested.connect(page._reopen_inline_wizard_from_run_setup)
    run_setup_panel.startRequested.connect(lambda: page._on_start_clicked())

    execution_host = QWidget(main_stack)
    execution_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    execution_host.setAutoFillBackground(False)
    execution_host_layout = QVBoxLayout(execution_host)
    execution_host_layout.setContentsMargins(0, 0, 0, 0)
    execution_host_layout.setSpacing(0)
    execution_panel = DashboardExecutionPanel(execution_host)
    execution_host_layout.addWidget(execution_panel, 1)
    page.execution_host = execution_host
    page.execution_panel = execution_panel

    execution_panel.backRequested.connect(page.return_to_run_setup_step)
    pause_run = getattr(page.controller, "pause_run", None)
    if callable(pause_run):
        execution_panel.pauseRequested.connect(pause_run)
    resume_run = getattr(page.controller, "resume_run", None)
    if callable(resume_run):
        execution_panel.resumeRequested.connect(resume_run)
    stop_run = getattr(page.controller, "stop_run", None)
    if callable(stop_run):
        execution_panel.stopRequested.connect(stop_run)
    execution_panel.restartRequested.connect(lambda: page._on_start_clicked())

    main_stack.addWidget(home_view)
    main_stack.addWidget(wizard_host)
    main_stack.addWidget(run_setup_host)
    main_stack.addWidget(execution_host)
    main_stack.setCurrentWidget(home_view)
