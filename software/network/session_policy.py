import asyncio
import logging
from collections import deque
from collections.abc import Iterable

from surveycore.core.engine.stop_signal import StopSignalLike
from surveycore.core.user_agent import UserAgentProfile

from software.core.config.user_agents import select_user_agent_from_ratios
from software.core.task import ExecutionState, ProxyLease
from software.network.config import PROXY_MAX_PROXIES
from software.network.proxy import get_proxy_required_ttl_seconds, proxy_lease_has_sufficient_ttl
from software.network.proxy.api import ProxyApiFatalError, fetch_proxy_batch_async
from software.network.proxy.pool import coerce_proxy_lease, mask_proxy_for_log
from software.providers.contracts import SubmitProxyLease

_PROXY_WAIT_POLL_SECONDS = 0.3
_BAD_PROXY_COOLDOWN_SECONDS = 180.0


class SubmitProxyUnavailableError(RuntimeError):
    pass


def _ensure_proxy_pool_deque_locked(ctx: ExecutionState) -> deque[ProxyLease]:
    pool = ctx.app_config.proxy_ip_pool
    if not isinstance(pool, deque):
        pool = deque[ProxyLease](pool or [])
        ctx.app_config.proxy_ip_pool = pool
    return pool


def _get_proxy_fetch_async_lock(ctx: ExecutionState) -> asyncio.Lock:
    return ctx.proxy_fetch_async_lock


def is_proxy_fetch_in_progress(ctx: ExecutionState) -> bool:
    return ctx.proxy_fetch_async_lock.locked()


def release_proxy_fetch_lock(ctx: ExecutionState) -> None:
    if ctx.proxy_fetch_async_lock.locked():
        ctx.proxy_fetch_async_lock.release()


def _blocked_proxy_addresses_locked(ctx: ExecutionState) -> set[str]:
    return ctx.active_proxy_addresses_locked() | ctx.successful_proxy_addresses_locked()


def _resolve_proxy_fetch_max_batch_size(ctx: ExecutionState) -> int:
    worker_count = max(1, int(getattr(ctx.config, "num_threads", 1) or 1))
    return max(1, min(int(PROXY_MAX_PROXIES or worker_count), worker_count))


def _required_proxy_ttl_seconds(ctx: ExecutionState) -> int:
    return int(
        get_proxy_required_ttl_seconds(
            getattr(ctx.config, "answer_duration_range_seconds", (0, 0)),
            survey_provider=getattr(ctx.config, "survey_provider", ""),
        )
    )


def _mark_proxy_temporarily_bad(
    ctx: ExecutionState,
    proxy_address: str,
    *,
    cooldown_seconds: float = _BAD_PROXY_COOLDOWN_SECONDS,
) -> None:
    normalized = str(proxy_address or "").strip()
    if not normalized:
        return
    ctx.mark_proxy_in_cooldown(normalized, cooldown_seconds)
    _discard_unresponsive_proxy(ctx, normalized)
    logging.info(
        "代理已本地临时屏蔽 %.0fs：%s",
        float(cooldown_seconds or 0.0),
        mask_proxy_for_log(normalized),
    )


def _lease_usable_locked(
    ctx: ExecutionState,
    lease: ProxyLease | None,
    required_ttl: int,
    *,
    excluded: set[str],
    require_poolable: bool = True,
    cooldown_msg: str,
    expired_msg: str,
    excluded_msg: str = "",
) -> bool:
    if lease is None or (require_poolable and not lease.poolable):
        return False
    if ctx._is_proxy_in_cooldown_locked(lease.address):
        logging.info(cooldown_msg, mask_proxy_for_log(lease.address))
        return False
    if not proxy_lease_has_sufficient_ttl(lease, required_ttl_seconds=required_ttl):
        logging.info(expired_msg, mask_proxy_for_log(lease.address))
        return False
    if lease.address in excluded:
        if excluded_msg:
            logging.info(excluded_msg, mask_proxy_for_log(lease.address))
        return False
    return True


