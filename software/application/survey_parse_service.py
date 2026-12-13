from __future__ import annotations

import concurrent.futures
import logging
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from typing import Any

from surveycore.core.questions.config import QuestionEntry, build_default_question_entries
from surveycore.providers.contracts import SurveyDefinition
from surveycore.providers.errors import SurveyNotOpenError, SurveyProviderStatusError

from software.application.events import ApplicationEvent, dispatch_once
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

    def _invalidate_parse(self) -> None:
        self._generation += 1
        if self._parse_future is not None:
            self._parse_future.cancel()
            self._parse_future = None

    def close(self) -> None:
        self._closed = True
        self._invalidate_parse()

    def parse_survey(self, url: str) -> None:
        if self._closed:
            return
        self._invalidate_parse()
        generation = self._generation
        url = normalize_survey_parse_url(url)
        if not url or not is_supported_survey_url(url):
            self._state_store.reset_survey(
                url=url, phase="error", error_code="url_unsupported" if url else "url_required"
            )
            return
        entries = self._state_store.get_survey_snapshot().get("question_entries") or []
        self._state_store.reset_survey(url=url, phase="parsing")
        try:
            future = self._async_engine_client.parse_survey(url)
        except Exception as exc:
            self._failure(url, str(exc))
            return
        self._parse_future = future

        def done(result: concurrent.futures.Future[ProviderParseResult]) -> None:
            if not self._closed and generation == self._generation:
                dispatch_once(
                    self._dispatch_async, partial(self._finish, generation, url, entries, result)
                )

        future.add_done_callback(done)

    def _finish(
        self,
        generation: int,
        url: str,
        entries: list[QuestionEntry],
        future: concurrent.futures.Future[ProviderParseResult],
    ) -> None:
        if self._closed or generation != self._generation:
            return
        self._parse_future = None
        provider = ""
        try:
            result = future.result()
            provider = (result.failure.provider if result.failure else "") or result.provider
            if result.failure is not None:
                result.failure.record("解析")
                raise result.failure.exception
            if result.definition is None:
                raise RuntimeError("Provider 返回了空的解析结果")
            self._success(url, entries, result.definition)
        except SurveyNotOpenError as exc:
            if provider == SURVEY_PROVIDER_WJX:
                self._scheduled(url, exc, provider)
            else:
                self._failure(url, str(exc), "survey_unavailable", provider)
        except SurveyProviderStatusError as exc:
            self._failure(url, str(exc), "survey_unavailable", provider)
        except Exception as exc:
            logging.exception("解析问卷流程失败")
            self._failure(url, str(exc))

    def _failure(
        self, url: str, message: str, error_code: str = "parse_failed", provider: str = ""
    ) -> None:
        patch: dict[str, Any] = {
            "phase": "error",
            "url": url,
            "parse_error": message,
            "error_code": error_code,
        }
        if provider:
            patch["survey_provider"] = provider
        self._state_store.apply_survey_patch(patch)
        if provider:
            self._state_store.update_runtime_settings(survey_provider=provider)

    def _success(
        self,
        normalized_url: str,
        current_entries: list[QuestionEntry],
        definition: SurveyDefinition,
    ) -> None:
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

    def _scheduled(self, normalized_url: str, exc: SurveyNotOpenError, provider: str) -> None:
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

    def hydrate_from_config(self, cfg: RuntimeConfig) -> None:
        self._invalidate_parse()
        self._state_store.hydrate_from_config(cfg)

    def replace_question_entries(self, entries: Any, *, questions_info: Any = None) -> None:
        self._state_store.replace_question_entries(entries, questions_info=questions_info)


__all__ = ["SurveyParseService"]
