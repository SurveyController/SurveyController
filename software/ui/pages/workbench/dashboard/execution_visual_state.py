from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from software.ui.controller.presentation import RuntimeViewDict


_PAUSED_KEYWORDS = ("重试", "切换", "暂停", "智能验证", "设备限制", "冷却", "未知")
_ERROR_KEYWORDS = ("代理连接失败", "网络请求失败", "执行失败")
_TERMINAL_ERROR_CATEGORIES = frozenset(
    {
        "run_preparation_failed",
        "engine_start_failed",
        "engine_failed",
        "dispatch_failed",
        "scheduled_submit_failed",
    }
)


def _format_session_name(thread_name: str, display_name: str = "") -> str:
    explicit = str(display_name or "").strip()
    if explicit:
        return explicit
    raw = str(thread_name or "").strip()
    if raw.startswith("Slot-"):
        suffix = raw[5:].strip()
        if suffix:
            return f"会话 {suffix}"
    return raw or "会话"


def _resolve_step_percent(step_current: int, step_total: int) -> int:
    total = max(0, int(step_total or 0))
    current = max(0, int(step_current or 0))
    if total <= 0:
        return 0
    return int(min(100, (min(current, total) / float(total)) * 100))


@lru_cache(maxsize=256)
def _resolve_session_visual_mode_cached(
    status_text: str,
    progress_kind: str,
    item_running: bool,
    has_steps: bool,
    global_paused: bool,
) -> str:
    text = status_text.strip()
    kind = progress_kind.strip().lower()
    if (
        kind == "failed"
        or text in _ERROR_KEYWORDS
        or ("失败" in text and "重试" not in text and "0 次" not in text)
    ):
        return "error"
    if (
        (global_paused and item_running)
        or kind == "unknown"
        or any(kw in text for kw in _PAUSED_KEYWORDS)
    ):
        return "paused"
    if item_running and (
        kind in {"preparing", "submitting"}
        or (not kind and not has_steps and text not in {"", "等待中", "已完成", "构造答案"})
    ):
        return "loading"
    return "percent"


def _resolve_session_visual_mode(
    *,
    status_text: str,
    progress_kind: str,
    item_running: bool,
    step_total: int,
    global_paused: bool,
) -> str:
    return _resolve_session_visual_mode_cached(
        status_text if type(status_text) is str else str(status_text or ""),
        progress_kind if type(progress_kind) is str else str(progress_kind or ""),
        bool(item_running),
        step_total > 0,
        bool(global_paused),
    )


def _resolve_hero_status_text(data: RuntimeViewDict, current: int, target: int) -> str:
    phase_code = str(data.get("phase_code") or data.get("phase") or "")
    running = bool(data.get("running"))
    paused = bool(data.get("paused"))
    stopping = bool(data.get("stopping"))
    initializing = bool((data.get("initialization") or {}).get("active")) or (
        phase_code == "initializing"
    )
    terminal = data.get("terminal_stop") or {}
    terminal_category = str(terminal.get("category") or "")

    scheduled = data.get("scheduled") or {}
    if scheduled.get("active") or phase_code == "scheduled_waiting":
        return str(scheduled.get("status_text") or "定时预约等待中")
    if initializing:
        return "正在初始化"
    if phase_code == "failed" or terminal_category in _TERMINAL_ERROR_CATEGORIES:
        return str(terminal.get("message") or "执行异常")
    if stopping or phase_code == "stopping":
        return "正在停止"
    if paused or phase_code == "paused":
        return "已暂停"
    if running:
        return "执行中"
    if terminal_category == "user_stopped":
        return "已停止"
    if target > 0 and current >= target:
        return "已完成"
    if phase_code == "finished":
        return "已完成"
    return "等待开始"