def _purge_unusable_proxy_pool_locked(
    ctx: ExecutionState, *, required_ttl: int | None = None
) -> set[str]:
    ctx._purge_expired_proxy_cooldowns_locked()
    ttl = _required_proxy_ttl_seconds(ctx) if required_ttl is None else int(required_ttl)
    pool = _ensure_proxy_pool_deque_locked(ctx)
    kept: deque[ProxyLease] = deque()
    seen: set[str] = set()
    removed = 0
    while pool:
        lease = coerce_proxy_lease(pool.popleft())
        if _lease_usable_locked(
            ctx,
            lease,
            ttl,
            excluded=seen,
            cooldown_msg="已移除本地临时屏蔽中的代理：%s",
            expired_msg="已丢弃即将过期的代理：%s",
        ):
            assert lease is not None
            seen.add(lease.address)
            kept.append(lease)
        else:
            removed += 1
    ctx.app_config.proxy_ip_pool = kept
    if removed:
        logging.info("代理池已清理无效/重复代理 %s 个", removed)
        ctx.notify_runtime_change()
    return seen


def _pop_available_proxy_lease_locked(ctx: ExecutionState) -> ProxyLease | None:
    ctx._purge_expired_proxy_cooldowns_locked()
    required_ttl = _required_proxy_ttl_seconds(ctx)
    blocked = _blocked_proxy_addresses_locked(ctx)
    pool = _ensure_proxy_pool_deque_locked(ctx)
    removed = 0
    selected: ProxyLease | None = None
    while pool:
        lease = coerce_proxy_lease(pool.popleft())
        if _lease_usable_locked(
            ctx,
            lease,
            required_ttl,
            excluded=blocked,
            cooldown_msg="已跳过本地临时屏蔽中的代理：%s",
            expired_msg="已跳过即将过期的代理：%s",
            excluded_msg="已跳过已占用或已成功使用过的代理：%s",
        ):
            selected = lease
            break
        removed += 1
    if removed:
        ctx.notify_runtime_change()
    return selected


def _merge_fetched_proxy_leases_locked(
    ctx: ExecutionState, fetched: Iterable[object]
) -> ProxyLease | None:
    required_ttl = _required_proxy_ttl_seconds(ctx)
    existing = _purge_unusable_proxy_pool_locked(ctx, required_ttl=required_ttl)
    existing.update(_blocked_proxy_addresses_locked(ctx))
    pool = _ensure_proxy_pool_deque_locked(ctx)
    selected: ProxyLease | None = None
    changed = False

    for item in fetched or []:
        lease = coerce_proxy_lease(item)
        if not _lease_usable_locked(
            ctx,
            lease,
            required_ttl,
            excluded=existing,
            require_poolable=False,
            cooldown_msg="已跳过本地临时屏蔽中的新代理：%s",
            expired_msg="已丢弃即将过期的新代理：%s",
        ):
            continue
        assert lease is not None
        if selected is None:
            selected = lease
            existing.add(lease.address)
        elif lease.poolable:
            pool.append(lease)
            existing.add(lease.address)
            changed = True

    if changed or selected is not None:
        ctx.notify_runtime_change()
    return selected


def _mark_proxy_in_use(ctx: ExecutionState, thread_name: str, lease: ProxyLease) -> ProxyLease:
    if thread_name:
        ctx.mark_proxy_in_use(thread_name, lease)
    logging.debug(
        "线程[%s] 已分配随机IP：%s（来源=%s）",
        thread_name or "?",
        mask_proxy_for_log(lease.address),
        str(getattr(lease, "source", "") or "unknown"),
    )
    return lease


def _resolve_proxy_request_num_locked(ctx: ExecutionState) -> int:
    waiting_count = max(1, int(ctx.proxy_waiting_threads or 0))
    remaining = max(
        0, int(ctx.config.target_num or 0) - int(ctx.cur_num or 0) - len(ctx.proxy_in_use_by_thread)
    )
    if remaining <= 0:
        return 0
    return max(1, min(waiting_count, _resolve_proxy_fetch_max_batch_size(ctx), remaining))


def _should_stop_proxy_wait(ctx: ExecutionState, stop_signal: StopSignalLike | None) -> bool:
    return (stop_signal is not None and stop_signal.is_set()) or bool(
        getattr(ctx, "stop_event", None) and ctx.stop_event.is_set()
    )


async def _wait_for_next_proxy_cycle_async(
    ctx: ExecutionState, stop_signal: StopSignalLike | None
) -> bool:
    return await ctx.wait_for_runtime_change_async(
        stop_signal=stop_signal, wait_seconds=_PROXY_WAIT_POLL_SECONDS
    )


async def _acquire_proxy_fetch_lock_async(
    ctx: ExecutionState, stop_signal: StopSignalLike | None
) -> bool:
    lock = _get_proxy_fetch_async_lock(ctx)
    while not _should_stop_proxy_wait(ctx, stop_signal):
        try:
            await asyncio.wait_for(lock.acquire(), timeout=_PROXY_WAIT_POLL_SECONDS)
            return True
        except TimeoutError:
            continue
    return False


