from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLayout, QStackedWidget, QWidget
from qfluentwidgets import (
    Action,
    CommandBar,
    FluentIcon,
    PrimaryPushButton,
    ScrollArea,
    SegmentedWidget,
)

from software.ui.helpers.theme_style import (
    apply_segmented_item_style,
    apply_transparent_scroll_area,
    apply_transparent_stacked_widget,
    apply_transparent_surface,
)
from software.ui.pages.workbench.dashboard.execution_panel import DashboardExecutionPanel
from software.ui.pages.workbench.dashboard.run_setup_panel import DashboardRunSetupPanel
from software.ui.pages.workbench.dashboard.scheduled_prefill_panel import ScheduledPrefillPanel
from software.ui.pages.workbench.shared.layout_helpers import hbox, make_button, vbox
from software.ui.pages.workbench.shared.survey_link_entry import build_survey_link_entry
from software.ui.widgets.slide_stacked_widget import HorizontalSlideStackedWidget

if TYPE_CHECKING:
    from .page import DashboardPage


def _make_host(parent: QWidget, child: QWidget | None = None) -> QWidget:
    host = QWidget(parent)
    apply_transparent_surface(host)
    vbox(host, margins=0, spacing=0, items=((child, 1),) if child is not None else ())
    return host


def build_dashboard_page_ui(page: DashboardPage) -> None:
    page.save_cfg_action = Action(FluentIcon.SAVE, "保存配置", page)
    main_stack = HorizontalSlideStackedWidget(page)
    apply_transparent_stacked_widget(main_stack)
    page.main_stack = main_stack
    vbox(page, margins=0, spacing=0, items=((main_stack, 1),))

    _build_import_step(page, main_stack)
    _build_questions_step(page, main_stack)
    _build_scheduled_prefill_step(page, main_stack)
    _build_strategy_step(page, main_stack)
    _build_run_setup_step(page, main_stack)
    _build_execution_step(page, main_stack)

    for widget in (
        page.home_view,
        page.question_step_host,
        page.scheduled_prefill_host,
        page.strategy_step_host,
        page.run_setup_host,
        page.execution_host,
    ):
        main_stack.addWidget(widget)
    main_stack.setCurrentWidget(page.home_view)


def _build_import_step(page: DashboardPage, main_stack: HorizontalSlideStackedWidget) -> None:
    home_view = QWidget(main_stack)
    apply_transparent_surface(home_view)
    page.home_view = home_view

    scroll = ScrollArea(home_view)
    scroll.setWidgetResizable(True)
    inner = QWidget(home_view)
    apply_transparent_surface(inner)
    scroll.setWidget(inner)
    apply_transparent_scroll_area(scroll)

    page.config_command_bar = CommandBar(inner)
    page.config_command_bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    page.config_list_action = Action(FluentIcon.MENU, "配置列表", page.config_command_bar)
    page.load_cfg_action = Action(FluentIcon.DOCUMENT, "载入配置", page.config_command_bar)
    page.config_command_bar.addActions([page.config_list_action, page.load_cfg_action])
    page.config_command_bar.resizeToSuitableWidth()

    content = QWidget(inner)
    apply_transparent_surface(content)
    entry_row, parts = build_survey_link_entry(
        content,
        placeholder="在此拖入/粘贴问卷二维码图片或输入问卷链接",
        parse_button_text="自动配置问卷",
        parse_button_min_width=176,
    )
    page.link_card = parts.container
    page.qr_btn = parts.qr_btn
    page.url_edit = parts.url_edit
    page.parse_btn = parts.parse_btn
    page._link_entry_widgets = (parts.container, parts.qr_btn, parts.url_edit, parts.parse_btn)
    for widget in page._link_entry_widgets:
        widget.installEventFilter(page)

    vbox(content, margins=0, spacing=0, items=(None, entry_row, None))
    vbox(
        inner,
        margins=0,
        spacing=0,
        items=(hbox(margins=0, items=(None, page.config_command_bar)), (content, 1)),
    )
    vbox(home_view, margins=(24, 14, 24, 18), items=((scroll, 1),))


