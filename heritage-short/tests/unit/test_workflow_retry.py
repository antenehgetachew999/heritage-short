from __future__ import annotations

import pytest

from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    TransientTaskError,
)
from heritage_short.workflow.retry import (
    RetryExecutionOutcome,
    RetryPolicy,
    classify_error,
    compute_retry_delay_sec,
    execute_with_retry,
)


class _FakeHttpError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.headers = headers or {}


class _FlaggedError(Exception):
    def __init__(
        self,
        message: str,
        *,
        is_transient: bool,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.is_transient = is_transient
        if retry_after is not None:
            self.retry_after = retry_after


def test_classify_error_distinguishes_transient_and_permanent() -> None:
    transient_err = TransientTaskError("rate limit", retry_after_sec=2.5)
    assert classify_error(transient_err).category == "transient"
    assert classify_error(TimeoutError("timed out")).category == "transient"
    assert classify_error(ConnectionError("reset")).category == "transient"
    assert classify_error(_FakeHttpError("429", status_code=429)).category == "transient"
    assert classify_error(_FakeHttpError("503", status_code=503)).category == "transient"
    flagged_transient = _FlaggedError("temp", is_transient=True, retry_after=1.5)
    flagged_result = classify_error(flagged_transient)
    assert flagged_result.category == "transient"
    assert flagged_result.retry_after_sec == pytest.approx(1.5)

    assert classify_error(PermanentTaskError("bad prompt")).category == "permanent"
    assert classify_error(ValueError("invalid input")).category == "permanent"
    assert classify_error(_FakeHttpError("400", status_code=400)).category == "permanent"
    assert classify_error(_FakeHttpError("401", status_code=401)).category == "permanent"
    assert classify_error(_FlaggedError("perm", is_transient=False)).category == "permanent"


def test_transient_retry_and_eventual_success_with_backoff_and_jitter() -> None:
    sleeps: list[float] = []
    attempts_seen: list[int] = []
    policy = RetryPolicy(
        max_attempts=4,
        base_delay_sec=1.0,
        max_delay_sec=10.0,
        backoff_factor=2.0,
        jitter_ratio=0.5,
    )

    def _op(attempt: int) -> str:
        attempts_seen.append(attempt)
        if attempt < 3:
            raise TransientTaskError(f"temporary fail {attempt}")
        return "ok"

    outcome = execute_with_retry(
        _op,
        policy,
        sleep_fn=sleeps.append,
        random_fn=lambda: 0.5,
    )

    assert isinstance(outcome, RetryExecutionOutcome)
    assert outcome.succeeded is True
    assert outcome.attempts == 3
    assert attempts_seen == [1, 2, 3]
    assert outcome.value == "ok"
    assert outcome.error is None
    assert outcome.error_category is None
    # attempt 1 -> 1.0 + 1.0*0.5*0.5 = 1.25; attempt 2 -> 2.0 + 2.0*0.5*0.5 = 2.5
    assert outcome.delays_sec == (1.25, 2.5)
    assert sleeps == [1.25, 2.5]


def test_permanent_failure_never_retries() -> None:
    sleeps: list[float] = []
    attempts_seen: list[int] = []
    policy = RetryPolicy(max_attempts=5, base_delay_sec=1.0)

    def _op(attempt: int) -> str:
        attempts_seen.append(attempt)
        raise PermanentTaskError("invalid schema")

    outcome = execute_with_retry(
        _op,
        policy,
        sleep_fn=sleeps.append,
        random_fn=lambda: 0.0,
    )

    assert outcome.succeeded is False
    assert outcome.attempts == 1
    assert attempts_seen == [1]
    assert outcome.delays_sec == ()
    assert sleeps == []
    assert outcome.value is None
    assert isinstance(outcome.error, PermanentTaskError)
    assert outcome.error_category == "permanent"


def test_maximum_retry_attempts_stops_and_returns_failure() -> None:
    sleeps: list[float] = []
    attempts_seen: list[int] = []
    policy = RetryPolicy(max_attempts=3, base_delay_sec=0.5, backoff_factor=2.0, jitter_ratio=0.0)

    def _op(attempt: int) -> str:
        attempts_seen.append(attempt)
        raise TimeoutError("still unreachable")

    outcome = execute_with_retry(
        _op,
        policy,
        sleep_fn=sleeps.append,
        random_fn=lambda: 0.0,
    )

    assert outcome.succeeded is False
    assert outcome.attempts == 3
    assert attempts_seen == [1, 2, 3]
    assert outcome.delays_sec == (0.5, 1.0)
    assert sleeps == [0.5, 1.0]
    assert outcome.value is None
    assert isinstance(outcome.error, TimeoutError)
    assert outcome.error_category == "transient"


def test_max_attempts_one_does_not_retry_transient_error() -> None:
    sleeps: list[float] = []
    policy = RetryPolicy(max_attempts=1, base_delay_sec=1.0)
    outcome = execute_with_retry(
        lambda _attempt: (_ for _ in ()).throw(TransientTaskError("once")),
        policy,
        sleep_fn=sleeps.append,
    )
    assert outcome.succeeded is False
    assert outcome.attempts == 1
    assert outcome.delays_sec == ()
    assert sleeps == []
    assert outcome.error_category == "transient"


def test_retry_after_header_and_backoff_ceiling_and_non_finite_handling() -> None:
    policy = RetryPolicy(
        max_attempts=5,
        base_delay_sec=2.0,
        max_delay_sec=5.0,
        backoff_factor=2.0,
        jitter_ratio=0.5,
    )

    # Larger Retry-After overrides backoff
    assert (
        compute_retry_delay_sec(1, policy, retry_after_sec=8.25, random_fn=lambda: 0.0)
        == pytest.approx(8.25)
    )
    # Smaller Retry-After defers to larger exponential backoff
    assert (
        compute_retry_delay_sec(2, policy, retry_after_sec=1.0, random_fn=lambda: 0.0)
        == pytest.approx(4.0)
    )
    # Backoff + jitter is capped at max_delay_sec
    assert (
        compute_retry_delay_sec(3, policy, random_fn=lambda: 1.0)
        == pytest.approx(5.0)
    )

    # Non-finite Retry-After values (NaN / Inf) are safely ignored
    for bad_value in (float("nan"), float("inf"), float("-inf")):
        err = TransientTaskError("bad header", retry_after_sec=bad_value)
        assert classify_error(err).retry_after_sec is None
        assert (
            compute_retry_delay_sec(1, policy, retry_after_sec=bad_value, random_fn=lambda: 0.0)
            == pytest.approx(2.0)
        )

    for bad_str in ("NaN", "inf", "-Infinity"):
        http_bad = _FakeHttpError("bad", status_code=429, headers={"Retry-After": bad_str})
        assert classify_error(http_bad).retry_after_sec is None

    http_exc = _FakeHttpError("rate limited", status_code=429, headers={"Retry-After": "7.5"})
    classification = classify_error(http_exc)
    assert classification.category == "transient"
    assert classification.retry_after_sec == pytest.approx(7.5)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_attempts": 0},
        {"base_delay_sec": -0.1},
        {"max_delay_sec": -1.0},
        {"backoff_factor": 0.5},
        {"jitter_ratio": -0.1},
    ],
)
def test_retry_policy_rejects_invalid_parameters(kwargs: dict[str, float | int]) -> None:
    with pytest.raises(ValueError):
        RetryPolicy(**kwargs)  # type: ignore[arg-type]
