"""Thin, polite HTTP client for The Odds API."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

BASE_URL = "https://api.the-odds-api.com"
_KEY_PARAM = re.compile(r"(?i)(api[_-]?key=)[^&\s\"']+")


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


class AuthError(ApiError):
    """401/403: bad key or out of credits. Never retried."""


class RetryExhausted(Exception):
    """429/5xx/network errors persisted through every allowed retry."""


def mask_secrets(text: str, key: str | None) -> str:
    text = _KEY_PARAM.sub(r"\1***", text)
    if key:
        text = text.replace(key, "***")
    return text


@dataclass(frozen=True)
class Response:
    json: Any
    headers: dict[str, str]
    status: int


class OddsClient:
    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        base_url: str = BASE_URL,
        min_interval: float = 1.0,
        max_retries: int = 4,
        backoff_base: float = 2.0,
        backoff_cap: float = 60.0,
        timeout: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        on_error_response: Callable[[dict[str, str]], None] | None = None,
    ):
        self._key = api_key
        self._http = httpx.Client(
            base_url=base_url,
            transport=transport,
            timeout=timeout,
            headers={"x-api-key": api_key, "accept-encoding": "gzip"},
        )
        self._min_interval = min_interval
        self._max_retries = max_retries
        self._backoff_base = backoff_base
        self._backoff_cap = backoff_cap
        self._sleep = sleep
        self._clock = clock
        self._last: float | None = None
        # Called with the quota headers of every failed HTTP response, retried or fatal:
        # the API may bill a call even though the client never gets a result for it.
        self._on_error_response = on_error_response

    def close(self) -> None:
        self._http.close()

    def _throttle(self) -> None:
        if self._last is not None:
            wait = self._min_interval - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)

    def _backoff(self, attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return min(float(retry_after), self._backoff_cap)
            except ValueError:
                pass
        return min(self._backoff_base * 2**attempt, self._backoff_cap)

    def _mask(self, text: str) -> str:
        return mask_secrets(text, self._key)

    def get(self, path: str, params: dict[str, str]) -> Response:
        last_problem = "no attempt made"
        for attempt in range(self._max_retries + 1):
            self._throttle()
            retry_after = None
            try:
                resp = self._http.get(path, params=params)
            except httpx.TransportError as exc:
                last_problem = self._mask(f"network error: {type(exc).__name__}")
            else:
                self._last = self._clock()
                if resp.status_code >= 400 and self._on_error_response:
                    self._on_error_response({k.lower(): v for k, v in resp.headers.items()})
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_problem = f"HTTP {resp.status_code}"
                    retry_after = resp.headers.get("retry-after")
                elif resp.status_code >= 400:
                    message = self._mask(self._message(resp))
                    if resp.status_code in (401, 403):
                        raise AuthError(resp.status_code, message)
                    raise ApiError(resp.status_code, message)
                else:
                    try:
                        body = resp.json()
                    except ValueError as exc:
                        raise ApiError(resp.status_code, "response was not valid JSON") from exc
                    headers = {k.lower(): v for k, v in resp.headers.items()}
                    return Response(body, headers, resp.status_code)
            if attempt < self._max_retries:
                self._sleep(self._backoff(attempt, retry_after))
        raise RetryExhausted(
            f"gave up after {self._max_retries} retries on {path} ({last_problem})"
        )

    @staticmethod
    def _message(resp: httpx.Response) -> str:
        try:
            data = resp.json()
        except ValueError:
            return resp.text[:200]
        if isinstance(data, dict) and "message" in data:
            return str(data["message"])[:200]
        return str(data)[:200]
