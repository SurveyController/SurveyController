from __future__ import annotations

import json
import string
from datetime import datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from surveycore.providers.contracts import SurveyDefinition

from software.core.config.answer_datetime_window import (
    answer_datetime_window_to_epoch_ms,
    format_answer_datetime_string,
    normalize_answer_datetime_window,
    parse_answer_datetime_string,
)
from software.core.config.codec import deserialize_runtime_config, serialize_runtime_config
from software.core.config.schema import RuntimeConfig
from software.core.engine.engine_state import (
    ALLOWED_ENGINE_STATE_TRANSITIONS,
    EngineState,
    validate_engine_state_transition,
)
from software.core.engine.run_stop_policy import RunStopPolicy
from software.core.task import ExecutionConfig, ExecutionState
from software.network.proxy.pool.pool import _mask_proxy_for_log, _normalize_proxy_address
from software.providers.common import (
    SUPPORTED_SURVEY_PROVIDERS,
    SURVEY_PROVIDER_CREDAMO,
    SURVEY_PROVIDER_QQ,
    SURVEY_PROVIDER_WJX,
    normalize_survey_provider,
)
from software.providers.contracts import (
    ProviderErrorCategory,
    ProviderFailure,
    ProviderParseResult,
    ProviderSubmissionResult,
    SubmitProxyLease,
)

_SAFE_DATETIMES = st.datetimes(
    min_value=datetime(2000, 1, 1, 0, 0, 0),
    max_value=datetime(2035, 12, 31, 23, 59, 59),
)
_ALNUM = st.text(alphabet=string.ascii_lowercase + string.digits, min_size=1, max_size=12)


@settings(max_examples=60, deadline=None)
@given(start=_SAFE_DATETIMES, end=_SAFE_DATETIMES)
def test_answer_datetime_window_roundtrip_and_monotonicity(start: datetime, end: datetime) -> None:
    start_s = format_answer_datetime_string(start)
    end_s = format_answer_datetime_string(end)
    assert parse_answer_datetime_string(start_s) == start.replace(microsecond=0)
    normalized = normalize_answer_datetime_window((start_s, end_s))
    assert normalized == (start_s, end_s)
    assert normalize_answer_datetime_window(normalized) == normalized

    start_ms, end_ms = answer_datetime_window_to_epoch_ms(normalized)
    if start.replace(microsecond=0) <= end.replace(microsecond=0):
        assert start_ms <= end_ms
    else:
        assert start_ms > end_ms


@settings(max_examples=50, deadline=None)
@given(
    raw=st.one_of(
        st.none(), st.integers(), st.text(max_size=24), st.lists(st.text(max_size=12), max_size=3)
    )
)
def test_answer_datetime_window_never_crashes_on_arbitrary_input(raw: object) -> None:
    normalized = normalize_answer_datetime_window(raw)
    assert isinstance(normalized, tuple)
    assert len(normalized) == 2
    assert normalize_answer_datetime_window(normalized) == normalized
    start_ms, end_ms = answer_datetime_window_to_epoch_ms(raw)
    assert isinstance(start_ms, int)
    assert isinstance(end_ms, int)


@settings(max_examples=40, deadline=None)
@given(
    provider=st.sampled_from([SURVEY_PROVIDER_WJX, SURVEY_PROVIDER_QQ, SURVEY_PROVIDER_CREDAMO]),
    target=st.integers(min_value=1, max_value=500),
    threads=st.integers(min_value=1, max_value=32),
    interval_lo=st.integers(min_value=0, max_value=30),
    interval_delta=st.integers(min_value=0, max_value=30),
    duration_lo=st.integers(min_value=1, max_value=120),
    duration_delta=st.integers(min_value=1, max_value=120),
    random_ip_enabled=st.booleans(),
    proxy_source=st.sampled_from(["default", "benefit", "custom"]),
    fail_stop_enabled=st.booleans(),
    pause_on_aliyun_captcha=st.booleans(),
    start_dt=_SAFE_DATETIMES,
    end_dt=_SAFE_DATETIMES,
)
def test_runtime_config_codec_json_roundtrip_idempotent(
    provider: str,
    target: int,
    threads: int,
    interval_lo: int,
    interval_delta: int,
    duration_lo: int,
    duration_delta: int,
    random_ip_enabled: bool,
    proxy_source: str,
    fail_stop_enabled: bool,
    pause_on_aliyun_captcha: bool,
    start_dt: datetime,
    end_dt: datetime,
) -> None:
    window = (format_answer_datetime_string(start_dt), format_answer_datetime_string(end_dt))
    config = RuntimeConfig(
        url=f"https://example.test/{provider}",
        survey_title="属性测试问卷",
        survey_provider=provider,
        target=target,
        threads=threads,
        submit_interval=(interval_lo, interval_lo + interval_delta),
        answer_duration=(duration_lo, duration_lo + duration_delta),
        answer_datetime_window=window,
        random_ip_enabled=random_ip_enabled,
        proxy_source=proxy_source,
        fail_stop_enabled=fail_stop_enabled,
        pause_on_aliyun_captcha=pause_on_aliyun_captcha,
    )
    payload_once = json.loads(json.dumps(serialize_runtime_config(config)))
    restored = deserialize_runtime_config(payload_once)
    payload_twice = json.loads(json.dumps(serialize_runtime_config(restored)))

    assert restored.survey_provider == provider
    assert restored.target == target
    assert restored.threads == threads
    assert restored.submit_interval == (interval_lo, interval_lo + interval_delta)
    assert restored.answer_duration == (duration_lo, duration_lo + duration_delta)
    assert restored.answer_datetime_window == window
    assert restored.random_ip_enabled is random_ip_enabled
    assert restored.proxy_source == proxy_source
    assert restored.fail_stop_enabled is fail_stop_enabled
    assert restored.pause_on_aliyun_captcha is pause_on_aliyun_captcha
    assert payload_twice == payload_once


