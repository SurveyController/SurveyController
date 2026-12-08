from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from surveycore.providers.contracts import (
    LOGIC_PARSE_STATUS_INCOMPLETE,
    LOGIC_PARSE_STATUS_UNKNOWN,
    SurveyQuestionMeta,
    ensure_survey_question_meta,
)

from .utils import _shorten_text, resolve_config_question_num


@dataclass(frozen=True)
class LogicRelation:
    kind: str
    source_index: int
    label: str
    target_question_num: int | None
    target_index: int | None
    selectable: bool
    ends_flow: bool = False
    rejects_flow: bool = False


@dataclass
class LogicTreeState:
    has_unknown_logic: bool
    page_map: dict[int, list[int]] = field(default_factory=dict)
    inbound_summary: dict[int, str] = field(default_factory=dict)
    outbound_summary: dict[int, str] = field(default_factory=dict)
    search_text: dict[int, str] = field(default_factory=dict)
    relations: dict[int, list[LogicRelation]] = field(default_factory=dict)


def _normalize_info_list(
    info_list: Sequence[SurveyQuestionMeta | dict[str, Any]],
) -> list[SurveyQuestionMeta]:
    normalized: list[SurveyQuestionMeta] = []
    for index, item in enumerate(info_list or [], start=1):
        if isinstance(item, SurveyQuestionMeta):
            normalized.append(item)
        else:
            normalized.append(ensure_survey_question_meta(item or {}, index=index))
    return normalized


def _question_num_map(info_list: Sequence[SurveyQuestionMeta]) -> dict[int, int]:
    mapping: dict[int, int] = {}
    for index, info in enumerate(info_list):
        try:
            question_num = int(info.num or 0)
        except Exception:
            question_num = 0
        if question_num > 0 and question_num not in mapping:
            mapping[question_num] = index
    return mapping


def _format_question_ref(question_num: int) -> str:
    return f"第{question_num}题" if question_num > 0 else "后续题目"


def _format_question_refs(question_nums: list[int]) -> str:
    normalized: list[int] = []
    seen = set()
    for raw in question_nums:
        try:
            value = int(raw)
        except Exception:
            continue
        if value <= 0 or value in seen:
            continue
        seen.add(value)
        normalized.append(value)
    if not normalized:
        return "无"
    normalized.sort()
    labels = [_format_question_ref(value) for value in normalized]
    if len(labels) <= 4:
        return "、".join(labels)
    return f"{'、'.join(labels[:4])} 等{len(labels)}题"


def _format_option_text(info: SurveyQuestionMeta, option_indices: Sequence[Any]) -> str:
    option_texts = list(info.option_texts or [])
    labels: list[str] = []
    seen = set()
    for raw in option_indices:
        try:
            option_index = int(raw)
        except Exception:
            continue
        if option_index < 0 or option_index in seen:
            continue
        seen.add(option_index)
        if option_index < len(option_texts):
            option_text = str(option_texts[option_index] or "").strip()
            if option_text:
                labels.append(f"“{_shorten_text(option_text, 16)}”")
                continue
        labels.append(f"第{option_index + 1}项")
    if not labels:
        return "指定选项"
    if len(labels) <= 3:
        return "、".join(labels)
    return f"{'、'.join(labels[:3])} 等{len(labels)}项"


def _build_display_inbound_segments(
    info_list: Sequence[SurveyQuestionMeta],
    question_num_map: dict[int, int],
) -> dict[int, list[str]]:
    segments: dict[int, list[str]] = {}
    fallback_meta = ensure_survey_question_meta({})
    for target_index, info in enumerate(info_list):
        conditions = info.display_conditions or []
        if not isinstance(conditions, list):
            continue
        current_segments: list[str] = []
        for condition in conditions:
            if not isinstance(condition, dict):
                continue
            try:
                source_question_num = int(condition.get("condition_question_num") or 0)
            except Exception:
                source_question_num = 0
            if source_question_num <= 0:
                continue
            source_index = question_num_map.get(source_question_num)
            source_info = info_list[source_index] if source_index is not None else fallback_meta
            option_text = _format_option_text(
                source_info,
                list(condition.get("condition_option_indices") or []),
            )
            selection = "未选中" if condition.get("condition_mode") == "not_selected" else "选中"
            current_segments.append(
                f"{_format_question_ref(source_question_num)}{selection}{option_text}"
            )
        if current_segments:
            segments[target_index] = current_segments
    return segments


def _format_jump_condition(info: SurveyQuestionMeta, rule: dict[str, Any]) -> str:
    mode = rule.get("condition_mode")
    if mode in ("text_equals", "text_not_equals"):
        comparison = "等于" if mode == "text_equals" else "不等于"
        return f"答案{comparison}“{_shorten_text(str(rule['condition_value']), 16)}”"
    if mode == "not_selected":
        return f"未选中{_format_option_text(info, [rule.get('option_index')])}"
    if rule.get("option_index") == -1:
        return "无条件"
    return f"选中{_format_option_text(info, [rule.get('option_index')])}"


