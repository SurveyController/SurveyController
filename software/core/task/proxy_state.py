from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional, Protocol

from surveycore.core.engine.stop_signal import StopSignalLike


@dataclass
class ProxyLease:
    address: str = ""
    expire_at: str = ""
    expire_ts: float = 0.0
    poolable: bool = True
    source: str = ""


if TYPE_CHECKING:

    class _ProxyRuntimeHost(Protocol):
        lock: threading.Lock
        proxy_waiting_threads: int
        proxy_in_use_by_thread: dict[str, ProxyLease]
        successful_proxy_addresses: set[str]
        proxy_cooldown_until_by_address: dict[str, float]
        _runtime_condition: threading.Condition
        _runtime_async_event: Optional[asyncio.Event]
        _runtime_async_event_loop: Optional[asyncio.AbstractEventLoop]
        _runtime_change_seq: int

        def _purge_expired_proxy_cooldowns_locked(
            self, *, now_ts: Optional[float] = None
        ) -> None: ...
        def _is_proxy_in_cooldown_locked(
            self, proxy_address: str, *, now_ts: Optional[float] = None
        ) -> bool: ...
        def notify_runtime_change(self) -> None: ...
        def _runtime_change_sequence(self) -> int: ...
        def _ensure_runtime_async_event(self) -> asyncio.Event: ...


class ProxyRuntimeMixin:
    def register_proxy_waiter(self: "_ProxyRuntimeHost") -> None:
        with self.lock:
            self.proxy_waiting_threads = max(0, int(self.proxy_waiting_threads or 0)) + 1

    def unregister_proxy_waiter(self: "_ProxyRuntimeHost") -> None:
        with self.lock:
            self.proxy_waiting_threads = max(0, int(self.proxy_waiting_threads or 0) - 1)

    def mark_proxy_in_use(self: "_ProxyRuntimeHost", thread_name: str, lease: ProxyLease) -> None:
        key = str(thread_name or "").strip()
        if not key or not isinstance(lease, ProxyLease):
            return
        with self.lock:
            self.proxy_in_use_by_thread[key] = lease

    def _purge_expired_proxy_cooldowns_locked(
        self: "_ProxyRuntimeHost",
        *,
        now_ts: Optional[float] = None,
    ) -> None:
        current = float(now_ts if now_ts is not None else time.time())
        expired = [
            address
            for address, cooldown_until in self.proxy_cooldown_until_by_address.items()
            if float(cooldown_until or 0.0) <= current
        ]
        for address in expired:
            self.proxy_cooldown_until_by_address.pop(address, None)

    def _is_proxy_in_cooldown_locked(
        self: "_ProxyRuntimeHost",
        proxy_address: str,
        *,
        now_ts: Optional[float] = None,
    ) -> bool:
        normalized = str(proxy_address or "").strip()
        if not normalized:
            return False
        self._purge_expired_proxy_cooldowns_locked(now_ts=now_ts)
        current = float(now_ts if now_ts is not None else time.time())
        return float(self.proxy_cooldown_until_by_address.get(normalized, 0.0) or 0.0) > current

    def mark_proxy_in_cooldown(
        self: "_ProxyRuntimeHost",
        proxy_address: str,
        cooldown_seconds: float,
    ) -> None:
        normalized = str(proxy_address or "").strip()
        if not normalized:
            return
        try:
            seconds = max(0.0, float(cooldown_seconds))
        except Exception:
            seconds = 0.0
        if seconds <= 0:
            return
        cooldown_until = time.time() + seconds
        with self.lock:
            previous_until = float(self.proxy_cooldown_until_by_address.get(normalized, 0.0) or 0.0)
            self.proxy_cooldown_until_by_address[normalized] = max(previous_until, cooldown_until)
        self.notify_runtime_change()

    def active_proxy_addresses_locked(self: "_ProxyRuntimeHost") -> set[str]:
        active = set()
        for lease in self.proxy_in_use_by_thread.values():
            address = str(getattr(lease, "address", "") or "").strip()
            if address:
                active.add(address)
        return active

    def successful_proxy_addresses_locked(self: "_ProxyRuntimeHost") -> set[str]:
        return {
            str(address or "").strip()
            for address in set(self.successful_proxy_addresses or set())
            if str(address or "").strip()
        }

    def mark_successful_proxy_address(self: "_ProxyRuntimeHost", proxy_address: str) -> bool:
        normalized = str(proxy_address or "").strip()
        if not normalized:
            return False
        with self.lock:
            previous_size = len(self.successful_proxy_addresses)
            self.successful_proxy_addresses.add(normalized)
            changed = len(self.successful_proxy_addresses) != previous_size
        if changed:
            self.notify_runtime_change()
        return changed

    def notify_runtime_change(self: "_ProxyRuntimeHost") -> None:
        with self._runtime_condition:
            self._runtime_change_seq += 1
            self._runtime_condition.notify_all()
        event = self._runtime_async_event
        loop = self._runtime_async_event_loop
        if event is not None and loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                pass

    def wait_for_runtime_change(
        self: "_ProxyRuntimeHost",
        *,
        stop_signal: Optional[StopSignalLike] = None,
        timeout: Optional[float] = None,
    ) -> bool:
        if stop_signal is not None and stop_signal.is_set():
            return True
        wait_timeout = None if timeout is None else max(0.0, float(timeout))
        with self._runtime_condition:
            self._runtime_condition.wait(timeout=wait_timeout)
        return bool(stop_signal is not None and stop_signal.is_set())

    def _runtime_change_sequence(self: "_ProxyRuntimeHost") -> int:
        with self._runtime_condition:
            return int(self._runtime_change_seq)

    def _ensure_runtime_async_event(self: "_ProxyRuntimeHost") -> asyncio.Event:
        loop = asyncio.get_running_loop()
        event = self._runtime_async_event
        if event is None or self._runtime_async_event_loop is not loop:
            event = asyncio.Event()
            self._runtime_async_event = event
            self._runtime_async_event_loop = loop
        return event

    async def wait_for_runtime_change_async(
        self: "_ProxyRuntimeHost",
        *,
        stop_signal: Optional[StopSignalLike] = None,
        timeout: Optional[float] = None,
    ) -> bool:
        if stop_signal is not None and stop_signal.is_set():
            return True
        wait_timeout = None if timeout is None else max(0.0, float(timeout))
        observed_seq = self._runtime_change_sequence()
        event = self._ensure_runtime_async_event()
        while True:
            if stop_signal is not None and stop_signal.is_set():
                return True
            if self._runtime_change_sequence() != observed_seq:
                return False
            event.clear()
            if self._runtime_change_sequence() != observed_seq:
                return False
            try:
                if wait_timeout is None:
                    await event.wait()
                else:
                    await asyncio.wait_for(event.wait(), timeout=wait_timeout)
            except asyncio.TimeoutError:
                return bool(stop_signal is not None and stop_signal.is_set())

    def release_proxy_in_use(self: "_ProxyRuntimeHost", thread_name: str) -> Optional[ProxyLease]:
        key = str(thread_name or "").strip()
        if not key:
            return None
        with self.lock:
            released = self.proxy_in_use_by_thread.pop(key, None)
        if released is not None:
            self.notify_runtime_change()
        return released
