from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from surveycore.providers.contracts import ensure_survey_question_metas

from software.logging.action_logger import log_action
from software.logging.log_utils import log_suppressed_exception
from software.providers.common import (
    SURVEY_PROVIDER_CREDAMO,
    SURVEY_PROVIDER_QQ,
    detect_survey_provider,
    is_supported_survey_url,
    is_wjx_survey_url,
)

if TYPE_CHECKING:
    from qfluentwidgets import LineEdit

    from software.ui.controller.run_controller import RunController
    from software.ui.helpers.message_bar import InfoBar


_QQ_LOGIN_REQUIRED_MESSAGE = "作答该问卷需要登录，请自行在后台开放访问权限"


class DashboardSurveyParseMixin:
    if TYPE_CHECKING:
        controller: RunController
        url_edit: LineEdit
        _open_wizard_after_parse: bool
        _progress_infobar: InfoBar | None

        def _toast(
            self, text: str, level: str = "info", duration: int = 2000, show_progress: bool = False
        ) -> InfoBar | None: ...

    def _close_progress_infobar(self, caller: str) -> None:
        if self._progress_infobar:
            try:
                self._progress_infobar.close()
            except Exception as exc:
                log_suppressed_exception(
                    f"{caller}: self._progress_infobar.close()", exc, level=logging.WARNING
                )
            self._progress_infobar = None

    def _on_parse_clicked(self):
        url = self.url_edit.text().strip()
        block_reason: tuple[str, str, str] | None = None
        if not url:
            block_reason = ("empty_url", "请粘贴问卷链接", "warning")
        elif not is_supported_survey_url(url):
            block_reason = (
                "unsupported_platform",
                "仅支持问卷星、腾讯问卷与 Credamo 见数链接",
                "error",
            )
        elif not (
            detect_survey_provider(url) in {SURVEY_PROVIDER_QQ, SURVEY_PROVIDER_CREDAMO}
            or is_wjx_survey_url(url)
        ):
            block_reason = ("invalid_survey_url", "链接不是可解析的公开问卷", "error")

        if block_reason is not None:
            reason, message, level = block_reason
            log_action(
                "UI",
                "parse_survey",
                "parse_btn",
                "dashboard",
                result="blocked",
                level=logging.WARNING,
                payload={"reason": reason},
            )
            self._toast(message, level)
            return

        self._toast("正在解析问卷...", "info", duration=-1, show_progress=True)
        self._open_wizard_after_parse = True
        self.controller.parse_survey(url)
        log_action(
            "UI",
            "parse_survey",
            "parse_btn",
            "dashboard",
            result="started",
            payload={"provider": detect_survey_provider(url)},
        )

    def _on_survey_parsed(self, info: list, title: str):
        _ = title
        self._close_progress_infobar("_on_survey_parsed")
        count = len(info) if info else 0
        unsupported = sum(
            1 for item in ensure_survey_question_metas(info or []) if bool(item.unsupported)
        )
        if unsupported > 0:
            log_action(
                "UI",
                "parse_survey",
                "parse_btn",
                "dashboard",
                result="unsupported",
                level=logging.WARNING,
                payload={"question_count": count, "unsupported_count": unsupported},
            )
            return
        log_action(
            "UI",
            "parse_survey",
            "parse_btn",
            "dashboard",
            result="success",
            payload={"question_count": count},
        )

    def _on_survey_parse_failed(self, error_msg: str, *, unavailable: bool = False):
        self._close_progress_infobar("_on_survey_parse_failed")
        text = str(error_msg or "").strip()
        if unavailable or text == _QQ_LOGIN_REQUIRED_MESSAGE:
            self._toast(text, "warning", duration=2200)
        else:
            self._toast(f"解析失败：{text or '请确认链接有效且网络正常'}", "error", duration=3000)
        self._open_wizard_after_parse = False
