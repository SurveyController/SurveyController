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

pytestmark = pytest.mark.property

_SAFE_DT = st.datetimes(
    min_value=datetime(2000, 1, 1), max_value=datetime(2035, 12, 31, 23, 59, 59)
)
_ALNUM = st.text(alphabet=string.ascii_lowercase + string.digits, min_size=1, max_size=12)


@settings(max_examples=60, deadline=None)
@given(start=_SAFE_DT, end=_SAFE_DT)
def test_answer_datetime_window_roundtrip_and_monotonicity(start: datetime, end: datetime) -> None:
    s1, s2 = format_answer_datetime_string(start), format_answer_datetime_string(end)
    assert parse_answer_datetime_string(s1) == start.replace(microsecond=0)
    norm = normalize_answer_datetime_window((s1, s2))
    assert norm == (s1, s2) and normalize_answer_datetime_window(norm) == norm
    ms1, ms2 = answer_datetime_window_to_epoch_ms(norm)
    assert (
        (ms1 <= ms2) if start.replace(microsecond=0) <= end.replace(microsecond=0) else (ms1 > ms2)
    )


@settings(max_examples=50, deadline=None)
@given(
    raw=st.one_of(
        st.none(), st.integers(), st.text(max_size=24), st.lists(st.text(max_size=12), max_size=3)
    )
)
def test_answer_datetime_window_never_crashes_on_arbitrary_input(raw: object) -> None:
    norm = normalize_answer_datetime_window(raw)
    assert (
        isinstance(norm, tuple)
        and len(norm) == 2
        and normalize_answer_datetime_window(norm) == norm
    )
    ms1, ms2 = answer_datetime_window_to_epoch_ms(raw)
    assert isinstance(ms1, int) and isinstance(ms2, int)


@settings(max_examples=40, deadline=None)
@given(
    provider=st.sampled_from([SURVEY_PROVIDER_WJX, SURVEY_PROVIDER_QQ, SURVEY_PROVIDER_CREDAMO]),
    target=st.integers(1, 500),
    threads=st.integers(1, 32),
    interval_lo=st.integers(0, 30),
    interval_delta=st.integers(0, 30),
    duration_lo=st.integers(1, 120),
    duration_delta=st.integers(1, 120),
    random_ip=st.booleans(),
    proxy_source=st.sampled_from(["default", "benefit", "custom"]),
    fail_stop=st.booleans(),
    pause_captcha=st.booleans(),
    start_dt=_SAFE_DT,
    end_dt=_SAFE_DT,
)
def test_runtime_config_codec_json_roundtrip_idempotent(
    provider,
    target,
    threads,
    interval_lo,
    interval_delta,
    duration_lo,
    duration_delta,
    random_ip,
    proxy_source,
    fail_stop,
    pause_captcha,
    start_dt,
    end_dt,
) -> None:
    window = (format_answer_datetime_string(start_dt), format_answer_datetime_string(end_dt))
    cfg = RuntimeConfig(
        url=f"https://example.test/{provider}",
        survey_title="属性测试问卷",
        survey_provider=provider,
        target=target,
        threads=threads,
        submit_interval=(interval_lo, interval_lo + interval_delta),
        answer_duration=(duration_lo, duration_lo + duration_delta),
        answer_datetime_window=window,
        random_ip_enabled=random_ip,
        proxy_source=proxy_source,
        fail_stop_enabled=fail_stop,
        pause_on_aliyun_captcha=pause_captcha,
    )
    once = json.loads(json.dumps(serialize_runtime_config(cfg)))
    restored = deserialize_runtime_config(once)
    assert (
        restored.survey_provider,
        restored.target,
        restored.threads,
        restored.submit_interval,
        restored.answer_duration,
        restored.answer_datetime_window,
        restored.random_ip_enabled,
        restored.proxy_source,
        restored.fail_stop_enabled,
        restored.pause_on_aliyun_captcha,
    ) == (
        provider,
        target,
        threads,
        (interval_lo, interval_lo + interval_delta),
        (duration_lo, duration_lo + duration_delta),
        window,
        random_ip,
        proxy_source,
        fail_stop,
        pause_captcha,
    )
    assert json.loads(json.dumps(serialize_runtime_config(restored))) == once


