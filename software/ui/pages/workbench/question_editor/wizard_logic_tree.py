from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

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


def _safe_int(value: str | int | float | None, default: int = 0) -> int:
    try:
        return int(value or 0)
    except Exception:
        return default


def _format_question_ref(question_num: int) -> str:
    return f"第{question_num}题" if question_num > 0 else "后续题目"


def _format_question_refs(question_nums: list[int]) -> str:
    normalized = sorted({v for raw in question_nums if (v := _safe_int(raw)) > 0})
    if not normalized:
        return "无"
    labels = [_format_question_ref(v) for v in normalized]
    return "、".join(labels) if len(labels) <= 4 else f"{'、'.join(labels[:4])} 等{len(labels)}题"


def _format_option_text(
    info: SurveyQuestionMeta, option_indices: Sequence[int | str | None]
) -> str:
    option_texts = list(info.option_texts or [])
    labels: list[str] = []
    seen: set[int] = set()
    for raw in option_indices:
        if raw is None:
            continue
        try:
            idx = int(raw)
        except Exception:
            continue
        if idx < 0 or idx in seen:
            continue
        seen.add(idx)
        text = str(option_texts[idx] or "").strip() if idx < len(option_texts) else ""
        labels.append(f"“{_shorten_text(text, 16)}”" if text else f"第{idx + 1}项")
    if not labels:
        return "指定选项"
    return "、".join(labels) if len(labels) <= 3 else f"{'、'.join(labels[:3])} 等{len(labels)}项"


def _format_jump_condition(info: SurveyQuestionMeta, rule: dict[str, str | int | None]) -> str:
    mode = rule.get("condition_mode")
    if mode in ("text_equals", "text_not_equals"):
        cmp = "等于" if mode == "text_equals" else "不等于"
        return f"答案{cmp}“{_shorten_text(str(rule['condition_value']), 16)}”"
    if mode == "not_selected":
        return f"未选中{_format_option_text(info, [rule.get('option_index')])}"
    if rule.get("option_index") == -1:
        return "无条件"
    return f"选中{_format_option_text(info, [rule.get('option_index')])}"


def _jump_destination(target_num: int, *, ends_flow: bool, rejects_flow: bool) -> str:
    if rejects_flow:
        return "拒收"
    return "结束" if ends_flow else _format_question_ref(target_num)


