from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QApplication, QFileDialog
from surveycore.providers.contracts import ensure_survey_question_metas

from software.logging.action_logger import log_action
from software.providers.common import (
    SURVEY_PROVIDER_WJX,
    detect_survey_provider,
    is_supported_survey_url,
    is_wjx_survey_url,
    normalize_survey_provider,
)
from software.ui.pages.workbench.reverse_fill.logic import (
    is_supported_excel_path,
    iter_supported_drop_paths,
)
from software.ui.pages.workbench.shared.run_feedback import replace_feedback_progress_infobar

if TYPE_CHECKING:
    from .page import ReverseFillPage


def bind_reverse_fill_events(page: ReverseFillPage) -> None:
    page.entry_panel.qr_btn.clicked.connect(page._on_qr_clicked)
    page.entry_panel.url_edit.returnPressed.connect(page._on_parse_clicked)
    page.entry_panel.parse_btn.clicked.connect(page._on_parse_clicked)
    page.entry_panel.url_edit.textChanged.connect(page._on_url_text_changed)
    page.entry_panel.continueRequested.connect(page.open_workspace_step)

    page.workspace_panel.browseFileRequested.connect(page._browse_excel_file)
    page.workspace_panel.cancelPreviewRequested.connect(page._cancel_preview)
    page.workspace_panel.openWizardRequested.connect(page._open_wizard)
    page.workspace_panel.proceedRequested.connect(page._on_proceed_clicked)
    page.workspace_panel.formatChanged.connect(page._on_format_changed)
    page.workspace_panel.startRowChanged.connect(page._on_start_row_changed)

    QApplication.clipboard().dataChanged.connect(page._on_clipboard_changed)


def prepare_reverse_fill_start_target(page: ReverseFillPage) -> bool:
    if bool(getattr(page, "_preview_in_flight", False)):
        page._toast("反填数据正在预检，请等待结果后再启动", "warning", duration=3200)
        return False
    if page._last_spec is None:
        page._refresh_preview()
    spec = page._last_spec
    if spec is None:
        page._toast(
            page._last_error or "反填数据还没预检成功，暂时不能启动", "error", duration=3200
        )
        return False
    if int(getattr(spec, "blocking_issue_count", 0) or 0) > 0:
        page._toast("存在阻塞项，请先处理异常后再开始执行", "warning", duration=3200)
        return False
    effective_target = max(0, int(getattr(spec, "target_num", 0) or 0))
    if effective_target <= 0:
        page._toast(
            "当前 Excel 没有可提交的有效行，先检查起始行和表格内容", "warning", duration=3200
        )
        return False
    if (coordinator := getattr(page, "_run_coordinator", None)) is not None:
        coordinator.set_reverse_fill_target(effective_target)
    return True


def _validate_wjx_url(page: ReverseFillPage, *, wjx_only_msg: str) -> str | None:
    url = page.url_edit.text().strip()
    if not url:
        page._toast("请先输入问卷链接或贴入二维码", "warning")
        return None
    if not is_supported_survey_url(url):
        page._toast("仅支持问卷星、腾讯问卷与 Credamo 见数链接", "error", duration=3000)
        return None
    if not is_wjx_survey_url(url):
        page._toast(wjx_only_msg, "error", duration=3000)
        return None
    return url


def validate_reverse_fill_start_url(page: ReverseFillPage) -> bool:
    url = _validate_wjx_url(page, wjx_only_msg="Excel 反填目前只支持问卷星公开问卷链接")
    if url is None:
        return False
    if url != page._parsed_url:
        page._toast("反填链接已修改，请先按回车解析问卷结构", "warning", duration=3200)
        return False
    return True


def browse_excel_file(page: ReverseFillPage) -> None:
    source_path = str(getattr(page, "_source_path", "") or "").strip()
    path, _ = QFileDialog.getOpenFileName(
        page,
        "选择源数据 Excel 文件",
        os.path.dirname(source_path) if source_path else "",
        "Excel 数据工作表 (*.xlsx);;所有包含的文件 (*.*)",
    )
    if path:
        apply_excel_source_path(page, path)


def on_format_changed(page: ReverseFillPage, fmt: str) -> None:
    page._selected_format_value = str(fmt or "auto")
    page.configurationChanged.emit({"reverse_fill_format": page._selected_format_value})
    if str(getattr(page, "_source_path", "") or "").strip():
        page._refresh_preview()


def on_start_row_changed(page: ReverseFillPage, value: int) -> None:
    page._start_row_value = max(1, int(value or 1))
    page.configurationChanged.emit({"reverse_fill_start_row": page._start_row_value})
    if str(getattr(page, "_source_path", "") or "").strip():
        page._refresh_preview()


