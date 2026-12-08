from __future__ import annotations

import copy
from typing import Any

from PySide6.QtCore import QObject, Signal
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta, ensure_survey_question_metas

from software.core.config.codec import (
    _clone_plain,
    build_runtime_config_snapshot,
    clone_question_entries,
    clone_questions_info,
)
from software.core.config.schema import RuntimeConfig
from software.core.config.user_agents import WECHAT_ONLY_USER_AGENT_RATIOS
from software.providers.common import detect_survey_provider, normalize_survey_parse_url
from software.ui.pages.workbench.question_editor.utils import (
    build_entry_info_list,
    migrate_question_ids,
)

_COLLECTION_FIELDS = frozenset(
    {
        "question_entries",
        "questions_info",
        "answer_rules",
        "scheduled_prefill_rules",
        "dimension_groups",
        "random_ua_ratios",
        "weixin_random_ua_ratios",
    }
)
_ALL_CONFIG_FIELDS = frozenset(RuntimeConfig.__dataclass_fields__)


class WorkbenchState(QObject):
    configChanged = Signal(object, object)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._config = RuntimeConfig()
        self._entry_questions_info: list[SurveyQuestionMeta] = []

    @property
    def entries(self) -> list[QuestionEntry]:
        return self.get_entries()

    @property
    def questions_info(self) -> list[SurveyQuestionMeta]:
        return clone_questions_info(
            self._config.questions_info or [],
            default_provider=self._config.survey_provider or "wjx",
        )

    @property
    def entry_questions_info(self) -> list[SurveyQuestionMeta]:
        return clone_questions_info(
            self._entry_questions_info,
            default_provider=self._config.survey_provider or "wjx",
        )

    @property
    def survey_title(self) -> str:
        return str(self._config.survey_title or "")

    @property
    def survey_provider(self) -> str:
        return str(self._config.survey_provider or "wjx")

    @property
    def weixin_only(self) -> bool:
        return self._config.weixin_only

    @property
    def proxy_source(self) -> str:
        return self._config.proxy_source

    def snapshot(self) -> RuntimeConfig:
        return build_runtime_config_snapshot(self._config)

    def apply_config(self, config: RuntimeConfig) -> None:
        self._config = build_runtime_config_snapshot(config)
        self._config.url = normalize_survey_parse_url(self._config.url)
        self._prepare_entries()
        self.configChanged.emit(self.snapshot(), _ALL_CONFIG_FIELDS)

    def update_settings(self, **changes: Any) -> None:
        if not changes:
            return
        changed_fields: set[str] = set()
        for field_name, value in changes.items():
            if getattr(self._config, field_name) != value:
                changed_fields.add(field_name)
        if not changed_fields:
            return
        updated = copy.copy(self._config)
        for field_name in changed_fields:
            value = changes[field_name]
            if field_name == "question_entries":
                setattr(updated, field_name, clone_question_entries(value))
            elif field_name == "questions_info":
                setattr(
                    updated,
                    field_name,
                    clone_questions_info(
                        value,
                        default_provider=str(
                            changes.get("survey_provider", self._config.survey_provider) or "wjx"
                        ),
                    ),
                )
            elif field_name in _COLLECTION_FIELDS:
                setattr(updated, field_name, _clone_plain(value))
            else:
                setattr(updated, field_name, value)
        self._config = updated
        frozen_changed = frozenset(changed_fields)
        if frozen_changed & {"question_entries", "questions_info"}:
            self._prepare_entries()
        emitted = (
            self.snapshot() if (frozen_changed & _COLLECTION_FIELDS) else copy.copy(self._config)
        )
        self.configChanged.emit(emitted, frozen_changed)

    def set_url(self, url: str) -> None:
        text = url.strip()
        if text == self._config.url:
            return
        self.update_settings(
            url=text,
            survey_provider=detect_survey_provider(text, default=""),
            allow_weixin=None,
            weixin_random_ua_enabled=True,
            weixin_random_ua_ratios=WECHAT_ONLY_USER_AGENT_RATIOS,
        )

    def set_questions(self, info: list[SurveyQuestionMeta], entries: list[QuestionEntry]) -> None:
        self.set_entries(entries, info)

    def set_entries(
        self, entries: list[QuestionEntry], info: list[SurveyQuestionMeta] | None = None
    ) -> None:
        self._config.question_entries = clone_question_entries(entries)
        if info is not None:
            self._config.questions_info = clone_questions_info(
                ensure_survey_question_metas(info),
                default_provider=self._config.survey_provider or "wjx",
            )
        self._prepare_entries()
        self.configChanged.emit(
            self.snapshot(),
            frozenset({"question_entries", "questions_info"}),
        )

    def _prepare_entries(self) -> None:
        entries = self._config.question_entries
        questions = self._config.questions_info or []
        migrate_question_ids(entries, questions)
        self._entry_questions_info = build_entry_info_list(entries, questions)
        for entry, question in zip(entries, self._entry_questions_info, strict=False):
            if not entry.question_title:
                entry.question_title = str(question.title or "").strip()

    def get_entries(self) -> list[QuestionEntry]:
        return clone_question_entries(self._config.question_entries)

    def has_question_entries(self) -> bool:
        return bool(self._config.question_entries)
