from __future__ import annotations

import math
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    TransientTaskError,
    WorkflowErrorCategory,
)

T = TypeVar("T")

TRANSIENT_HTTP_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})


@dataclass(frozen=True)
class ErrorClassification:
    category: WorkflowErrorCategory
    retry_after_sec: float | None = None


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay_sec: float = 0.5
    max_delay_sec: float = 30.0
    backoff_factor: float = 2.0
    jitter_ratio: float = 0.2

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.base_delay_sec < 0:
            raise ValueError("base_delay_sec must be >= 0")
        if self.max_delay_sec < 0:
            raise ValueError("max_delay_sec must be >= 0")
        if self.backoff_factor < 1:
            raise ValueError("backoff_factor must be >= 1")
        if self.jitter_ratio < 0:
            raise ValueError("jitter_ratio must be >= 0")


@dataclass(frozen=True)
class RetryExecutionOutcome(Generic[T]):
    succeeded: bool
    attempts: int
    delays_sec: tuple[float, ...]
    value: T | None = None
    error: Exception | None = None
    error_category: WorkflowErrorCategory | None = None


def _extract_retry_after_sec(exc: Exception) -> float | None:
    for attr in ("retry_after_sec", "retry_after"):
        raw = getattr(exc, attr, None)
        parsed = _parse_retry_after(raw)
        if parsed is not None:
            return parsed

    headers = getattr(exc, "headers", None)
    if isinstance(headers, dict):
        for header_name, header_value in headers.items():
            if str(header_name).lower() == "retry-after":
                parsed = _parse_retry_after(header_value)
                if parsed is not None:
                    return parsed
    return None


def _parse_retry_after(raw: object) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int | float):
        value = float(raw)
        if not math.isfinite(value):
            return None
        return max(0.0, value)
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return None
        try:
            value = float(stripped)
        except ValueError:
            return None
        if not math.isfinite(value):
            return None
        return max(0.0, value)
    return None


def classify_error(exc: Exception) -> ErrorClassification:
    """Classify an exception as transient (retryable) or permanent (non-retryable)."""
    if isinstance(exc, PermanentTaskError):
        return ErrorClassification(category="permanent")
    if isinstance(exc, TransientTaskError):
        return ErrorClassification(
            category="transient",
            retry_after_sec=_parse_retry_after(exc.retry_after_sec),
        )

    is_transient = getattr(exc, "is_transient", None)
    if is_transient is True:
        return ErrorClassification(
            category="transient",
            retry_after_sec=_extract_retry_after_sec(exc),
        )
    if is_transient is False:
        return ErrorClassification(category="permanent")

    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        if status_code in TRANSIENT_HTTP_STATUS_CODES:
            return ErrorClassification(
                category="transient",
                retry_after_sec=_extract_retry_after_sec(exc),
            )
        return ErrorClassification(category="permanent")

    if isinstance(exc, TimeoutError | ConnectionError):
        return ErrorClassification(
            category="transient",
            retry_after_sec=_extract_retry_after_sec(exc),
        )

    return ErrorClassification(category="permanent")


def compute_retry_delay_sec(
    attempt: int,
    policy: RetryPolicy,
    *,
    retry_after_sec: float | None = None,
    random_fn: Callable[[], float] = random.random,
) -> float:
    """Compute bounded exponential backoff with jitter while honoring finite Retry-After."""
    if attempt < 1:
        raise ValueError("attempt must be >= 1")
    exponent = attempt - 1
    raw_delay = policy.base_delay_sec * (policy.backoff_factor**exponent)
    capped_delay = min(policy.max_delay_sec, raw_delay)
    jitter_draw = max(0.0, min(1.0, float(random_fn())))
    jitter = capped_delay * policy.jitter_ratio * jitter_draw
    delay = min(policy.max_delay_sec, capped_delay + jitter)
    finite_retry_after = _parse_retry_after(retry_after_sec)
    if finite_retry_after is not None:
        return max(delay, finite_retry_after)
    return delay


def execute_with_retry(
    operation: Callable[[int], T],
    policy: RetryPolicy,
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
    random_fn: Callable[[], float] = random.random,
) -> RetryExecutionOutcome[T]:
    """Execute an attempt-indexed callable with bounded retries on transient failures."""
    delays: list[float] = []
    for attempt in range(1, policy.max_attempts + 1):
        try:
            result = operation(attempt)
            return RetryExecutionOutcome(
                succeeded=True,
                attempts=attempt,
                delays_sec=tuple(delays),
                value=result,
            )
        except Exception as exc:
            classification = classify_error(exc)
            if classification.category == "permanent" or attempt >= policy.max_attempts:
                return RetryExecutionOutcome(
                    succeeded=False,
                    attempts=attempt,
                    delays_sec=tuple(delays),
                    error=exc,
                    error_category=classification.category,
                )
            delay = compute_retry_delay_sec(
                attempt,
                policy,
                retry_after_sec=classification.retry_after_sec,
                random_fn=random_fn,
            )
            delays.append(delay)
            if delay > 0:
                sleep_fn(delay)

    raise AssertionError("Unreachable retry loop termination")
