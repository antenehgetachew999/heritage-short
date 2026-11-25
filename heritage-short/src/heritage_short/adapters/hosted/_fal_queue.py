from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

from heritage_short.application.ports.workflow_engine import (
    PermanentTaskError,
    TransientTaskError,
)

TRANSIENT_HTTP_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})


def parse_retry_after_header(headers: object) -> float | None:
    if headers is None:
        return None
    getter = getattr(headers, "get", None)
    raw = getter("Retry-After") if callable(getter) else None
    if raw is None:
        return None
    try:
        value = float(str(raw).strip())
    except ValueError:
        return None
    return max(0.0, value)


class FalQueueClient:
    """Lightweight stdlib HTTP client for the fal.ai Queue REST API."""

    def __init__(
        self,
        *,
        api_key: str,
        queue_base_url: str = "https://queue.fal.run",
        poll_interval_sec: float = 3.0,
        timeout_sec: float = 300.0,
        request_timeout_sec: float = 60.0,
        urlopen_fn: Callable[..., Any] = urllib.request.urlopen,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        cleaned_key = api_key.strip()
        if not cleaned_key:
            raise ValueError("fal.ai API key must not be empty.")
        if poll_interval_sec <= 0:
            raise ValueError("poll_interval_sec must be > 0.")
        if timeout_sec <= 0:
            raise ValueError("timeout_sec must be > 0.")

        self._api_key = cleaned_key
        self.queue_base_url = queue_base_url.rstrip("/")
        self.poll_interval_sec = poll_interval_sec
        self.timeout_sec = timeout_sec
        self.request_timeout_sec = request_timeout_sec
        self._urlopen = urlopen_fn
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn

    def submit_and_wait(
        self,
        *,
        model_id: str,
        payload: dict[str, Any],
        subject_label: str,
    ) -> tuple[str, dict[str, Any]]:
        submit_url = f"{self.queue_base_url}/{model_id.strip('/')}"
        started_at = self._monotonic()
        submit_data = self.request_json("POST", submit_url, payload=payload)
        request_id = str(submit_data.get("request_id") or "").strip()
        if not request_id:
            raise PermanentTaskError("fal.ai queue response did not include a request_id.")

        status_url = str(
            submit_data.get("status_url") or f"{submit_url}/requests/{request_id}/status"
        )
        response_url = str(
            submit_data.get("response_url") or f"{submit_url}/requests/{request_id}"
        )

        self.poll_until_completed(
            subject_label=subject_label,
            status_url=status_url,
            started_at=started_at,
        )
        result_data = self.request_json("GET", response_url)
        self.raise_if_result_error(result_data, subject_label=subject_label)
        return request_id, result_data

    def poll_until_completed(
        self,
        *,
        subject_label: str,
        status_url: str,
        started_at: float,
    ) -> None:
        while True:
            status_data = self.request_json("GET", status_url)
            status = str(status_data.get("status") or "").upper()
            if status == "COMPLETED":
                return
            if status in {"FAILED", "ERROR", "CANCELLED"}:
                detail = self.redact(str(status_data.get("error") or status_data))
                raise PermanentTaskError(
                    f"fal.ai generation failed for {subject_label} "
                    f"(status={status}): {detail}"
                )
            elapsed = self._monotonic() - started_at
            if elapsed >= self.timeout_sec:
                raise TransientTaskError(
                    f"fal.ai polling timed out after {self.timeout_sec:.1f}s "
                    f"for {subject_label}."
                )
            self._sleep(self.poll_interval_sec)

    def request_json(
        self,
        method: str,
        url: str,
        *,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {
            "Authorization": f"Key {self._api_key}",
            "Accept": "application/json",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with self._urlopen(req, timeout=self.request_timeout_sec) as resp:
                raw_text = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            self.raise_mapped_http_error(exc)
        except urllib.error.URLError as exc:
            raise TransientTaskError(
                f"fal.ai network error: {self.redact(str(exc.reason))}"
            ) from exc
        except (TimeoutError, OSError) as exc:
            raise TransientTaskError(
                f"fal.ai request timeout or I/O error: {self.redact(str(exc))}"
            ) from exc

        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise PermanentTaskError("fal.ai returned invalid JSON response.") from exc
        if not isinstance(parsed, dict):
            raise PermanentTaskError("fal.ai returned unexpected non-object JSON response.")
        return parsed

    def download_file(
        self,
        url: str,
        output_path: Path,
        *,
        kind: str = "media",
    ) -> str | None:
        if not (url.startswith("https://") or url.startswith("http://")):
            raise PermanentTaskError(f"fal.ai returned an invalid {kind} download URL scheme.")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = output_path.with_name(f".{output_path.name}.tmp")
        req = urllib.request.Request(url, method="GET")
        content_type: str | None = None
        try:
            with self._urlopen(req, timeout=self.request_timeout_sec) as resp:
                headers = getattr(resp, "headers", None)
                getter = getattr(headers, "get", None)
                if callable(getter):
                    raw_ct = getter("Content-Type")
                    if isinstance(raw_ct, str):
                        content_type = raw_ct.split(";", 1)[0].strip().lower()
                data = resp.read()
        except urllib.error.HTTPError as exc:
            self.raise_mapped_http_error(exc)
        except urllib.error.URLError as exc:
            raise TransientTaskError(
                f"fal.ai {kind} download error: {self.redact(str(exc.reason))}"
            ) from exc
        except (TimeoutError, OSError) as exc:
            raise TransientTaskError(
                f"fal.ai {kind} download timeout: {self.redact(str(exc))}"
            ) from exc

        temp_path.write_bytes(data)
        temp_path.replace(output_path)
        return content_type

    def raise_if_result_error(
        self,
        result_data: dict[str, Any],
        *,
        subject_label: str,
    ) -> None:
        status = str(result_data.get("status") or "").upper()
        if status in {"FAILED", "ERROR", "CANCELLED"} or result_data.get("error") is not None:
            detail = self.redact(
                str(result_data.get("error") or result_data.get("detail") or result_data)
            )
            raise PermanentTaskError(
                f"fal.ai completed with provider error for {subject_label}: {detail}"
            )
        if (
            isinstance(result_data.get("detail"), str)
            and "video" not in result_data
            and "audio" not in result_data
        ):
            detail = self.redact(result_data["detail"])
            raise PermanentTaskError(
                f"fal.ai completed with provider error for {subject_label}: {detail}"
            )

    def raise_mapped_http_error(self, exc: urllib.error.HTTPError) -> NoReturn:
        status = int(exc.code)
        retry_after = parse_retry_after_header(exc.headers)
        detail = ""
        try:
            raw_body = exc.read().decode("utf-8", errors="replace")
            detail = self.redact(raw_body[:300])
        except Exception:
            detail = ""

        if status in TRANSIENT_HTTP_STATUS_CODES:
            raise TransientTaskError(
                f"fal.ai transient HTTP {status}: {detail}".strip(),
                retry_after_sec=retry_after,
            ) from exc

        raise PermanentTaskError(f"fal.ai HTTP {status} error: {detail}".strip()) from exc

    def redact(self, text: str) -> str:
        if not text:
            return text
        return text.replace(self._api_key, "[REDACTED]")