def _build_questions_step(page: DashboardPage, main_stack: HorizontalSlideStackedWidget) -> None:
    question_step_host = QWidget(main_stack)
    apply_transparent_surface(question_step_host)

    mode_bar = QWidget(question_step_host)
    apply_transparent_surface(mode_bar)
    mode_segmented = SegmentedWidget(mode_bar)
    mode_segmented.addItem(routeKey="standard", text="自主配比")
    mode_segmented.addItem(routeKey="reverse_fill", text="Excel 反填")
    mode_segmented.setFixedHeight(32)
    apply_segmented_item_style(mode_segmented)
    mode_segmented.setCurrentItem("standard")

    question_search_slot = QWidget(mode_bar)
    apply_transparent_surface(question_search_slot)
    hbox(question_search_slot, margins=0, spacing=0)
    align_v = Qt.AlignmentFlag.AlignVCenter
    hbox(
        mode_bar,
        margins=(16, 10, 16, 6),
        spacing=12,
        items=((mode_segmented, 0, align_v), None, (question_search_slot, 0, align_v)),
    )

    question_mode_stack = QStackedWidget(question_step_host)
    apply_transparent_stacked_widget(question_mode_stack)
    wizard_host = _make_host(question_mode_stack)
    reverse_fill_host = _make_host(question_mode_stack)
    question_mode_stack.addWidget(wizard_host)
    question_mode_stack.addWidget(reverse_fill_host)
    question_mode_stack.setCurrentWidget(wizard_host)
    vbox(question_step_host, margins=0, spacing=0, items=(mode_bar, (question_mode_stack, 1)))

    page.question_step_host = question_step_host
    page.mode_segmented = mode_segmented
    page.question_search_slot = question_search_slot
    page.question_mode_stack = question_mode_stack
    page.wizard_host = wizard_host
    page.reverse_fill_host = reverse_fill_host
    mode_segmented.currentItemChanged.connect(page._on_fill_mode_selected)


def _build_scheduled_prefill_step(
    page: DashboardPage, main_stack: HorizontalSlideStackedWidget
) -> None:
    panel = ScheduledPrefillPanel(main_stack)
    page.scheduled_prefill_host = _make_host(main_stack, panel)
    page.scheduled_prefill_panel = panel
    panel.backRequested.connect(page.return_to_home_view)
    panel.autoOpenReached.connect(page._on_scheduled_auto_open_reached)
    panel.startRequested.connect(page._on_scheduled_start_clicked)
    panel.rulesChanged.connect(page._on_scheduled_rules_changed)


def _build_strategy_step(page: DashboardPage, main_stack: HorizontalSlideStackedWidget) -> None:
    host = QWidget(main_stack)
    apply_transparent_surface(host)
    items: list[tuple[QWidget, int] | QWidget | QLayout] = []
    if page.strategy_page is not None:
        page.strategy_page.setParent(host)
        items.append((page.strategy_page, 1))
    back_btn = make_button(
        "上一步", host, icon=FluentIcon.RETURN, on_click=page._reopen_inline_wizard_from_strategy
    )
    next_btn = make_button(
        "下一步",
        host,
        icon=FluentIcon.RIGHT_ARROW,
        cls=PrimaryPushButton,
        on_click=page._proceed_from_strategy_to_run_setup,
    )
    back_btn.setFixedHeight(38)
    next_btn.setFixedHeight(38)
    items.append(hbox(margins=(0, 4, 0, 0), spacing=12, items=(back_btn, None, next_btn)))
    vbox(host, margins=(20, 8, 20, 16), spacing=12, items=items)
    page.strategy_step_host = host
    page.strategy_back_btn = back_btn
    page.strategy_next_btn = next_btn


def _build_run_setup_step(page: DashboardPage, main_stack: HorizontalSlideStackedWidget) -> None:
    panel = DashboardRunSetupPanel(page, main_stack)
    page.run_setup_host = _make_host(main_stack, panel)
    page.run_setup_panel = panel
    panel.backRequested.connect(page._return_from_run_setup)
    panel.saveConfigRequested.connect(page.save_cfg_action.trigger)
    panel.startRequested.connect(lambda: page._on_start_clicked())


def _build_execution_step(page: DashboardPage, main_stack: HorizontalSlideStackedWidget) -> None:
    panel = DashboardExecutionPanel(main_stack)
    page.execution_host = _make_host(main_stack, panel)
    page.execution_panel = panel
    panel.backRequested.connect(page.return_to_run_setup_step)
    for sig, attr in (
        (panel.pauseRequested, "pause_run"),
        (panel.resumeRequested, "resume_run"),
        (panel.stopRequested, "stop_run"),
    ):
        if callable(fn := getattr(page.controller, attr, None)):
            sig.connect(fn)
    panel.restartRequested.connect(lambda: page._on_start_clicked())