def mime_has_excel_file(event: QDropEvent) -> bool:
    mime_data = event.mimeData()
    return bool(mime_data and mime_data.hasUrls() and iter_supported_drop_paths(mime_data.urls()))


def extract_excel_path_from_drop(page: ReverseFillPage, event: QDropEvent) -> str:
    mime_data = event.mimeData()
    if not mime_data or not mime_data.hasUrls():
        return ""
    if paths := iter_supported_drop_paths(mime_data.urls()):
        return paths[0]
    page._toast("这里只支持拖入 .xlsx 表格文件", "warning", duration=2600)
    return ""


def apply_excel_source_path(page: ReverseFillPage, file_path: str) -> None:
    normalized = str(file_path or "").strip()
    if not is_supported_excel_path(normalized):
        page._toast("请选择 .xlsx 表格文件", "warning", duration=2600)
        return
    page._source_path = normalized
    page.configurationChanged.emit(
        {"reverse_fill_source_path": normalized, "reverse_fill_enabled": True}
    )
    page._refresh_preview()
    if (
        callable(getattr(page, "_context_ready", None))
        and page._context_ready()
        and hasattr(page, "open_workspace_step")
    ):
        page.open_workspace_step()


def on_parse_clicked(page: ReverseFillPage) -> None:
    url = _validate_wjx_url(page, wjx_only_msg="Excel 反填目前仅支持问卷星公开问卷链接")
    if url is None:
        return
    page._parse_requested_from_reverse_fill = True
    page.surveyUrlChanged.emit(url)
    page._toast("正在解析问卷结构...", "info", duration=-1, show_progress=True)
    page.controller.parse_survey(url)
    log_action(
        "UI",
        "parse_survey",
        "url_edit",
        "reverse_fill",
        result="started",
        payload={"provider": detect_survey_provider(url)},
    )


def on_url_text_changed(page: ReverseFillPage, text: str) -> None:
    page.surveyUrlChanged.emit(str(text or ""))
    page._refresh_preview()


def on_survey_parsed(page: ReverseFillPage, info: list, title: str) -> None:
    if not page._parse_requested_from_reverse_fill:
        return
    page._parse_requested_from_reverse_fill = False
    replace_feedback_progress_infobar(page)
    parsed_info = ensure_survey_question_metas(info or [])
    unsupported_count = sum(1 for item in parsed_info if bool(item.unsupported))
    page._survey_title = str(title or "").strip()
    page._parsed_url = page.url_edit.text().strip()
    snapshot_getter = getattr(page.controller, "get_survey_snapshot", None)
    raw_snap = snapshot_getter() if callable(snapshot_getter) else {}
    snap = raw_snap if isinstance(raw_snap, dict) else {}
    page._survey_provider = normalize_survey_provider(
        snap.get("survey_provider")
        or getattr(page.controller, "survey_provider", "")
        or detect_survey_provider(page._parsed_url, default=""),
        default=page._survey_provider or "",
    )
    page._refresh_preview()
    if page._survey_provider == SURVEY_PROVIDER_WJX and hasattr(page, "open_workspace_step"):
        page.open_workspace_step()
    if unsupported_count > 0:
        page._toast(
            f"问卷已解析，发现 {unsupported_count} 道反填不能直接覆盖的题型",
            "warning",
            duration=3600,
        )
    else:
        page._toast("问卷已解析，请选择 Excel 文件开始校验", "success", duration=2400)


def on_survey_parse_failed(page: ReverseFillPage, error_msg: str) -> None:
    if not page._parse_requested_from_reverse_fill:
        return
    page._parse_requested_from_reverse_fill = False
    replace_feedback_progress_infobar(page)
    text = str(error_msg or "").strip() or "请确认链接有效且网络正常"
    for keyword, msg in (
        ("问卷已停止", "问卷已停止，无法作答"),
        ("停止状态", "问卷已停止，无法作答"),
        ("企业标准版", "问卷发布者企业标准版未购买或已到期，暂时不能填写"),
        ("问卷已暂停", "问卷已暂停，需要前往问卷星后台重新发布"),
        ("暂未开放", text),
    ):
        if keyword in text:
            page._toast(msg, "warning", duration=2200)
            return
    page._toast(f"解析失败：{text}", "error", duration=3200)


def open_wizard(page: ReverseFillPage) -> None:
    if not callable(page._open_wizard_handler):
        page._toast("请先完成问卷解析后再打开配置向导", "warning")
        return
    issue_nums = [int(num) for num in page._issue_question_nums if int(num) > 0]
    if not issue_nums:
        page._toast("当前没有需要处理的异常题目", "warning")
        return
    try:
        page._open_wizard_handler(issue_nums)
    except Exception as exc:
        logging.info("打开配置向导失败", exc_info=True)
        page._toast(f"打开配置向导失败：{exc}", "error")
