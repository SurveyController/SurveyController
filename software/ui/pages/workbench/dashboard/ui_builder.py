from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import (
    Action,
    CommandBar,
    FluentIcon,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    ScrollArea,
    SegmentedWidget,
)

from software.ui.helpers.fluent_tooltip import install_tooltip_filter
from software.ui.helpers.theme_style import (
    apply_segmented_item_style,
    apply_transparent_scroll_area,
    apply_transparent_stacked_widget,
    apply_transparent_surface,
)
from software.ui.pages.workbench.dashboard.execution_panel import DashboardExecutionPanel
from software.ui.pages.workbench.dashboard.run_setup_panel import DashboardRunSetupPanel
from software.ui.widgets.paste_only_menu import PasteOnlyMenu
from software.ui.widgets.slide_stacked_widget import HorizontalSlideStackedWidget


def build_dashboard_page_ui(page: Any) -> None:
    root_layout = QVBoxLayout(page)
    root_layout.setContentsMargins(0, 0, 0, 0)
    root_layout.setSpacing(0)

    page.save_cfg_action = Action(FluentIcon.SAVE, "保存配置", page)

    main_stack = HorizontalSlideStackedWidget(page)
    apply_transparent_stacked_widget(main_stack)
    page.main_stack = main_stack
    root_layout.addWidget(main_stack, 1)

    _build_import_step(page, main_stack)
    _build_questions_step(page, main_stack)
    _build_strategy_step(page, main_stack)
    _build_run_setup_step(page, main_stack)
    _build_execution_step(page, main_stack)

    main_stack.addWidget(page.home_view)
    main_stack.addWidget(page.question_step_host)
    main_stack.addWidget(page.strategy_step_host)
    main_stack.addWidget(page.run_setup_host)
    main_stack.addWidget(page.execution_host)
    main_stack.setCurrentWidget(page.home_view)


def _build_import_step(page: Any, main_stack: HorizontalSlideStackedWidget) -> None:
    home_view = QWidget(main_stack)
    apply_transparent_surface(home_view)
    page.home_view = home_view
    outer = QVBoxLayout(home_view)
    outer.setContentsMargins(24, 14, 24, 18)

    scroll = ScrollArea(home_view)
    scroll.setWidgetResizable(True)
    inner = QWidget(home_view)
    apply_transparent_surface(inner)
    scroll.setWidget(inner)
    apply_transparent_scroll_area(scroll)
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
    page.config_command_bar.addActions([page.config_list_action, page.load_cfg_action])
    page.config_command_bar.resizeToSuitableWidth()
    actions_row.addWidget(page.config_command_bar)
    layout.addLayout(actions_row)

    content = QWidget(inner)
    apply_transparent_surface(content)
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
    apply_transparent_surface(entry_container, borderless=True)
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