async def _select_proxy_for_session_async(
    ctx: ExecutionState,
    thread_name: str = "",
    *,
    stop_signal: StopSignalLike | None = None,
    wait: bool = False,
) -> ProxyLease | None:
    if not ctx.app_config.random_proxy_ip_enabled:
        return None
    with ctx.lock:
        selected = _pop_available_proxy_lease_locked(ctx)
    if selected is not None:
        return _mark_proxy_in_use(ctx, thread_name, selected)

    ctx.register_proxy_waiter()
    try:
        while not _should_stop_proxy_wait(ctx, stop_signal):
            with ctx.lock:
                selected = _pop_available_proxy_lease_locked(ctx)
            if selected is not None:
                return _mark_proxy_in_use(ctx, thread_name, selected)
            if is_proxy_fetch_in_progress(ctx):
                if await _wait_for_next_proxy_cycle_async(ctx, stop_signal):
                    return None
                continue
            if not await _acquire_proxy_fetch_lock_async(ctx, stop_signal):
                return None
            try:
                with ctx.lock:
                    selected = _pop_available_proxy_lease_locked(ctx)
                    request_num = _resolve_proxy_request_num_locked(ctx) if selected is None else 0
                if selected is not None:
                    return _mark_proxy_in_use(ctx, thread_name, selected)
                if request_num > 0:
                    try:
                        fetched = await fetch_proxy_batch_async(
                            expected_count=request_num, stop_signal=ctx.stop_event
                        )
                    except ProxyApiFatalError as exc:
                        ctx.mark_terminal_stop(
                            "proxy_api_error", failure_reason="proxy_unavailable", message=str(exc)
                        )
                        ctx.stop_event.set()
                        if stop_signal is not None:
                            stop_signal.set()
                        raise
                    except Exception as exc:
                        logging.warning(f"获取随机代理失败：{exc}")
                        fetched = None
                    if fetched:
                        with ctx.lock:
                            selected = _merge_fetched_proxy_leases_locked(ctx, fetched)
                        if selected is not None:
                            return _mark_proxy_in_use(ctx, thread_name, selected)
            finally:
                release_proxy_fetch_lock(ctx)
            if not wait or await _wait_for_next_proxy_cycle_async(ctx, stop_signal):
                return None
        return None
    finally:
        ctx.unregister_proxy_waiter()


async def acquire_submit_proxy(
    ctx: ExecutionState,
    thread_name: str = "",
    *,
    stop_signal: StopSignalLike | None = None,
    wait: bool = True,
) -> SubmitProxyLease:
    lease = await _select_proxy_for_session_async(
        ctx, thread_name, stop_signal=stop_signal, wait=wait
    )
    return (
        SubmitProxyLease(address=None)
        if lease is None
        else SubmitProxyLease(address=lease.address, expire_ts=lease.expire_ts)
    )


def release_submit_proxy(ctx: ExecutionState, thread_name: str, proxy_address: str | None) -> None:
    if not proxy_address or not thread_name:
        return
    try:
        ctx.release_proxy_in_use(thread_name)
    except Exception:
        logging.info("释放提交代理占用失败", exc_info=True)


def mark_submit_proxy_success(ctx: ExecutionState, proxy_address: str | None) -> None:
    if not proxy_address:
        return
    try:
        ctx.mark_successful_proxy_address(proxy_address)
    except Exception:
        logging.info("记录成功代理失败：%s", proxy_address, exc_info=True)


def _select_user_agent_for_session(ctx: ExecutionState) -> UserAgentProfile | None:
    if not ctx.config.random_user_agent_enabled:
        return None
    return select_user_agent_from_ratios(ctx.config.user_agent_ratios)


def _discard_unresponsive_proxy(ctx: ExecutionState, proxy_address: str) -> None:
    if not proxy_address:
        return
    normalized = str(proxy_address).strip()
    with ctx.lock:
        removed = False
        retained: deque[ProxyLease] = deque()
        pool = _ensure_proxy_pool_deque_locked(ctx)
        while pool:
            lease = coerce_proxy_lease(pool.popleft())
            if lease is None:
                continue
            if lease.address == normalized:
                removed = True
            else:
                retained.append(lease)
        ctx.app_config.proxy_ip_pool = retained
        if removed:
            logging.info(f"已移除无响应代理：{mask_proxy_for_log(proxy_address)}")
            ctx.notify_runtime_change()
