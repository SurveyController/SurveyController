from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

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
        _runtime_async_event: asyncio.Event | None
        _runtime_async_event_loop: asyncio.AbstractEventLoop | None
        _runtime_change_seq: int

        def _purge_expired_proxy_cooldowns_locked(self, *, now_ts: float | None = None) -> None: ...
        def _is_proxy_in_cooldown_locked(
            self, proxy_address: str, *, now_ts: float | None = None
        ) -> bool: ...
        def notify_runtime_change(self) -> None: ...
        def _runtime_change_sequence(self) -> int: ...
        def _ensure_runtime_async_event(self) -> asyncio.Event: ...


class ProxyRuntimeMixin:
    def register_proxy_waiter(self: _ProxyRuntimeHost) -> None:
        with self.lock:
            self.proxy_waiting_threads = max(0, int(self.proxy_waiting_threads or 0)) + 1

    def unregister_proxy_waiter(self: _ProxyRuntimeHost) -> None:
        with self.lock:
            self.proxy_waiting_threads = max(0, int(self.proxy_waiting_threads or 0) - 1)

    def mark_proxy_in_use(self: _ProxyRuntimeHost, thread_name: str, lease: ProxyLease) -> None:
        if (key := str(thread_name or "").strip()) and isinstance(lease, ProxyLease):
            with self.lock:
                self.proxy_in_use_by_thread[key] = lease

    def _purge_expired_proxy_cooldowns_locked(
        self: _ProxyRuntimeHost, *, now_ts: float | None = None
    ) -> None:
        current = float(now_ts if now_ts is not None else time.time())
        for address in [
            addr
            for addr, until in self.proxy_cooldown_until_by_address.items()
            if float(until or 0.0) <= current
        ]:
            self.proxy_cooldown_until_by_address.pop(address, None)

    def _is_proxy_in_cooldown_locked(
        self: _ProxyRuntimeHost, proxy_address: str, *, now_ts: float | None = None
    ) -> bool:
        if not (normalized := str(proxy_address or "").strip()):
            return False
        self._purge_expired_proxy_cooldowns_locked(now_ts=now_ts)
        current = float(now_ts if now_ts is not None else time.time())
        return float(self.proxy_cooldown_until_by_address.get(normalized, 0.0) or 0.0) > current

    def mark_proxy_in_cooldown(
        self: _ProxyRuntimeHost, proxy_address: str, cooldown_seconds: float
    ) -> None:
        if not (normalized := str(proxy_address or "").strip()):
            return
        try:
            seconds = max(0.0, float(cooldown_seconds))
        except Exception:
            seconds = 0.0
        if seconds <= 0:
            return
        cooldown_until = time.time() + seconds
        with self.lock:
            prev = float(self.proxy_cooldown_until_by_address.get(normalized, 0.0) or 0.0)
            self.proxy_cooldown_until_by_address[normalized] = max(prev, cooldown_until)
        self.notify_runtime_change()

    def active_proxy_addresses_locked(self: _ProxyRuntimeHost) -> set[str]:
        return {
            addr
            for lease in self.proxy_in_use_by_thread.values()
            if (addr := str(getattr(lease, "address", "") or "").strip())
        }

    def successful_proxy_addresses_locked(self: _ProxyRuntimeHost) -> set[str]:
        return {
            addr
            for address in (self.successful_proxy_addresses or ())
            if (addr := str(address or "").strip())
        }

    def mark_successful_proxy_address(self: _ProxyRuntimeHost, proxy_address: str) -> bool:
        if not (normalized := str(proxy_address or "").strip()):
            return False
        with self.lock:
            prev_size = len(self.successful_proxy_addresses)
            self.successful_proxy_addresses.add(normalized)
            changed = len(self.successful_proxy_addresses) != prev_size
        if changed:
            self.notify_runtime_change()
        return changed

    def _runtime_change_sequence(self: _ProxyRuntimeHost) -> int:
        with self._runtime_condition:
            return int(self._runtime_change_seq)

    def _ensure_runtime_async_event(self: _ProxyRuntimeHost) -> asyncio.Event:
        loop = asyncio.get_running_loop()
        if self._runtime_async_event is None or self._runtime_async_event_loop is not loop:
            self._runtime_async_event = asyncio.Event()
            self._runtime_async_event_loop = loop
        return self._runtime_async_event

    async def wait_for_runtime_change_async(
        self: _ProxyRuntimeHost,
        *,
        stop_signal: StopSignalLike | None = None,
        wait_seconds: float | None = None,
    ) -> bool:
        if stop_signal is not None and stop_signal.is_set():
            return True
        wait_timeout = None if wait_seconds is None else max(0.0, float(wait_seconds))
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
            except TimeoutError:
                return bool(stop_signal is not None and stop_signal.is_set())

    def release_proxy_in_use(self: _ProxyRuntimeHost, thread_name: str) -> ProxyLease | None:
        if not (key := str(thread_name or "").strip()):
            return None
        with self.lock:
            released = self.proxy_in_use_by_thread.pop(key, None)
        if released is not None:
            self.notify_runtime_change()
        return released