def build_logic_tree_state(
    info_inputs: Sequence[SurveyQuestionMeta | dict[str, object]],
) -> LogicTreeState:
    info_list = [
        item
        if isinstance(item, SurveyQuestionMeta)
        else ensure_survey_question_meta(item or {}, index=i)
        for i, item in enumerate(info_inputs or [], start=1)
    ]
    state = LogicTreeState(
        has_unknown_logic=any(
            info.logic_parse_status in {LOGIC_PARSE_STATUS_INCOMPLETE, LOGIC_PARSE_STATUS_UNKNOWN}
            for info in info_list
        )
    )
    qnum_map: dict[int, int] = {}
    display_numbers: dict[int, int] = {}
    for index, info in enumerate(info_list):
        if (qnum := _safe_int(info.num)) > 0 and qnum not in qnum_map:
            qnum_map[qnum] = index
            display_numbers[qnum] = resolve_config_question_num(info, qnum) or qnum
        state.page_map.setdefault(max(1, int(info.page or 1)), []).append(index)

    fallback_meta = ensure_survey_question_meta({})
    display_inbound: dict[int, list[str]] = {}
    jump_inbound: dict[int, list[str]] = {}
    max_qnum = max((_safe_int(info.num) for info in info_list), default=0)

    for idx, info in enumerate(info_list):
        if isinstance(info.display_conditions, list):
            segs: list[str] = []
            for cond in info.display_conditions:
                if not isinstance(cond, dict):
                    continue
                src_num = _safe_int(cond.get("condition_question_num"))
                if src_num <= 0:
                    continue
                src_idx = qnum_map.get(src_num)
                src_info = info_list[src_idx] if src_idx is not None else fallback_meta
                opt_text = _format_option_text(
                    src_info, list(cond.get("condition_option_indices") or [])
                )
                sel = "未选中" if cond.get("condition_mode") == "not_selected" else "选中"
                source_ref = _format_question_ref(display_numbers.get(src_num, src_num))
                segs.append(f"{source_ref}{sel}{opt_text}")
            if segs:
                display_inbound[idx] = segs

        rels: list[LogicRelation] = []
        for target in list(info.controls_display_targets or []):
            if (
                not isinstance(target, dict)
                or (t_num := _safe_int(target.get("target_question_num"))) <= 0
            ):
                continue
            opt_text = _format_option_text(info, list(target.get("condition_option_indices") or []))
            sel = "未选中" if target.get("condition_mode") == "not_selected" else "选中"
            t_idx = qnum_map.get(t_num)
            target_ref = _format_question_ref(display_numbers.get(t_num, t_num))
            rels.append(
                LogicRelation(
                    kind="display",
                    source_index=idx,
                    label=f"{sel}{opt_text} -> 显示{target_ref}",
                    target_question_num=t_num,
                    target_index=t_idx,
                    selectable=t_idx is not None,
                )
            )
        for rule in list(info.jump_rules or []):
            if not isinstance(rule, dict) or (t_num := _safe_int(rule.get("jumpto"))) <= 0:
                continue
            cond_text = _format_jump_condition(info, rule)
            rejects = rule.get("rejects_survey") is True
            ends = rejects or rule.get("terminates_survey") is True or t_num > max_qnum
            t_idx = qnum_map.get(t_num)
            destination = _jump_destination(
                display_numbers.get(t_num, t_num), ends_flow=ends, rejects_flow=rejects
            )
            rels.append(
                LogicRelation(
                    kind="jump",
                    source_index=idx,
                    label=f"{cond_text} -> {destination}",
                    target_question_num=t_num,
                    target_index=t_idx,
                    selectable=(t_idx is not None and not ends),
                    ends_flow=ends,
                    rejects_flow=rejects,
                )
            )
            if not ends and t_idx is not None:
                jump_inbound.setdefault(t_idx, []).append(
                    f"{_format_question_ref(display_numbers[info.num])}{cond_text}后跳到本题"
                )
        if rels:
            state.relations[idx] = rels

    for index, info in enumerate(info_list):
        inbound = list(display_inbound.get(index) or []) + list(jump_inbound.get(index) or [])
        state.inbound_summary[index] = "；".join(inbound) if inbound else "始终显示"

        rels = list(state.relations.get(index) or [])
        display_targets = [
            display_numbers.get(r.target_question_num, r.target_question_num)
            for r in rels
            if r.kind == "display" and r.target_question_num
        ]
        jump_labels = [
            _jump_destination(
                display_numbers.get(r.target_question_num, r.target_question_num),
                ends_flow=r.ends_flow,
                rejects_flow=r.rejects_flow,
            )
            for r in rels
            if r.kind == "jump" and r.target_question_num
        ]
        outbound = []
        if display_targets:
            outbound.append(f"显示 {_format_question_refs(display_targets)}")
        if jump_labels:
            outbound.append(f"跳转 {'、'.join(jump_labels)}")
        state.outbound_summary[index] = "；".join(outbound) if outbound else "无"

        chunks = [
            str(resolve_config_question_num(info, index + 1) or index + 1),
            str(info.title or "").strip(),
            str(info.description or "").strip(),
            *[str(t or "").strip() for t in list(info.option_texts or [])],
            *[str(t or "").strip() for t in list(info.row_texts or [])],
            state.inbound_summary[index],
            state.outbound_summary[index],
        ]
        state.search_text[index] = " ".join(c for c in chunks if c).lower()
    return state
