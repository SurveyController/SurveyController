from __future__ import annotations

import concurrent.futures
import logging
from dataclasses import replace
from typing import Any, Callable

from surveycore.core.questions.config import build_default_question_entries
from surveycore.providers.contracts import SurveyDefinition
from surveycore.providers.errors import SurveyNotOpenError, SurveyProviderStatusError

from software.application.events import ApplicationEvent
from software.application.ports import RuntimeEnginePort
from software.application.run_state_store import RunStateStore
from software.core.config.schema import RuntimeConfig
from software.providers.common import (
    SURVEY_PROVIDER_WJX,
    is_supported_survey_url,
    normalize_survey_parse_url,
)
from software.providers.contracts import ProviderParseResult


class SurveyParseService:
    def __init__(
        self,
        *,
        async_engine_client: RuntimeEnginePort,
        state_store: RunStateStore,
        emit_event: Callable[[ApplicationEvent], Any],
        dispatch_async: Callable[[Callable[[], Any]], None],
    ) -> None:
        self._async_engine_client = async_engine_client
        self._state_store = state_store
        self._emit_event = emit_event
        self._dispatch_async = dispatch_async
        self._generation = 0
        self._closed = False
        self._parse_future: concurrent.futures.Future[ProviderParseResult] | None = None

    def close(self) -> None:
        self._closed = True
        self._generation += 1
        if self._parse_future is not None:
            self._parse_future.cancel()

    def parse_survey(self, url: str) -> None:
        if self._closed:
            return
        self._generation += 1
        generation = self._generation
        normalized_url = normalize_survey_parse_url(url)
        if not normalized_url:
            self._state_store.apply_survey_patch(
                {
                    "phase": "error",
                    "url": "",
                    "allow_weixin": None,
                    "parse_error": "",
                    "error_code": "url_required",
                }
            )
            return
        if not is_supported_survey_url(normalized_url):
            logging.warning("收到不支持的问卷链接：%r", normalized_url)
            self._state_store.apply_survey_patch(
                {
                    "phase": "error",
                    "url": normalized_url,
                    "allow_weixin": None,
                    "parse_error": "",
                    "error_code": "url_unsupported",
                }
            )
            return

        current_entries = self._state_store.get_survey_snapshot().get("question_entries") or []
        self._state_store.apply_survey_patch(
            {
                "phase": "parsing",
                "url": normalized_url,
                "survey_title": "",
                "allow_weixin": None,
                "questions_info": [],
                "question_entries": [],
                "parse_error": "",
                "error_code": "",
                "scheduled_opens_at": "",
                "scheduled_server_offset_seconds": 0.0,
            }
        )

        def _apply_parse_success(definition: SurveyDefinition) -> None:
            if self._closed or generation != self._generation:
                return
            info = [q for q in definition.questions if not q.is_description]
            title = definition.title
            provider = definition.provider
            entries = build_default_question_entries(
                info,
                survey_url=normalized_url,
                existing_entries=current_entries,
            )
            multilevel_nums = {
                int(question.num or 0)
                for question in info
                if question.provider_type == "multilevel_dropdown"
            }
            entries = [
                replace(entry, question_type="multilevel_dropdown")
                if int(entry.question_num or 0) in multilevel_nums
                else entry
                for entry in entries
            ]
            self._state_store.apply_survey_patch(
                {
                    "phase": "ready",
                    "url": normalized_url,
                    "survey_provider": provider,
                    "allow_weixin": definition.allow_weixin,
                    "survey_title": title or "",
                    "questions_info": list(info or []),
                    "question_entries": list(entries or []),
                    "parse_error": "",
                    "error_code": "",
                    "scheduled_opens_at": "",
                    "scheduled_server_offset_seconds": 0.0,
                }
            )
            self._state_store.update_runtime_settings(
                emit=True,
                survey_provider=provider,
            )

        def _apply_parse_failure(
            message: str,
            *,
            error_code: str = "parse_failed",
            provider: str = "",
        ) -> None:
            if self._closed or generation != self._generation:
                return
            patch: dict[str, Any] = {
                "phase": "error",
                "url": normalized_url,
                "allow_weixin": None,
                "survey_title": "",
                "questions_info": [],
                "question_entries": [],
                "parse_error": str(message or ""),
                "error_code": error_code,
                "scheduled_opens_at": "",
                "scheduled_server_offset_seconds": 0.0,
            }
            if provider:
                patch["survey_provider"] = provider
            self._state_store.apply_survey_patch(patch)
            if provider:
                self._state_store.update_runtime_settings(
                    emit=True,
                    survey_provider=provider,
                )

        def _apply_parse_scheduled(exc: SurveyNotOpenError, *, provider: str) -> None:
            if self._closed or generation != self._generation:
                return
            opens_at = getattr(exc, "opens_at", None)
            opens_at_iso = opens_at.isoformat() if opens_at is not None else ""
            server_offset = float(getattr(exc, "server_time_offset_seconds", 0.0) or 0.0)
            title = str(getattr(exc, "survey_title", "") or "")
            raw_allow_weixin = getattr(exc, "allow_weixin", None)
            allow_weixin = True if raw_allow_weixin is None else bool(raw_allow_weixin)
            self._state_store.apply_survey_patch(
                {
                    "phase": "scheduled",
                    "url": normalized_url,
                    "survey_provider": provider,
                    "allow_weixin": allow_weixin,
                    "survey_title": title,
                    "questions_info": [],
                    "question_entries": [],
                    "parse_error": str(exc),
                    "error_code": "survey_not_open",
                    "scheduled_opens_at": opens_at_iso,
                    "scheduled_server_offset_seconds": server_offset,
                }
            )
            self._state_store.update_runtime_settings(
                emit=True,
                survey_provider=provider,
            )

        def _on_done(done_future: concurrent.futures.Future[ProviderParseResult]) -> None:
            if self._closed or generation != self._generation:
                return
            callback: Callable[[], None]
            result_provider = ""
            try:
                result = done_future.result()
                result_provider = str(
                    (result.failure.provider if result.failure is not None else "")
                    or result.provider
                    or ""
                ).strip()
                if result.failure is not None:
                    result.failure.record("解析")
                    raise result.failure.exception
                if result.definition is None:
                    raise RuntimeError("Provider 返回了空的解析结果")
                definition = result.definition
            except SurveyNotOpenError as exc:
                if result_provider == SURVEY_PROVIDER_WJX:
                    logging.info(
                        "检测到问卷星未到开放时间，进入定时预填流程，url=%r：%s",
                        normalized_url,
                        exc,
                    )
                    callback = lambda error=exc, provider=result_provider: _apply_parse_scheduled(
                        error,
                        provider=provider,
                    )
                else:
                    logging.info(
                        "检测到非问卷星平台(%s)未到开放时间，跳过定时预填流程，url=%r：%s",
                        result_provider or "unknown",
                        normalized_url,
                        exc,
                    )
                    callback = lambda message=str(exc), provider=result_provider: (
                        _apply_parse_failure(
                            message,
                            error_code="survey_unavailable",
                            provider=provider,
                        )
                    )
            except SurveyProviderStatusError as exc:
                logging.info("解析问卷被业务状态拦截，url=%r：%s", normalized_url, exc)
                callback = lambda message=str(exc), provider=result_provider: _apply_parse_failure(
                    message,
                    error_code="survey_unavailable",
                    provider=provider,
                )
            except Exception as exc:
                logging.exception("解析问卷流程失败，url=%r", normalized_url)
                callback = lambda message=str(exc): _apply_parse_failure(message)
            else:

                def apply_success() -> None:
                    try:
                        _apply_parse_success(definition)
                    except Exception as exc:
                        logging.exception("构建问卷编辑草稿失败")
                        _apply_parse_failure(str(exc))

                callback = apply_success
            try:
                self._dispatch_async(callback)
            except Exception:
                logging.warning("派发问卷解析结果失败", exc_info=True)
                callback()

        try:
            future = self._async_engine_client.parse_survey(normalized_url)
        except Exception as exc:
            _apply_parse_failure(str(exc))
            return
        self._parse_future = future
        future.add_done_callback(_on_done)

    def hydrate_from_config(self, cfg: RuntimeConfig) -> None:
        self._generation += 1
        if self._parse_future is not None:
            self._parse_future.cancel()
            self._parse_future = None
        self._state_store.hydrate_from_config(cfg)

    def replace_question_entries(self, entries: Any, *, questions_info: Any = None) -> None:
        self._state_store.replace_question_entries(entries, questions_info=questions_info)


__all__ = ["SurveyParseService"]