@settings(max_examples=50, deadline=None)
@given(
    user=_ALNUM,
    password=_ALNUM,
    host=st.from_regex(r"[a-z]{2,8}\.[a-z]{2,4}", fullmatch=True),
    port=st.integers(min_value=1, max_value=65535),
    scheme=st.sampled_from(["http", "https", "socks5"]),
)
def test_proxy_mask_never_leaks_credentials(
    user: str,
    password: str,
    host: str,
    port: int,
    scheme: str,
) -> None:
    raw = f"{scheme}://{user}:{password}@{host}:{port}"
    normalized = _normalize_proxy_address(raw)
    assert normalized == raw
    masked = _mask_proxy_for_log(raw)
    assert masked == f"{host}:{port}"
    assert "@" not in masked
    if password not in f"{host}:{port}":
        assert password not in masked


@settings(max_examples=50, deadline=None)
@given(
    fail_threshold=st.integers(min_value=1, max_value=50),
    num_threads=st.integers(min_value=1, max_value=64),
    random_proxy=st.booleans(),
)
def test_run_stop_policy_threshold_invariants(
    fail_threshold: int,
    num_threads: int,
    random_proxy: bool,
) -> None:
    config = ExecutionConfig(
        fail_threshold=fail_threshold,
        num_threads=num_threads,
        random_proxy_ip_enabled=random_proxy,
    )
    policy = RunStopPolicy(config, ExecutionState(config=config))
    base = policy.failure_threshold()
    proxy_limit = policy.proxy_unavailable_threshold()
    assert base >= fail_threshold
    assert base >= 1
    assert proxy_limit >= max(3, base)
    if random_proxy:
        assert proxy_limit >= 2 * num_threads


@settings(max_examples=40, deadline=None)
@given(raw_provider=st.one_of(st.none(), st.text(max_size=20)))
def test_normalize_survey_provider_always_returns_supported_value(raw_provider: object) -> None:
    result = normalize_survey_provider(raw_provider)
    assert result in SUPPORTED_SURVEY_PROVIDERS


def test_provider_contract_rejects_impossible_states() -> None:
    definition = SurveyDefinition(provider=SURVEY_PROVIDER_WJX, title="t", questions=[])
    failure = ProviderFailure(
        provider=SURVEY_PROVIDER_WJX,
        category=ProviderErrorCategory.NETWORK,
        message="boom",
        exception=RuntimeError("boom"),
    )

    with pytest.raises(ValueError):
        ProviderParseResult(provider=SURVEY_PROVIDER_WJX)
    with pytest.raises(ValueError):
        ProviderParseResult(provider=SURVEY_PROVIDER_WJX, definition=definition, failure=failure)
    with pytest.raises(ValueError):
        ProviderParseResult(provider="", definition=definition)

    with pytest.raises(ValueError):
        ProviderSubmissionResult(provider=SURVEY_PROVIDER_WJX, submitted=True, failure=failure)
    with pytest.raises(ValueError):
        ProviderSubmissionResult(provider="   ", submitted=True)

    with pytest.raises(ValueError):
        SubmitProxyLease(address="http://127.0.0.1:8080", expire_ts=-1.0)

    assert ProviderParseResult.ok(SURVEY_PROVIDER_WJX, definition).succeeded is True
    assert ProviderParseResult.err(SURVEY_PROVIDER_WJX, failure).succeeded is False
    assert ProviderSubmissionResult.ok(SURVEY_PROVIDER_WJX).succeeded is True
    assert ProviderSubmissionResult.err(SURVEY_PROVIDER_WJX, failure).succeeded is False


class EngineStateMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.state = EngineState.OPEN
        self.seen_stopping = False
        self.seen_closed = False

    @rule(next_state=st.sampled_from(list(EngineState)))
    def transition(self, next_state: EngineState) -> None:
        allowed = (
            next_state is self.state or next_state in ALLOWED_ENGINE_STATE_TRANSITIONS[self.state]
        )
        if allowed:
            self.state = validate_engine_state_transition(self.state, next_state)
            if self.state is EngineState.STOPPING:
                self.seen_stopping = True
            if self.state is EngineState.CLOSED:
                self.seen_closed = True
        else:
            with pytest.raises(RuntimeError):
                validate_engine_state_transition(self.state, next_state)

    @invariant()
    def lifecycle_is_monotonic_after_stop(self) -> None:
        if self.seen_closed:
            assert self.state is EngineState.CLOSED
        if self.seen_stopping:
            assert self.state in {EngineState.STOPPING, EngineState.CLOSED}


TestEngineStateMachine = EngineStateMachine.TestCase
TestEngineStateMachine.settings = settings(max_examples=40, stateful_step_count=15, deadline=None)
