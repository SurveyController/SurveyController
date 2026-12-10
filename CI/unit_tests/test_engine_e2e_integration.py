from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

import software.core.engine.async_http_submitter as http_submitter
from software.core.engine.async_engine import AsyncRuntimeEngine
from software.core.engine.engine_state import EngineState
from software.core.task import ExecutionConfig, ExecutionState
from software.providers.common import SURVEY_PROVIDER_WJX
from software.providers.contracts import (
    ProviderErrorCategory,
    ProviderFailure,
    ProviderSubmissionRejectedError,
    ProviderSubmissionResult,
)


class _StubServerState:
    def __init__(self, *, fail_all: bool = False) -> None:
        self.lock = threading.Lock()
        self.received_slots: list[str] = []
        self.fail_all = fail_all


class _LocalStubServer:
    def __init__(self, *, fail_all: bool = False) -> None:
        self.state = _StubServerState(fail_all=fail_all)
        state = self.state

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8"))
                with state.lock:
                    state.received_slots.append(str(payload.get("slot", "")))
                if state.fail_all:
                    body = json.dumps({"ok": False, "reason": "rejected"}).encode("utf-8")
                    self.send_response(422)
                else:
                    body = json.dumps({"ok": True}).encode("utf-8")
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                del format, args

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}/submit"

    def __enter__(self) -> _LocalStubServer:
        self._thread.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


def _install_local_http_provider(monkeypatch: pytest.MonkeyPatch, target_url: str) -> None:
    async def stub_fill_survey_http(
        config: ExecutionConfig,
        state: ExecutionState,
        *,
        thread_name: str = "",
        **_kwargs: object,
    ) -> ProviderSubmissionResult:
        del config, state
        async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
            response = await client.post(target_url, json={"slot": thread_name})
        if response.status_code == 200:
            return ProviderSubmissionResult.ok(SURVEY_PROVIDER_WJX, submitted=True)
        exc = ProviderSubmissionRejectedError(f"HTTP {response.status_code}")
        return ProviderSubmissionResult.err(
            SURVEY_PROVIDER_WJX,
            ProviderFailure(
                provider=SURVEY_PROVIDER_WJX,
                category=ProviderErrorCategory.SUBMISSION_REJECTED,
                message=str(exc),
                exception=exc,
            ),
        )

    monkeypatch.setattr(http_submitter, "fill_survey_http", stub_fill_survey_http)


def test_engine_e2e_completes_target_submissions_against_local_http_stub(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _LocalStubServer() as server:
        _install_local_http_provider(monkeypatch, server.url)
        engine = AsyncRuntimeEngine()
        config = ExecutionConfig(
            url=server.url,
            survey_provider=SURVEY_PROVIDER_WJX,
            target_num=4,
            num_threads=2,
            submit_interval_range_seconds=(0, 0),
            answer_duration_range_seconds=(0, 0),
            random_proxy_ip_enabled=False,
        )
        state = ExecutionState(config=config)
        try:
            future = engine.start_run(config=config, state=state)
            future.result(timeout=10.0)
            assert state.cur_num == 4
            assert state.cur_fail == 0
            assert len(server.state.received_slots) == 4
            assert engine.engine_state is EngineState.RUNNING
        finally:
            engine.shutdown(timeout=3.0)
        assert engine.engine_state is EngineState.CLOSED


def test_engine_e2e_stops_on_consecutive_stub_rejections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _LocalStubServer(fail_all=True) as server:
        _install_local_http_provider(monkeypatch, server.url)
        engine = AsyncRuntimeEngine()
        config = ExecutionConfig(
            url=server.url,
            survey_provider=SURVEY_PROVIDER_WJX,
            target_num=10,
            num_threads=1,
            fail_threshold=2,
            stop_on_fail_enabled=True,
            submit_interval_range_seconds=(0, 0),
            answer_duration_range_seconds=(0, 0),
            random_proxy_ip_enabled=False,
        )
        state = ExecutionState(config=config)
        try:
            future = engine.start_run(config=config, state=state)
            future.result(timeout=10.0)
            assert state.cur_num == 0
            assert state.cur_fail >= 2
            assert state.stop_event.is_set()
        finally:
            engine.shutdown(timeout=3.0)
        assert engine.engine_state is EngineState.CLOSED


def test_engine_e2e_pause_and_resume_completes_exact_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_seen = threading.Event()
    release_first = threading.Event()

    with _LocalStubServer() as server:

        async def gated_fill_survey_http(
            config: ExecutionConfig,
            state: ExecutionState,
            *,
            thread_name: str = "",
            **_kwargs: object,
        ) -> ProviderSubmissionResult:
            del config, state
            if not first_seen.is_set():
                first_seen.set()
                await asyncio.to_thread(release_first.wait, 5.0)
            async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
                response = await client.post(server.url, json={"slot": thread_name})
            assert response.status_code == 200
            return ProviderSubmissionResult.ok(SURVEY_PROVIDER_WJX, submitted=True)

        monkeypatch.setattr(http_submitter, "fill_survey_http", gated_fill_survey_http)
        engine = AsyncRuntimeEngine()
        config = ExecutionConfig(
            url=server.url,
            survey_provider=SURVEY_PROVIDER_WJX,
            target_num=3,
            num_threads=1,
            submit_interval_range_seconds=(0, 0),
            answer_duration_range_seconds=(0, 0),
            random_proxy_ip_enabled=False,
        )
        state = ExecutionState(config=config)
        try:
            future = engine.start_run(config=config, state=state)
            assert first_seen.wait(5.0)
            engine.pause_run()
            release_first.set()
            engine.resume_run()
            future.result(timeout=10.0)
            assert state.cur_num == 3
            assert len(server.state.received_slots) == 3
        finally:
            release_first.set()
            engine.shutdown(timeout=3.0)
        assert engine.engine_state is EngineState.CLOSED