def _build_jump_relations(
    info_list: Sequence[SurveyQuestionMeta],
    question_num_map: dict[int, int],
) -> tuple[dict[int, list[LogicRelation]], dict[int, list[str]]]:
    relations: dict[int, list[LogicRelation]] = {}
    inbound_segments: dict[int, list[str]] = {}
    max_question_num = max((int(info.num or 0) for info in info_list), default=0)
    for source_index, info in enumerate(info_list):
        current_relations: list[LogicRelation] = []
        for rule in list(info.jump_rules or []):
            if not isinstance(rule, dict):
                continue
            try:
                target_question_num = int(rule.get("jumpto") or 0)
            except Exception:
                target_question_num = 0
            if target_question_num <= 0:
                continue
            condition = _format_jump_condition(info, rule)
            rejects_flow = rule.get("rejects_survey") is True
            ends_flow = (
                rejects_flow
                or rule.get("terminates_survey") is True
                or target_question_num > max_question_num
            )
            destination = (
                "拒收"
                if rejects_flow
                else "结束"
                if ends_flow
                else _format_question_ref(target_question_num)
            )
            target_index = question_num_map.get(target_question_num)
            relation = LogicRelation(
                kind="jump",
                source_index=source_index,
                label=f"{condition} -> {destination}",
                target_question_num=target_question_num,
                target_index=target_index,
                selectable=(target_index is not None and not ends_flow),
                ends_flow=ends_flow,
                rejects_flow=rejects_flow,
            )
            current_relations.append(relation)
            if not ends_flow and target_index is not None:
                inbound_segments.setdefault(target_index, []).append(
                    f"{_format_question_ref(int(info.num or 0))}{condition}后跳到本题"
                )
        if current_relations:
            relations[source_index] = current_relations
    return relations, inbound_segments


def _build_display_relations(
    info_list: Sequence[SurveyQuestionMeta],
    question_num_map: dict[int, int],
) -> dict[int, list[LogicRelation]]:
    relations: dict[int, list[LogicRelation]] = {}
    for source_index, info in enumerate(info_list):
        items: list[LogicRelation] = []
        for target in list(info.controls_display_targets or []):
            if not isinstance(target, dict):
                continue
            try:
                target_question_num = int(target.get("target_question_num") or 0)
            except Exception:
                target_question_num = 0
            if target_question_num <= 0:
                continue
            option_text = _format_option_text(
                info,
                list(target.get("condition_option_indices") or []),
            )
            selection = "未选中" if target.get("condition_mode") == "not_selected" else "选中"
            target_index = question_num_map.get(target_question_num)
            items.append(
                LogicRelation(
                    kind="display",
                    source_index=source_index,
                    label=f"{selection}{option_text} -> 显示{_format_question_ref(target_question_num)}",
                    target_question_num=target_question_num,
                    target_index=target_index,
                    selectable=target_index is not None,
                    ends_flow=False,
                )
            )
        if items:
            relations[source_index] = items
    return relations


def _merge_relations(
    display_relations: dict[int, list[LogicRelation]],
    jump_relations: dict[int, list[LogicRelation]],
) -> dict[int, list[LogicRelation]]:
    merged: dict[int, list[LogicRelation]] = {}
    for source_index in set(display_relations) | set(jump_relations):
        merged[source_index] = list(display_relations.get(source_index) or []) + list(
            jump_relations.get(source_index) or []
        )
    return merged


def build_logic_tree_state(
    info_inputs: Sequence[SurveyQuestionMeta | dict[str, Any]],
) -> LogicTreeState:
    info_list = _normalize_info_list(info_inputs)
    state = LogicTreeState(
        has_unknown_logic=any(
            info.logic_parse_status in {LOGIC_PARSE_STATUS_INCOMPLETE, LOGIC_PARSE_STATUS_UNKNOWN}
            for info in info_list
        )
    )
    question_num_map = _question_num_map(info_list)

    for index, info in enumerate(info_list):
        state.page_map.setdefault(max(1, int(info.page or 1)), []).append(index)

    display_inbound = _build_display_inbound_segments(info_list, question_num_map)
    jump_relations, jump_inbound = _build_jump_relations(info_list, question_num_map)
    display_relations = _build_display_relations(info_list, question_num_map)
    state.relations = _merge_relations(display_relations, jump_relations)

    for index, info in enumerate(info_list):
        inbound_segments = list(display_inbound.get(index) or []) + list(
            jump_inbound.get(index) or []
        )
        state.inbound_summary[index] = (
            "；".join(inbound_segments) if inbound_segments else "始终显示"
        )

        outbound_segments: list[str] = []
        relation_items = list(state.relations.get(index) or [])
        display_targets: list[int] = []
        jump_labels: list[str] = []
        for relation in relation_items:
            if relation.kind == "display" and relation.target_question_num:
                display_targets.append(relation.target_question_num)
            elif relation.kind == "jump" and relation.target_question_num:
                jump_labels.append(
                    "拒收"
                    if relation.rejects_flow
                    else "结束"
                    if relation.ends_flow
                    else _format_question_ref(relation.target_question_num)
                )
        if display_targets:
            outbound_segments.append(f"显示 {_format_question_refs(display_targets)}")
        if jump_labels:
            outbound_segments.append(f"跳转 {'、'.join(jump_labels)}")
        state.outbound_summary[index] = "；".join(outbound_segments) if outbound_segments else "无"

        search_chunks = [
            str(resolve_config_question_num(info, index + 1) or index + 1),
            str(info.title or "").strip(),
            str(info.description or "").strip(),
            *[str(text or "").strip() for text in list(info.option_texts or [])],
            *[str(text or "").strip() for text in list(info.row_texts or [])],
            state.inbound_summary[index],
            state.outbound_summary[index],
        ]
        state.search_text[index] = " ".join(chunk for chunk in search_chunks if chunk).lower()
    return state