def _build_questions_step(page: Any, main_stack: HorizontalSlideStackedWidget) -> None:
    question_step_host = QWidget(main_stack)
    apply_transparent_surface(question_step_host)
    step_layout = QVBoxLayout(question_step_host)
    step_layout.setContentsMargins(0, 0, 0, 0)
    step_layout.setSpacing(0)

    mode_bar = QWidget(question_step_host)
    apply_transparent_surface(mode_bar)
    mode_layout = QHBoxLayout(mode_bar)
    mode_layout.setContentsMargins(16, 10, 16, 6)
    mode_layout.setSpacing(12)

    mode_segmented = SegmentedWidget(mode_bar)
    mode_segmented.addItem(routeKey="standard", text="自主配比")
    mode_segmented.addItem(routeKey="reverse_fill", text="Excel 反填")
    mode_segmented.setFixedHeight(32)
    apply_segmented_item_style(mode_segmented)
    mode_segmented.setCurrentItem("standard")
    mode_layout.addWidget(mode_segmented, 0, Qt.AlignmentFlag.AlignVCenter)
    mode_layout.addStretch(1)

    question_search_slot = QWidget(mode_bar)
    apply_transparent_surface(question_search_slot)
    question_search_layout = QHBoxLayout(question_search_slot)
    question_search_layout.setContentsMargins(0, 0, 0, 0)
    question_search_layout.setSpacing(0)
    mode_layout.addWidget(question_search_slot, 0, Qt.AlignmentFlag.AlignVCenter)
    step_layout.addWidget(mode_bar)

    question_mode_stack = QStackedWidget(question_step_host)
    apply_transparent_stacked_widget(question_mode_stack)

    wizard_host = QWidget(question_mode_stack)
    apply_transparent_surface(wizard_host)
    wizard_host_layout = QVBoxLayout(wizard_host)
    wizard_host_layout.setContentsMargins(0, 0, 0, 0)
    wizard_host_layout.setSpacing(0)

    reverse_fill_host = QWidget(question_mode_stack)
    apply_transparent_surface(reverse_fill_host)
    reverse_fill_layout = QVBoxLayout(reverse_fill_host)
    reverse_fill_layout.setContentsMargins(0, 0, 0, 0)
    reverse_fill_layout.setSpacing(0)

    question_mode_stack.addWidget(wizard_host)
    question_mode_stack.addWidget(reverse_fill_host)
    question_mode_stack.setCurrentWidget(wizard_host)
    step_layout.addWidget(question_mode_stack, 1)

    page.question_step_host = question_step_host
    page.mode_segmented = mode_segmented
    page.question_search_slot = question_search_slot
    page.question_mode_stack = question_mode_stack
    page.wizard_host = wizard_host
    page.reverse_fill_host = reverse_fill_host
    mode_segmented.currentItemChanged.connect(page._on_fill_mode_selected)


def _build_strategy_step(page: Any, main_stack: HorizontalSlideStackedWidget) -> None:
    strategy_step_host = QWidget(main_stack)
    apply_transparent_surface(strategy_step_host)
    layout = QVBoxLayout(strategy_step_host)
    layout.setContentsMargins(20, 8, 20, 16)
    layout.setSpacing(12)

    if page.strategy_page is not None:
        page.strategy_page.setParent(strategy_step_host)
        layout.addWidget(page.strategy_page, 1)

    footer_row = QHBoxLayout()
    footer_row.setContentsMargins(0, 4, 0, 0)
    footer_row.setSpacing(12)

    strategy_back_btn = PushButton(FluentIcon.RETURN, "上一步", strategy_step_host)
    strategy_back_btn.setFixedHeight(38)
    footer_row.addWidget(strategy_back_btn)
    footer_row.addStretch(1)

    strategy_next_btn = PrimaryPushButton(FluentIcon.RIGHT_ARROW, "下一步", strategy_step_host)
    strategy_next_btn.setFixedHeight(38)
    footer_row.addWidget(strategy_next_btn)
    layout.addLayout(footer_row)

    strategy_back_btn.clicked.connect(page._reopen_inline_wizard_from_strategy)
    strategy_next_btn.clicked.connect(page._proceed_from_strategy_to_run_setup)

    page.strategy_step_host = strategy_step_host
    page.strategy_back_btn = strategy_back_btn
    page.strategy_next_btn = strategy_next_btn


def _build_run_setup_step(page: Any, main_stack: HorizontalSlideStackedWidget) -> None:
    run_setup_host = QWidget(main_stack)
    apply_transparent_surface(run_setup_host)
    run_setup_host_layout = QVBoxLayout(run_setup_host)
    run_setup_host_layout.setContentsMargins(0, 0, 0, 0)
    run_setup_host_layout.setSpacing(0)
    run_setup_panel = DashboardRunSetupPanel(page, run_setup_host)
    run_setup_host_layout.addWidget(run_setup_panel, 1)
    page.run_setup_host = run_setup_host
    page.run_setup_panel = run_setup_panel

    run_setup_panel.backRequested.connect(page._return_from_run_setup)
    run_setup_panel.saveConfigRequested.connect(page.save_cfg_action.trigger)
    run_setup_panel.startRequested.connect(lambda: page._on_start_clicked())


def _build_execution_step(page: Any, main_stack: HorizontalSlideStackedWidget) -> None:
    execution_host = QWidget(main_stack)
    apply_transparent_surface(execution_host)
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