@settings(max_examples=50, deadline=None)
@given(
    user=_ALNUM,
    password=_ALNUM,
    host=st.from_regex(r"[a-z]{2,8}\.[a-z]{2,4}", fullmatch=True),
    port=st.integers(1, 65535),
    scheme=st.sampled_from(["http", "https", "socks5"]),
)
def test_proxy_mask_never_leaks_credentials(
    user: str, password: str, host: str, port: int, scheme: str
) -> None:
    raw = f"{scheme}://{user}:{password}@{host}:{port}"
    assert _normalize_proxy_address(raw) == raw
    masked = _mask_proxy_for_log(raw)
    assert masked == f"{host}:{port}" and "@" not in masked
    if password not in f"{host}:{port}":
        assert password not in masked


@settings(max_examples=50, deadline=None)
@given(
    fail_threshold=st.integers(1, 50), num_threads=st.integers(1, 64), random_proxy=st.booleans()
)
def test_run_stop_policy_threshold_invariants(
    fail_threshold: int, num_threads: int, random_proxy: bool
) -> None:
    cfg = ExecutionConfig(
        fail_threshold=fail_threshold, num_threads=num_threads, random_proxy_ip_enabled=random_proxy
    )
    policy = RunStopPolicy(cfg, ExecutionState(config=cfg))
    base, proxy_limit = policy.failure_threshold(), policy.proxy_unavailable_threshold()
    assert base >= max(1, fail_threshold) and proxy_limit >= max(3, base)
    if random_proxy:
        assert proxy_limit >= 2 * num_threads


@settings(max_examples=40, deadline=None)
@given(raw_provider=st.one_of(st.none(), st.text(max_size=20)))
def test_normalize_survey_provider_always_returns_supported_value(raw_provider: object) -> None:
    assert normalize_survey_provider(raw_provider) in SUPPORTED_SURVEY_PROVIDERS


def test_provider_contract_rejects_impossible_states() -> None:
    d = SurveyDefinition(provider=SURVEY_PROVIDER_WJX, title="t", questions=[])
    f = ProviderFailure(
        provider=SURVEY_PROVIDER_WJX,
        category=ProviderErrorCategory.NETWORK,
        message="boom",
        exception=RuntimeError("boom"),
    )
    for call in (
        lambda: ProviderParseResult(provider=SURVEY_PROVIDER_WJX),
        lambda: ProviderParseResult(provider=SURVEY_PROVIDER_WJX, definition=d, failure=f),
        lambda: ProviderParseResult(provider="", definition=d),
        lambda: ProviderSubmissionResult(provider=SURVEY_PROVIDER_WJX, submitted=True, failure=f),
        lambda: ProviderSubmissionResult(provider="   ", submitted=True),
        lambda: SubmitProxyLease(address="http://127.0.0.1:8080", expire_ts=-1.0),
    ):
        with pytest.raises(ValueError):
            call()
    assert ProviderParseResult.ok(SURVEY_PROVIDER_WJX, d).succeeded is True
    assert ProviderParseResult.err(SURVEY_PROVIDER_WJX, f).succeeded is False
    assert ProviderSubmissionResult.ok(SURVEY_PROVIDER_WJX).succeeded is True
    assert ProviderSubmissionResult.err(SURVEY_PROVIDER_WJX, f).succeeded is False


class EngineStateMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.state, self.seen_stopping, self.seen_closed = EngineState.OPEN, False, False

    @rule(next_state=st.sampled_from(list(EngineState)))
    def transition(self, next_state: EngineState) -> None:
        if next_state is self.state or next_state in ALLOWED_ENGINE_STATE_TRANSITIONS[self.state]:
            self.state = validate_engine_state_transition(self.state, next_state)
            self.seen_stopping |= self.state is EngineState.STOPPING
            self.seen_closed |= self.state is EngineState.CLOSED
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
